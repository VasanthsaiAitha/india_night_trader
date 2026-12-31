"""Full accelerated PAPER days using synthetic minute bars, quotes and disposable SQLite."""

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Event, active_count
from time import perf_counter, process_time
import unittest

from backend.core.market_time import IST
from backend.core.process_metrics import memory_sample
from backend.execution.paper.controller import StrategyPaperSessionController
from backend.market_data.cache import Candle
from backend.persistence.research_journal import ResearchJournal
from tests.test_paper_strategy_session import MutableClock, strategy_config


OPEN = datetime(2026, 12, 15, 9, 15, tzinfo=IST)
CLOSE = OPEN.replace(hour=15, minute=30)
STRATEGIES = ("opening_range", "momentum", "vwap")
MATRIX = ("uptrend", "downtrend", "sideways", "failed_breakout", "volatile",
          "illiquid", "wide_spread", "cutoff_recovery", "cutoff_missing")


def price_at(regime, minute):
    if minute < 15 or regime == "sideways":
        return 10_000
    if regime == "uptrend":
        return 10_200 + 8 * (minute - 15)
    if regime == "downtrend":
        return max(7_000, 9_800 - 8 * (minute - 15))
    if regime == "failed_breakout":
        return 10_200 if minute < 77 else 9_800
    if regime == "volatile":
        return (10_200, 10_750, 9_700)[((minute - 15) // 6) % 3]
    return 10_200


class SyntheticFeed:
    def __init__(self, clock, instruments, regime):
        self.clock, self.regime = clock, regime
        self.candle_calls = 0
        self.quote_batches = 0
        self.largest_batch = 0
        self.injected = Counter()
        self.bars = {
            row["symbol"]: self.make_bars(row["symbol"], token)
            for token, row in instruments.items()
        }

    def make_bars(self, symbol, token):
        bars = []
        for index in range(375):
            stamp = (OPEN + timedelta(minutes=index)).astimezone(timezone.utc)
            price = price_at(self.regime, index)
            low, high = (9_900, 10_100) if index < 15 else (price - 4, price + 4)
            bars.append(Candle(symbol, token, stamp, OPEN.date(), price, high, low, price, 100_000))
        return bars

    def minute_candles(self, symbol, token, trade_date):
        now = self.clock()
        self.candle_calls += 1
        assert trade_date == OPEN.date()
        completed = int((now - OPEN).total_seconds() // 60)
        return self.bars[symbol][:max(0, completed)], {
            "source": "synthetic_full_day", "observed_at": now.isoformat(),
        }

    def quotes(self, symbols, instruments):
        now = self.clock()
        minute = int((now - OPEN).total_seconds() // 60)
        self.quote_batches += 1
        self.largest_batch = max(self.largest_batch, len(symbols))
        if self.regime == "failed_breakout" and minute == 75:
            self.injected["disconnect"] += 1
            raise ConnectionError("synthetic feed disconnect")
        if self.regime == "cutoff_missing" and now.time() >= time(15, 5):
            self.injected["missing"] += 1
            return []
        if self.regime == "cutoff_recovery" and time(15, 5) <= now.time() < time(15, 6):
            self.injected["missing"] += 1
            return []
        stamp = now
        if self.regime == "failed_breakout" and minute == 76:
            self.injected["stale"] += 1
            stamp -= timedelta(minutes=3)
        price = price_at(self.regime, minute)
        width = 100 if self.regime == "wide_spread" else 1
        size = 0 if self.regime == "illiquid" else 100
        return [{"symbol": symbol, "timestamp": stamp.isoformat(),
                 "bid": f"{(price - 1) / 100:.2f}", "ask": f"{(price + width) / 100:.2f}",
                 "bid_size": size, "ask_size": size}
                for symbol in symbols]


class MeasuredJournal(ResearchJournal):
    def __init__(self, path):
        super().__init__(path)
        self.write_transactions = 0
        self.row_changes = 0
        self.write_ms = []
        self.peak_sampled_sidecar_bytes = 0

    @contextmanager
    def connect(self, *, read_only=False):
        start = perf_counter()
        with super().connect(read_only=read_only) as db:
            before = db.total_changes
            yield db
            if not read_only:
                self.write_transactions += 1
                self.row_changes += db.total_changes - before
                sidecar_bytes = 0
                for suffix in ("-journal", "-wal"):
                    try:
                        sidecar_bytes += Path(str(self.path) + suffix).stat().st_size
                    except FileNotFoundError:
                        pass
                self.peak_sampled_sidecar_bytes = max(self.peak_sampled_sidecar_bytes, sidecar_bytes)
        if not read_only:
            self.write_ms.append((perf_counter() - start) * 1000)


class VirtualWait(Event):
    def __init__(self, clock, sample, wall_seconds):
        super().__init__()
        self.clock, self.sample = clock, sample
        self.wall_seconds = wall_seconds
        self.started = perf_counter()
        self.virtual_seconds = (CLOSE - clock()).total_seconds()

    def wait(self, timeout=None):
        if not self.is_set():
            upcoming = min(CLOSE, self.clock() + timedelta(seconds=timeout))
            if self.wall_seconds:
                elapsed = self.virtual_seconds - (CLOSE - upcoming).total_seconds()
                delay = self.started + self.wall_seconds * elapsed / self.virtual_seconds - perf_counter()
                if super().wait(max(0, delay)):
                    return True
            self.clock.set(upcoming)
            self.sample()
        return self.is_set()


class AcceleratedController(StrategyPaperSessionController):
    def __init__(self, *args, clock, profile, wall_seconds, **kwargs):
        super().__init__(*args, now_fn=clock, **kwargs)
        self.clock, self.profile = clock, profile
        self.samples = []
        self.checkpoint_writes = 0
        self.next_sample = clock()
        self.wall_seconds = wall_seconds
        self.cpu_start = process_time()
        self.publication_ms = []

    def sample(self):
        if self.profile and (self.clock() >= self.next_sample or self.clock() == CLOSE):
            self.samples.append(dict(at=self.clock().isoformat(), **memory_sample(),
                                     research_changes=self.research_journal.row_changes,
                                     cpu_seconds=round(process_time() - self.cpu_start, 3),
                                     threads=active_count(),
                                     research_bytes=self.research_journal.path.stat().st_size
                                     if self.research_journal.path.exists() else 0,
                                     checkpoint_bytes=self.checkpoint.path.stat().st_size
                                     if self.checkpoint.path.exists() else 0))
            self.next_sample = self.clock() + timedelta(hours=1)

    def _run_owned(self, lease):
        self.stop_event = VirtualWait(self.clock, self.sample, self.wall_seconds)
        self.sample()
        super()._run_owned(lease)

    def _fetch_quotes(self, symbols, config, now):
        # Keep the recorded fixture synthetic while exercising the injected quote adapter.
        return super()._fetch_quotes(symbols, dict(config, data_label="external"), now)

    def _save_checkpoint(self, session, config):
        super()._save_checkpoint(session, config)
        self.checkpoint_writes += 1

    def _write_report(self, *args, **kwargs):
        start = perf_counter()
        super()._write_report(*args, **kwargs)
        self.publication_ms.append((perf_counter() - start) * 1000)


def play_day(root, regime, *, poll_seconds=60, symbols=1, profile=False,
             wall_seconds=0, evaluation_mode="independent", recording=None):
    clock = MutableClock(OPEN - timedelta(seconds=poll_seconds))
    instruments = {
        str(i): {"symbol": f"SYN{i}-EQ", "token": str(i)}
        for i in range(1, symbols + 1)
    }
    provider = SyntheticFeed(clock, instruments, regime)
    config = strategy_config(
        data_label="synthetic", signal_mode="live", session_date=OPEN.date(),
        live_symbols=[row["symbol"] for row in instruments.values()], strategies=STRATEGIES,
        sessions={str(OPEN.date()): {
            "open": "09:15", "entries_until": "14:30", "exit_after": "15:05", "close": "15:30",
        }},
    )
    config["strategy"]["evaluation_mode"] = evaluation_mode
    if recording is not None:
        config["recording"] = recording
    path = root / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    journal = MeasuredJournal(root / "research.sqlite3")
    controller = AcceleratedController(
        path, root / "quotes.json", root / "session", clock=clock, profile=profile,
        poll_seconds=poll_seconds, instruments=instruments, live_market_data=provider,
        research_journal=journal, wall_seconds=wall_seconds,
    )
    start = perf_counter()
    controller.start()
    try:
        controller.worker.join(timeout=wall_seconds + 1200)
    except KeyboardInterrupt:
        controller.close()
        raise
    if controller.worker.is_alive():
        controller.close()
        raise AssertionError("Synthetic session did not reach close")
    status_start = perf_counter()
    state = controller.status()
    status_ms = (perf_counter() - status_start) * 1000
    assert state["state"] in ("complete", "incomplete"), state
    report = json.loads(controller.report.read_bytes())
    session_id = report["strategy"]["session_id"]
    assert journal.list_sessions()[0]["classification"] == "synthetic_paper"
    fills = journal.list_fills(session_id, limit=5000)
    assert len(fills) == len(report["fills"])
    with journal.connect(read_only=True) as db:
        sizes = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                 for table in ("research_equity", "research_fills", "research_trades")}
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    return report, {
        "fixture": "synthetic", "regime": regime, "status": state["state"], "symbols": symbols, "poll_seconds": poll_seconds,
        "elapsed_seconds": round(perf_counter() - start, 3), "samples": controller.samples,
        "wall_seconds_target": wall_seconds, "evaluation_mode": evaluation_mode,
        "checkpoint_commits": controller.checkpoint_writes, "research_transactions": journal.write_transactions,
        "research_row_changes": journal.row_changes, "research_rows": sizes,
        "sqlite_write_mean_ms": round(mean(journal.write_ms), 3),
        "sqlite_write_max_ms": round(max(journal.write_ms), 3),
        "sqlite_peak_sampled_sidecar_bytes": journal.peak_sampled_sidecar_bytes,
        "report_publish_mean_ms": round(mean(controller.publication_ms), 3),
        "report_publish_max_ms": round(max(controller.publication_ms), 3),
        "local_status_read_ms": round(status_ms, 3),
        "worker_active_after_join": controller.worker.is_alive(),
        "research_db_bytes": journal.path.stat().st_size,
        "checkpoint_bytes": controller.checkpoint.path.stat().st_size,
        "candle_calls": provider.candle_calls, "quote_batches": provider.quote_batches,
        "largest_quote_batch": provider.largest_batch, "injected_faults": dict(provider.injected),
    }


class FullDayMarketRegimeTests(unittest.TestCase):
    def test_regimes_and_feed_recovery_use_real_paper_rules(self):
        for regime in MATRIX:
            with self.subTest(regime=regime), TemporaryDirectory() as folder:
                report, measured = play_day(Path(folder), regime)
                self.assertEqual(measured["status"], "incomplete" if regime in ("cutoff_missing", "illiquid", "wide_spread") else "complete")
                open_lots = {}
                for fill in report["fills"]:
                    key = (fill["portfolio"], fill["symbol"])
                    at = datetime.fromisoformat(fill["at"]).astimezone(IST)
                    self.assertGreaterEqual(at, OPEN)
                    self.assertLess(at, CLOSE)
                    if fill["side"] == "BUY":
                        self.assertLess(at.time(), time(14, 30))
                        self.assertNotIn(key, open_lots)
                        open_lots[key] = fill
                    else:
                        entry = open_lots.pop(key)
                        self.assertEqual(entry["qty"], fill["qty"])
                        gross = (fill["price"] - entry["price"]) * fill["qty"]
                        self.assertEqual(fill["pnl"], gross - fill["fee"] - entry["fee"])
                self.assertEqual(len(open_lots), len(report["state"]["positions"]))
                self.assertEqual(report["state"]["cash"], report["starting_cash"] + report["state"]["realized"]
                                 - sum(row["cost"] for row in report["state"]["positions"].values()))
                orb = [f for f in report["fills"] if f["portfolio"] == "opening_range"]
                events = " ".join(e["detail"] for e in report["events"])
                if regime in ("downtrend", "sideways"):
                    self.assertEqual(orb, [])
                elif regime in ("illiquid", "wide_spread"):
                    self.assertEqual(report["fills"], [])
                    self.assertIn("positive integer" if regime == "illiquid" else "spread", events)
                elif regime in ("uptrend", "volatile"):
                    self.assertIn("target", {fill["exit_reason"] for fill in orb})
                elif regime == "failed_breakout":
                    self.assertIn("synthetic feed disconnect", events)
                    self.assertIn("stale or in the future", events)
                    first_exit = next(f for f in orb if f["side"] == "SELL")
                    self.assertEqual(first_exit["exit_reason"], "stop")
                    self.assertEqual(datetime.fromisoformat(first_exit["at"]).astimezone(IST).time(), time(10, 32))
                elif regime == "cutoff_recovery":
                    self.assertEqual(measured["injected_faults"], {"missing": 1})
                    self.assertIn("mis_cutoff", {fill["exit_reason"] for fill in orb})
                elif regime == "cutoff_missing":
                    self.assertIn("fresh exit quotes were unavailable", report["state"]["session_outcome"]["detail"])
                    self.assertGreater(len(open_lots), 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poll-seconds", type=int, default=30)
    parser.add_argument("--symbols", type=int, default=14)
    args = parser.parse_args()
    if not 1 <= args.symbols <= 20 or args.poll_seconds < 5:
        parser.error("Use 1â€“20 synthetic symbols and a polling interval of at least five seconds.")
    with TemporaryDirectory() as folder:
        report, profile = play_day(Path(folder), "volatile", poll_seconds=args.poll_seconds,
                                   symbols=args.symbols, profile=True)
        assert profile["status"] == "complete" and not report["state"]["positions"], profile
        print(json.dumps(profile, indent=2))
