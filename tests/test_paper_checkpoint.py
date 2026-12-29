"""Offline recovery checks with separate OS processes and disposable SQLite."""

from contextlib import closing
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api.dashboard import DashboardPaper
from backend.main import app
from backend.persistence.live_journal import Journal

from backend.core.market_time import IST
from backend.execution.paper.checkpoint import PaperCheckpoint, _decode_record
from backend.execution.paper.controller import StrategyPaperSessionController
from backend.execution.paper.session import SessionConflict
from backend.execution.paper.strategy_bridge import ClosedPaperTrade
from backend.persistence.research_journal import ResearchJournal
from tests.test_paper_strategy_bridge import FakeCache, SYMBOL, instruments_fixture
from tests.test_paper_strategy_session import MutableClock, read_report, strategy_config, wait_for


NOW = datetime(2026, 12, 15, 10, 0, tzinfo=IST)


def make_controller(root, clock, bid="10.49", ask="10.50"):
    def quotes(symbols):
        return [
            {"symbol": name, "bid": bid, "ask": ask, "timestamp": clock().isoformat(),
             "bid_size": 100, "ask_size": 100}
            for name in symbols
        ]

    return StrategyPaperSessionController(
        root / "config.json", root / "feed.json", root / "paper",
        cache_factory=FakeCache, instruments=instruments_fixture(), broker_quotes=quotes,
        now_fn=clock, poll_seconds=0.05,
        research_journal=ResearchJournal(root / "research.sqlite3"),
    )


def fill_count(controller, count):
    report = read_report(controller.report)
    return report if report and len(report["fills"]) == count else None


class PaperCheckpointTests(unittest.TestCase):
    def test_crash_during_sqlite_write_restores_last_committed_checkpoint(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            checkpoint = PaperCheckpoint(root)
            committed = {"checkpoint": "previous", "data": "x" * 256_000}
            checkpoint.write(committed)
            writer = """
import json, pathlib, sqlite3, sys, time
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA cache_size=2")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE checkpoint SET payload = ? WHERE id=1",
           (json.dumps({"checkpoint": "uncommitted", "data": "y" * 512000}),))
pathlib.Path(sys.argv[2]).touch()
time.sleep(60)
"""
            ready = root / "update-pending"
            with subprocess.Popen([sys.executable, "-B", "-c", writer,
                                   str(checkpoint.path), str(ready)]) as worker:
                try:
                    wait_for(ready.exists)
                    journal = checkpoint.path.with_suffix(".sqlite3-journal")
                    self.assertTrue(journal.is_file())
                finally:
                    worker.kill()
                    worker.wait(timeout=10)
            with closing(checkpoint.acquire()):
                self.assertEqual(checkpoint.read(), committed)

    def test_worker_crash_recovers_books_quotes_and_daily_risk(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = strategy_config(
                data_label="external", strategies=("opening_range", "momentum"),
            )
            config["strategy"].update(evaluation_mode="independent", portfolios={
                "opening_range": {"max_entries_per_day": 1},
                "momentum": {"daily_loss_inr": 1},
            })
            (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
            clock = MutableClock(NOW)
            recovered = make_controller(root, clock, bid="8.00", ask="8.01")
            with subprocess.Popen(
                [sys.executable, "-B", "-m", "tests.test_paper_checkpoint", str(root)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ) as worker:
                def child_has_fills():
                    code = worker.poll()
                    if code is not None:
                        self.fail(f"PAPER fixture exited before publication (exit code {code})")
                    return fill_count(recovered, 2)

                try:
                    first = wait_for(child_has_fills, timeout=30, message="Child did not open both books")
                    with self.assertRaisesRegex(SessionConflict, "workspace is in use"):
                        recovered.start()
                finally:
                    worker.kill()
                    worker.wait(timeout=10)

            # The durable position record must work even if the report projection is lost.
            recovered.report.unlink()
            ident = first["strategy"]["session_id"]
            self.assertEqual(first["state"]["daily"]["entries"], 2)
            self.assertEqual(len(first["state"]["positions"]), 2)
            try:
                self.assertTrue(recovered.start()["paused"])
                replay = wait_for(lambda: (
                    (report := fill_count(recovered, 2))
                    and any("already processed" in event["detail"] for event in report["events"])
                    and report
                ), message="Replayed quote was not explicitly rejected")
                self.assertEqual(replay["fills"], first["fills"])
                self.assertEqual(replay["state"]["positions"], first["state"]["positions"])
                self.assertEqual(replay["state"]["daily"], first["state"]["daily"])
                self.assertEqual(replay["state"]["cash"], first["state"]["cash"])
                deployed = sum(pos["cost"] for pos in replay["state"]["positions"].values())
                self.assertEqual(replay["state"]["daily"]["reserved"], deployed)
                self.assertEqual(replay["state"]["cash"], replay["starting_cash"] - deployed)
                self.assertEqual(replay["strategy"]["session_id"], ident)
                clock.set(NOW.replace(minute=2))
                after = wait_for(lambda: fill_count(recovered, 4), message="Fresh stop quotes did not close books")
                self.assertEqual([row["side"] for row in after["fills"]].count("SELL"), 2)
                self.assertEqual(after["state"]["positions"], {})
                self.assertEqual(after["state"]["daily"]["entries"], 2)
                self.assertEqual(after["state"]["daily"]["reserved"], 0)
                realized = sum(fill["pnl"] for fill in after["fills"] if fill["side"] == "SELL")
                self.assertEqual(after["state"]["realized"], realized)
                self.assertEqual(after["state"]["cash"], after["starting_cash"] + realized)
                self.assertTrue(after["strategy"]["portfolios"]["momentum"]["status"]["daily_halted"])
            finally:
                recovered.close()

            restarted = make_controller(root, clock)
            try:
                restarted.start()
                wait_for(lambda: getattr(restarted, "_session", None))
                self.assertEqual(restarted._session_id, ident)
                books = restarted._session.books_view()
                self.assertIn("daily entries", books["opening_range"]._can_enter(SYMBOL, NOW.date(), NOW.time())[1].lower())
                self.assertIn("daily loss", books["momentum"]._can_enter(SYMBOL, NOW.date(), NOW.time())[1].lower())
                self.assertEqual(restarted._session.all_fills(), after["fills"])
            finally:
                restarted.close()

            journal = restarted.research_journal
            self.assertEqual([row["session_id"] for row in journal.list_sessions()], [ident])
            self.assertEqual(len(journal.list_fills(ident)), 4)
            self.assertEqual(len(journal.list_trades(ident)), 2)

    def test_accelerated_full_day_discloses_missing_mis_exit_quotes(self):
        for recovers in (False, True):
            with self.subTest(recovers=recovers), TemporaryDirectory() as folder:
                root = Path(folder)
                clock = MutableClock(NOW.replace(hour=9, minute=14))
                config = strategy_config(
                    data_label="external", strategies=("opening_range", "momentum"),
                    sessions={NOW.date().isoformat(): {
                        "open": "09:15", "entries_until": "14:30",
                        "exit_after": "15:05", "close": "15:30",
                    }},
                )
                config["strategy"]["evaluation_mode"] = "independent"
                (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
                controller = make_controller(root, clock)
                original_quotes = controller.broker_quotes

                def quotes(symbols):
                    if clock().hour == 15 and (not recovers or clock().minute == 5):
                        return []
                    return original_quotes(symbols)

                controller.broker_quotes = quotes

                def at(hour, minute, second=0):
                    clock.set(NOW.replace(hour=hour, minute=minute, second=second))

                try:
                    controller.start()
                    wait_for(lambda: (
                        (report := read_report(controller.report))
                        and "Waiting for session open" in report["state"]["last_health"]
                    ))
                    self.assertEqual(read_report(controller.report)["fills"], [])
                    at(9, 15)
                    wait_for(lambda: fill_count(controller, 2))
                    at(9, 30)
                    wait_for(lambda: (
                        (report := fill_count(controller, 2))
                        and report["state"]["last_at"] == clock().astimezone(timezone.utc).isoformat()
                    ))
                    at(14, 30)
                    wait_for(lambda: (
                        (report := fill_count(controller, 2))
                        and report["state"]["last_at"] == clock().astimezone(timezone.utc).isoformat()
                    ))
                    at(15, 5)
                    wait_for(lambda: (
                        (report := fill_count(controller, 2))
                        and "Accepted 0/1" in report["state"]["last_health"]
                    ))
                    if recovers:
                        at(15, 6)
                        after = wait_for(lambda: fill_count(controller, 4))
                        self.assertEqual(after["state"]["positions"], {})
                        self.assertTrue(all(fill["exit_reason"] == "mis_cutoff"
                                            for fill in after["fills"] if fill["side"] == "SELL"))
                        at(15, 29, 50)
                        wait_for(lambda: (
                            (report := fill_count(controller, 4))
                            and report["state"]["last_at"] == clock().astimezone(timezone.utc).isoformat()
                        ))
                    at(15, 30)
                    wait_for(lambda: controller.status()["state"] == ("complete" if recovers else "incomplete"))
                    final = read_report(controller.report)
                    self.assertEqual(len(final["fills"]), 4 if recovers else 2)
                    self.assertEqual(len(final["state"]["positions"]), 0 if recovers else 2)
                finally:
                    controller.close()

    def test_shared_checkpoint_survives_fastapi_lifespan_restart(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = strategy_config(data_label="external", max_entries_per_day=1)
            clock = MutableClock(NOW)
            bids = ["10.49", "10.50"]

            def quote_source(symbols):
                return [{"symbol": symbol, "timestamp": clock().isoformat(),
                         "bid": bids[0], "ask": bids[1], "bid_size": 100, "ask_size": 100}
                        for symbol in symbols]

            def paper_factory(workspace, settings, broker_quotes, *, research_journal):
                return DashboardPaper(
                    workspace, settings, quote_source, research_journal=research_journal,
                    now_fn=clock, cache_factory=FakeCache, instruments=instruments_fixture(),
                    poll_seconds=0.05,
                )

            control = {"X-Paper-Control": "1"}
            dashboard = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}

            def report(client, count):
                response = client.get("/api/report")
                if response.status_code == 200:
                    data = response.json()
                    if len(data["fills"]) == count:
                        return data
                return None

            with patch.dict(os.environ, NIGHT_TRADER_RESEARCH_ROOT=str(root / "research"),
                            NIGHT_TRADER_ENABLE_LIVE_TEST=""), \
                 patch("backend.main.CONTROL_ROOT", root / "settings"), \
                 patch("backend.main.LIVE_POLICY", root / "inactive-policy.json"), \
                 patch("backend.main.live_journal", return_value=Journal(root / "inactive-live.sqlite3")), \
                 patch("backend.main.DashboardPaper", side_effect=paper_factory):
                with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
                    saved = client.post("/api/dashboard/paper", json=config, headers=dashboard)
                    self.assertEqual(saved.status_code, 200, saved.text)
                    started = client.post("/api/session/start", headers=control)
                    self.assertEqual(started.status_code, 200, started.text)
                    before = wait_for(lambda: report(client, 1))

                clock.set(NOW.replace(minute=2))
                bids[:] = ["20.00", "20.01"]
                with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
                    restarted = client.post("/api/session/start", headers=control)
                    self.assertEqual(restarted.status_code, 200, restarted.text)
                    self.assertTrue(restarted.json()["paused"])
                    after = wait_for(lambda: report(client, 2))
                    self.assertEqual(after["strategy"]["session_id"], before["strategy"]["session_id"])
                    self.assertEqual(after["fills"][0], before["fills"][0])
                    self.assertEqual(after["state"]["positions"], {})
                    self.assertEqual(after["state"]["daily"]["entries"], 1)
                    book = app.state.dashboard_paper.controller._session.books_view()["shared"]
                    self.assertFalse(book._can_enter(SYMBOL, NOW.date(), NOW.time())[0])

    def test_checkpoint_rejects_changed_config_and_corrupt_state(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(NOW)
            config = strategy_config(data_label="external")
            (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
            controller = make_controller(root, clock)
            try:
                controller.start()
                wait_for(lambda: fill_count(controller, 1))
            finally:
                controller.close()
            config["max_entries_per_day"] += 1
            (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(SessionConflict, "original session configuration"):
                make_controller(root, clock).start()
            saved_report = controller.report.read_bytes()
            controller.checkpoint.path.write_bytes(b"invalid SQLite")
            with self.assertRaisesRegex(SessionConflict, "checkpoint could not be verified"):
                make_controller(root, clock).start()
            self.assertEqual(controller.report.read_bytes(), saved_report)

    def test_legacy_trade_records_without_optional_timestamps_still_decode(self):
        trade = _decode_record(
            ClosedPaperTrade,
            {
                "symbol": SYMBOL,
                "token": "123",
                "strategy": "opening_range",
                "side": "BUY",
                "quantity": 10,
                "entry_price_paise": 1000,
                "exit_price_paise": 1050,
                "entry_date": "2026-12-15",
                "exit_date": "2026-12-15",
                "entry_fee_paise": 2,
                "exit_fee_paise": 2,
                "gross_pnl_paise": 500,
                "exit_reason": "target",
                "signal_confidence": 0.8,
            },
            ("entry_date", "exit_date"),
            ("entry_at", "exit_at"),
        )
        self.assertEqual(trade.net_pnl_paise, 496)
        self.assertIsNone(trade.entry_at)
        self.assertIsNone(trade.exit_at)
        self.assertIsNone(trade.planned_risk_paise)


if __name__ == "__main__":
    child = make_controller(Path(sys.argv[1]), MutableClock(NOW))
    child.start()
    child.worker.join()
