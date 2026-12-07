"""Control one paper watcher in the local API process."""

import json
import logging
from datetime import datetime
from threading import Event, Lock, Thread

from night_trader import IST, atomic_write, clock, main, validate_config


log = logging.getLogger(__name__)


class SessionConflict(Exception):
    """An action can't be performed in the current session state."""


class PaperSession:
    def __init__(self, config, feed, output):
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

    def status(self):
        with self.lock:
            return self._status()

    def _status(self):
        return {"enabled": True, "state": self.state, "paused": self.pause_file.exists(),
                "error": self.error}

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
        try:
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
            with self.lock:
                self.state, self.error = state, error
