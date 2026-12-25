"""Control one paper watcher in the local API process."""

import json
import logging
from datetime import datetime
from threading import Event, Lock, Thread
from uuid import uuid4

from backend.core.market_time import IST, UTC
from backend.core.file_io import atomic_write
from backend.core.money import paise
from backend.execution.paper.engine import clock, main, validate_config


log = logging.getLogger(__name__)


class SessionConflict(Exception):
    """An action can't be performed in the current session state."""


class PaperSession:
    def __init__(self, config, feed, output, *, browser_config=None, broker_quotes=None):
        self.config = config
        self.feed = feed
        self.output = output
        self.pause_file = output / "PAUSE_ENTRIES"
        self.report = output / "report.json"
        managed_files = {
            output, self.report, output / "report.html", output / "state.sqlite3", self.pause_file
        }
        if config in managed_files or feed in managed_files:
            raise ValueError("Choose a separate session output directory for the configured input files.")
        self.lock = Lock()
        self.worker = None
        self.stop_event = Event()
        self.state = "idle"
        self.error = None
        self.browser_config = browser_config
        self.broker_quotes = broker_quotes

    def status(self):
        with self.lock:
            return self._status()

    def _status(self):
        result = {"enabled": True, "state": self.state, "paused": self.pause_file.exists(),
                  "error": self.error}
        if self.browser_config:
            allocated = paise(self.browser_config["starting_cash_inr"])
            remaining, deployed = allocated, 0
            try:
                state = json.loads(self.report.read_bytes())["state"]
                remaining = state["cash"]
                deployed = sum(position["cost"] for position in state["positions"].values())
            except (OSError, ValueError, KeyError, TypeError):
                pass
            result["capital"] = {"allocated": allocated, "reserved": 0, "deployed": deployed,
                                 "remaining": remaining}
        return result

    def start(self):
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise SessionConflict("A paper session is already running or stopping.")
            config = validate_config(json.loads(self.config.read_bytes()))
            now = datetime.now(IST)
            session = config["sessions"].get(now.date().isoformat())
            if session is None or now.time() >= clock(session["close"]):
                raise SessionConflict("The config has no upcoming or open session for today's India date.")
            self.output.mkdir(parents=True, exist_ok=True)
            self.stop_event = Event()
            self.state, self.error = "running", None
            self.worker = Thread(target=self._run, name="paper-session", daemon=True)
            try:
                self.worker.start()
            except RuntimeError:
                self.state, self.error = "failed", "Could not start the paper watcher."
                raise
            return self._status()

    def set_paused(self, paused):
        with self.lock:
            if self.state != "running":
                raise SessionConflict("Start a paper session before changing the entry pause.")
            if paused:
                atomic_write(self.pause_file, "")
            else:
                self.pause_file.unlink(missing_ok=True)
            return self._status()

    def stop(self):
        with self.lock:
            if self.state == "running":
                self.state = "stopping"
                self.stop_event.set()
            return self._status()

    def close(self):
        self.stop()
        if self.worker is not None:
            self.worker.join(timeout=15)

    def _run(self):
        state = "stopped"
        error = None
        stop_feed = Event()
        feed_worker = None
        try:
            if self.browser_config:
                self._publish_feed([])
                feed_worker = Thread(target=self._run_feed, args=(stop_feed,), name="paper-quotes", daemon=True)
                feed_worker.start()
            main(["watch", "--config", str(self.config), "--input", str(self.feed),
                  "--output", str(self.output), "--pause-file", str(self.pause_file),
                  "--duration-seconds", "86400"], stop_event=self.stop_event)
            outcome = json.loads(self.report.read_bytes())["state"]["session_outcome"]
            if outcome["status"] == "complete":
                state = "complete"
            elif not self.stop_event.is_set():
                state, error = "incomplete", outcome["detail"]
        except Exception:
            log.exception("Paper watcher failed")
            state, error = "failed", "Paper watcher failed. Check the API log."
        finally:
            stop_feed.set()
            if feed_worker is not None:
                feed_worker.join()
            with self.lock:
                self.state, self.error = state, error

    def _publish_feed(self, quotes):
        received = datetime.now(UTC).isoformat()
        quotes = [dict(q, received_at=q.get("received_at", received)) for q in quotes]
        snapshot = {"id": uuid4().hex, "observed_at": received,
                    "feed_status": "ready" if quotes else "disconnected", "quotes": quotes}
        atomic_write(self.feed, json.dumps(snapshot))

    def _run_feed(self, stop):
        config = self.browser_config
        while not stop.is_set():
            try:
                if config["data_label"] == "synthetic":
                    at = datetime.now(UTC).isoformat()
                    quotes = []
                    for symbol, rule in config["rules"].items():
                        price = paise(rule["buy_limit"])
                        quotes.append({"symbol": symbol, "bid": max(1, price - 1) / 100,
                                       "ask": price / 100, "timestamp": at, "bid_size": 100, "ask_size": 100})
                else:
                    quotes = self.broker_quotes(tuple(config["rules"]))
                if not stop.is_set():
                    self._publish_feed(quotes)
            except Exception:
                if not stop.is_set():
                    try:
                        self._publish_feed([])
                    except OSError:
                        log.warning("Could not mark the paper feed disconnected.")
            stop.wait(5)
