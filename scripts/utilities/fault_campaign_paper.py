"""Run combined synthetic PAPER feed-fault and missing-cutoff scenarios."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import time, timedelta
import json
from pathlib import Path
import sqlite3
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

from backend.execution.paper.checkpoint import PaperCheckpoint
from backend.market_data.live_feed import KotakReadOnlyMarketData
from tests.test_paper_full_day_regimes import (
    OPEN, STRATEGIES, AcceleratedController, MeasuredJournal, price_at,
)
from tests.test_paper_strategy_session import MutableClock, strategy_config


class FakeResponse:
    def __init__(self, payload=None, status_code=200, headers=None):
        self._payload = payload if payload is not None else {}
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload


class CombinedTransport:
    """Inject quote, candle and cutoff faults into a synthetic full trading day."""

    def __init__(self, clock, instruments, scenario):
        self.clock = clock
        self.instruments = dict(instruments)
        self.scenario = scenario
        self.symbol_by_token = {str(token): row["symbol"] for token, row in instruments.items()}
        self.token_by_symbol = {row["symbol"]: str(token) for token, row in instruments.items()}
        self.candle_calls = 0
        self.quote_calls = 0
        self.injected = Counter()
        self.candle_429_done = False
        self.candle_500_done = False
        self.cutoff_missing_done = False

    def _price(self, now):
        minute = max(0, int((now - OPEN).total_seconds() // 60))
        return price_at("cutoff_recovery", minute)

    def http_get(self, url, params=None, headers=None, timeout=None):
        now = self.clock()
        self.candle_calls += 1
        symbol = self.symbol_by_token[str(params["neosymbol"]).split("|")[-1]]
        if self.scenario == "combined_day":
            if not self.candle_429_done and now.time() >= time(11, 0):
                self.candle_429_done = True
                self.injected["candle_429"] += 1
                return FakeResponse({}, status_code=429, headers={"Retry-After": "30"})
            if not self.candle_500_done and now.time() >= time(13, 0):
                self.candle_500_done = True
                self.injected["candle_500"] += 1
                return FakeResponse({}, status_code=500)
        completed = max(0, int((now - OPEN).total_seconds() // 60))
        rows = []
        for index in range(min(completed, 375)):
            start = OPEN + timedelta(minutes=index)
            price_paise = price_at("cutoff_recovery", index)
            low, high = (9_900, 10_100) if index < 15 else (price_paise - 4, price_paise + 4)
            rows.append([
                start.isoformat(), price_paise / 100.0, high / 100.0,
                low / 100.0, price_paise / 100.0, 100_000,
            ])
        return FakeResponse({"status": "SUCCESS", "data": {"candles": rows}})

    def quotes(self, instrument_tokens=None, quote_type=None):
        now = self.clock()
        self.quote_calls += 1
        requested_tokens = [str(item["instrument_token"]) for item in (instrument_tokens or [])]
        stamp = now
        if self.scenario == "combined_day":
            if self.quote_calls == 12:
                self.injected["quote_disconnect"] += 1
                raise ConnectionError("synthetic quote disconnect")
            if self.quote_calls == 20:
                self.injected["quote_stale"] += 1
                stamp = now - timedelta(minutes=3)
            if self.quote_calls == 28:
                self.injected["quote_empty"] += 1
                return []
            if self.quote_calls == 44:
                self.injected["quote_future"] += 1
                stamp = now + timedelta(minutes=3)
            if self.quote_calls == 50:
                self.injected["quote_429"] += 1
                raise RuntimeError("HTTP 429 rate limit")
            if self.quote_calls == 64:
                self.injected["quote_missing_symbol"] += 1
            if now.time() >= time(15, 5) and not self.cutoff_missing_done:
                self.cutoff_missing_done = True
                self.injected["cutoff_missing"] += 1
                return []
        elif self.scenario == "cutoff_missing":
            if now.time() >= time(15, 5):
                self.injected["cutoff_missing"] += 1
                return []
        raw = []
        for token in requested_tokens:
            symbol = self.symbol_by_token.get(token)
            if symbol is None:
                continue
            if (self.scenario == "combined_day" and self.quote_calls == 64
                    and token == requested_tokens[-1]):
                continue
            price_paise = self._price(now)
            ask_paise = price_paise + 1
            if (self.scenario == "combined_day" and self.quote_calls == 36
                    and token == requested_tokens[0]):
                self.injected["quote_partial_spread"] += 1
                ask_paise = int(price_paise * 1.02)
            raw.append({
                "exchange_token": token,
                "exchange": "nse_cm",
                "display_symbol": symbol,
                "lstup_time": int(stamp.timestamp()),
                "depth": {
                    "buy": [{"price": f"{(price_paise - 1) / 100:.2f}", "quantity": 100}],
                    "sell": [{"price": f"{ask_paise / 100:.2f}", "quantity": 100}],
                },
            })
        return raw


def run_scenario(root, scenario):
    clock = MutableClock(OPEN - timedelta(seconds=60))
    instruments = {
        str(i): {"symbol": f"SYN{i}-EQ", "token": str(i)}
        for i in range(1, 6)
    }
    transport = CombinedTransport(clock, instruments, scenario)
    provider = KotakReadOnlyMarketData(
        consumer_key="offline",
        http_get=transport.http_get,
        quotes_client_factory=lambda _: SimpleNamespace(quotes=transport.quotes),
        now=clock,
        min_request_interval=6.5,
        cooldown_seconds=60.0,
        sleep=lambda seconds: clock.set(clock() + timedelta(seconds=seconds)),
        # Offset the synthetic monotonic clock so the scheduler starts with no
        # accidental active cooldown before the first scripted fault.
        monotonic=lambda: (clock() - OPEN).total_seconds() + 3600.0,
    )
    config = strategy_config(
        data_label="synthetic", signal_mode="live", session_date=OPEN.date(),
        live_symbols=[row["symbol"] for row in instruments.values()], strategies=STRATEGIES,
        sessions={str(OPEN.date()): {
            "open": "09:15", "entries_until": "14:30", "exit_after": "15:05", "close": "15:30",
        }},
    )
    config["strategy"]["evaluation_mode"] = "independent"
    path = root / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    journal = MeasuredJournal(root / "research.sqlite3")
    controller = AcceleratedController(
        path, root / "quotes.json", root / "session", clock=clock, profile=True,
        poll_seconds=60, instruments=instruments, live_market_data=provider,
        research_journal=journal, wall_seconds=0,
        # This virtual-clock campaign advances on synchronous work and waits.
        # Real worker interleaving and the advance buffer have separate tests.
        background_live_scans=False,
    )
    start = perf_counter()
    controller.start()
    controller.worker.join(timeout=1200)
    if controller.worker.is_alive():
        controller.close()
        raise AssertionError("session did not finish")
    try:
        state = controller.status()
        report = json.loads(controller.report.read_bytes())
        health = report["strategy"]["operational_health"]
        session_id = report["strategy"]["session_id"]
        fills = journal.list_fills(session_id, limit=5000)
        assert len(fills) == len(report["fills"])
        with journal.connect(read_only=True) as db:
            research_quick_check = db.execute("PRAGMA quick_check").fetchone()[0]
            assert research_quick_check == "ok"
            sizes = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("research_equity", "research_fills", "research_trades")}
        checkpoint = controller.checkpoint
        with closing(sqlite3.connect(f"file:{checkpoint.path}?mode=ro", uri=True)) as db:
            checkpoint_check = db.execute("PRAGMA quick_check").fetchone()[0]
        decoded = PaperCheckpoint(root / "session").read()
        result = {
            "scenario": scenario,
            "status": state["state"],
            "outcome": report["state"]["session_outcome"],
            "open_positions": len(report["state"]["positions"]),
            "fills": len(report["fills"]),
            "exit_reasons": dict(Counter(
                row["exit_reason"] for row in report["fills"] if row["side"] == "SELL"
            )),
            "events_with_faults": [
                {"at": event["at"], "kind": event["kind"], "detail": event["detail"]}
                for event in report["events"]
                if any(word in event["detail"] for word in (
                    "429", "HTTP 500", "stale", "future", "spread", "missing",
                    "unavailable", "cooldown", "rejection", "Quote rejected",
                ))
            ][:30],
            "health": {key: health[key] for key in (
                "quote_batches_attempted", "quote_batches_with_accepted_data",
                "quote_batch_availability_pct", "requested_quote_coverage_pct",
                "max_accepted_quote_age_seconds", "feed_interruption_seconds",
                "quote_provider_failures", "consecutive_feed_failures", "feed_recoveries",
                "strategy_scans", "database_write_failures", "open_simulated_positions",
                "completion_status", "rate_limit_occurrences", "candle_http_failures",
                "peak_process_memory_bytes",
            )},
            "recent_feed_events": health["recent_feed_events"],
            "injected_faults": dict(transport.injected),
            "candle_calls": transport.candle_calls,
            "quote_calls": transport.quote_calls,
            "elapsed_seconds": round(perf_counter() - start, 3),
            "sqlite_write_mean_ms": round(mean(journal.write_ms), 3),
            "sqlite_write_max_ms": round(max(journal.write_ms), 3),
            "report_publish_mean_ms": round(mean(controller.publication_ms), 3),
            "report_publish_max_ms": round(max(controller.publication_ms), 3),
            "checkpoint_commits": controller.checkpoint_writes,
            "checkpoint_quick_check": checkpoint_check,
            "checkpoint_decoded_session_id": decoded.get("session_id") == session_id if decoded else False,
            "checkpoint_bytes": checkpoint.path.stat().st_size,
            "research_db_bytes": journal.path.stat().st_size,
            "research_quick_check": research_quick_check,
            "research_rows": sizes,
            "samples": controller.samples,
        }
    finally:
        controller.close()
    return result


def validate_result(result):
    scenario = result["scenario"]
    health = result["health"]
    assert result["checkpoint_quick_check"] == "ok"
    assert result["research_quick_check"] == "ok"
    assert result["checkpoint_decoded_session_id"] is True
    assert health["database_write_failures"] == 0
    assert health["max_accepted_quote_age_seconds"] <= 60
    if scenario == "combined_day":
        expected_faults = {
            "quote_disconnect", "quote_stale", "quote_empty", "quote_partial_spread",
            "quote_future", "quote_429", "quote_missing_symbol", "candle_429",
            "candle_500", "cutoff_missing",
        }
        assert result["status"] == "complete"
        assert result["outcome"]["status"] == "complete"
        assert result["open_positions"] == 0
        assert result["fills"] == 4
        assert result["exit_reasons"] == {"mis_cutoff": 2}
        assert set(result["injected_faults"]) == expected_faults
        assert all(count >= 1 for count in result["injected_faults"].values())
        assert health["quote_batches_attempted"] >= 200
        assert health["quote_batches_with_accepted_data"] < health["quote_batches_attempted"]
        assert health["quote_batch_availability_pct"] > 90
        assert health["requested_quote_coverage_pct"] > 90
        assert health["feed_recoveries"] >= 6
        assert health["consecutive_feed_failures"] == 0
        assert health["strategy_scans"] >= 200
        assert health["rate_limit_occurrences"] >= 2
        assert health["candle_http_failures"] >= 2
        assert health["open_simulated_positions"] == 0
        assert health["completion_status"] == "complete"
    elif scenario == "cutoff_missing":
        assert result["status"] == "incomplete"
        assert result["outcome"]["status"] == "incomplete"
        assert result["open_positions"] == 2
        assert result["fills"] == 2
        assert result["exit_reasons"] == {}
        assert result["injected_faults"]["cutoff_missing"] >= 1
        assert health["quote_batches_attempted"] >= 200
        assert health["consecutive_feed_failures"] >= 3
        assert health["feed_recoveries"] == 0
        assert health["open_simulated_positions"] == 2
        assert health["completion_status"] == "incomplete"
    else:
        raise ValueError(f"Unknown scenario: {scenario}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", choices=("all", "combined_day", "cutoff_missing"), default="all",
    )
    parser.add_argument("--output", type=Path, help="Optional path to write the JSON results.")
    args = parser.parse_args()
    scenarios = (
        ("combined_day", "cutoff_missing") if args.scenario == "all" else (args.scenario,)
    )
    results = []
    for scenario in scenarios:
        with TemporaryDirectory(prefix="paper-fault-") as folder:
            result = run_scenario(Path(folder), scenario)
        validate_result(result)
        results.append(result)
    rendered = json.dumps(results, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
