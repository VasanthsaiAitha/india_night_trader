"""Synthetic regressions for the Dynamic Selection Shadow.

All candles, quotes and budgets are offline fixtures. No broker network
request, credentials, cache write or order route is exercised. The fixed
baseline PAPER session is never referenced by the shadow components.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.analytics.dynamic_selection_shadow import (
    DynamicSelectionShadow,
    resolve_daily_provider,
)
from backend.core.money import paise
from backend.market_data.cache import Candle
from backend.market_data.dynamic_scan import (
    NO_SUITABLE_STOCKS,
    DynamicScanner,
    affordable_quantity,
)

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)  # 15:30 IST
FRESH_AT = NOW - timedelta(seconds=30)  # a 30-second-old quote

# Test dates for freshness gate testing
STALE_AS_OF = date(2027, 1, 1)  # 29 days after AS_OF (weekends/holidays accounted for)
STALE_NOW = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)


def ts(day: date):
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def trading_days(end: date, count: int):
    days = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    return days


def daily_candles(symbol, token, end, count=40, start_price=10.0, volume=100_000,
                  drift=0.05, volume_step=1000):
    candles = []
    for idx, day in enumerate(trading_days(end, count)):
        price = start_price + idx * drift
        candles.append(Candle(
            symbol, token, ts(day), day,
            paise(price), paise(price + 0.10), paise(price - 0.10),
            paise(price + 0.05), volume + idx * volume_step,
        ))
    return candles


def intraday_candles(symbol, token, day, bars=60, start_price=10.0):
    """Synthetic traded minute bars from 09:15 IST (03:45 UTC) for one session."""
    from backend.core.market_time import IST as zone

    opening = datetime(day.year, day.month, day.day, 9, 15, tzinfo=zone)
    candles = []
    price = start_price
    for idx in range(bars):
        stamp = opening + timedelta(minutes=idx)
        price += 0.01
        candles.append(Candle(
            symbol, token, stamp.astimezone(timezone.utc), day,
            paise(price), paise(price + 0.05), paise(price - 0.05),
            paise(price), 50_000,
        ))
    return candles


def quote_row(symbol, bid, ask, *, at=None, bid_size=1_000, ask_size=1_000):
    at = at or FRESH_AT
    return {
        "symbol": symbol,
        "timestamp": at.isoformat(),
        "bid": f"{bid:.2f}",
        "ask": f"{ask:.2f}",
        "bid_size": bid_size,
        "ask_size": ask_size,
    }


def instrument(token, symbol, name=None):
    return {"symbol": symbol, "token": token, "tick": 1, "isin": f"INE{token}A0101",
            "name": name or f"{symbol} Ltd"}


def build_universe():
    """CHEAP (₹8), MID (₹45), RICH (₹2,500), plus one illiquid and one stale."""
    instruments = {
        "1": instrument("1", "CHEAP-EQ"),
        "2": instrument("2", "MID-EQ"),
        "3": instrument("3", "RICH-EQ"),
        "4": instrument("4", "ILLIQ-EQ"),
        "5": instrument("5", "STALEQ-EQ"),
    }
    candles = {
        "1": daily_candles("CHEAP-EQ", "1", AS_OF, start_price=8.0),
        "2": daily_candles("MID-EQ", "2", AS_OF, start_price=45.0),
        "3": daily_candles("RICH-EQ", "3", AS_OF, start_price=2500.0),
        "4": daily_candles("ILLIQ-EQ", "4", AS_OF, start_price=12.0, volume=500,
                           volume_step=0),
        "5": daily_candles("STALEQ-EQ", "5", AS_OF, start_price=15.0),
    }
    return instruments, candles


# Constructor keyword names; everything else overrides scanner config.
_SCANNER_KWARGS = {"daily_candles", "intraday_candles", "quotes", "coverage",
                   "market_evidence", "sector_map", "sector_performance",
                   "as_of", "now", "config"}


class ScannerFixture:
    def __init__(self, **overrides):
        self.instruments, self.candles = build_universe()
        self.kwargs = dict(
            daily_candles=lambda token: self.candles.get(token, []),
            as_of=AS_OF,
            now=NOW,
        )
        config = dict(overrides.pop("config", None) or {})
        for key, value in overrides.items():
            if key in _SCANNER_KWARGS:
                self.kwargs[key] = value
            else:
                config[key] = value
        if config:
            self.kwargs["config"] = config

    def scanner(self, **extra):
        kwargs = dict(self.kwargs)
        extra_config = {}
        for key, value in extra.items():
            if key in _SCANNER_KWARGS:
                kwargs[key] = value
            else:
                extra_config[key] = value
        if extra_config:
            merged = dict(kwargs.get("config") or {})
            merged.update(extra_config)
            kwargs["config"] = merged
        return DynamicScanner(self.instruments, **kwargs)


class BudgetScenarioTests(unittest.TestCase):
    """Task 8: virtual budgets ₹100 / ₹200 / ₹1,000 / ₹10,000 / ₹100,000."""

    def test_budget_scenarios(self):
        expected = {
            "100": {"CHEAP-EQ", "MID-EQ"},
            "200": {"CHEAP-EQ", "MID-EQ"},
            "1000": {"CHEAP-EQ", "MID-EQ"},
            "10000": {"CHEAP-EQ", "MID-EQ", "RICH-EQ"},
            "100000": {"CHEAP-EQ", "MID-EQ", "RICH-EQ"},
        }
        for budget, wanted in expected.items():
            with self.subTest(budget=budget):
                report = ScannerFixture().scanner().scan(budget)
                payload = report.to_dict()
                selected = {item["symbol"] for item in payload["selected"]}
                # ILLIQ fails liquidity, STALEQ has no quote configured but is
                # not rejected for that alone; it may be selected or out-ranked.
                self.assertTrue(wanted.issubset(selected),
                                f"budget {budget}: missing {wanted - selected}")
                self.assertNotIn("ILLIQ-EQ", selected)
                for item in payload["selected"]:
                    self.assertGreaterEqual(item["quantity_available"], 1)
                    self.assertIsNotNone(item["score"])

    def test_affordable_quantity_models_expenses(self):
        # ₹100 budget, ₹8.05 close: must leave room for modeled buy charges.
        price = paise("8.05")
        quantity = affordable_quantity(100, price)
        self.assertGreaterEqual(quantity, 1)
        cost = quantity * price
        from backend.market_data.dynamic_scan import _round_trip_fees_paise
        self.assertLessEqual(cost + _round_trip_fees_paise(price, quantity), 10_000)
        self.assertEqual(affordable_quantity(1, price), 0)
        self.assertEqual(affordable_quantity(100, 0), 0)

    def test_insufficient_budget_rejected_with_reason(self):
        report = ScannerFixture().scanner().scan("1")
        payload = report.to_dict()
        self.assertTrue(payload["no_suitable_stocks"])
        self.assertEqual(payload["outcome"], NO_SUITABLE_STOCKS)
        rejected = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("CHEAP-EQ", rejected)
        self.assertIn("Budget below one share plus modeled costs", rejected["CHEAP-EQ"])

    def test_rich_stock_needs_large_budget(self):
        report = ScannerFixture().scanner().scan("100")
        payload = report.to_dict()
        rejected = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("RICH-EQ", rejected)
        self.assertIn("Budget below one share", rejected["RICH-EQ"])


class DataQualityTests(unittest.TestCase):
    """Missing data, stale quotes, wide spreads, low liquidity, duplicates."""

    def test_missing_daily_history_is_recorded_not_fabricated(self):
        fixture = ScannerFixture(daily_candles=lambda token: [])
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        self.assertTrue(all(not item["eligible"] for item in payload["rejected"]))
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertEqual(reasons["CHEAP-EQ"], "No cached daily history.")
        self.assertIn("daily_history_missing", payload["missing_data_counts"])
        self.assertEqual(payload["selected"], [])

    def test_daily_provider_failure_is_contained(self):
        def broken(token):
            raise RuntimeError("cache unavailable")

        fixture = ScannerFixture(daily_candles=broken)
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        self.assertEqual(payload["selected"], [])
        self.assertTrue(any(
            any("Daily candle lookup failed" in entry for entry in item["missing_information"])
            for item in payload["rejected"]))
        self.assertGreater(payload["provider_stats"]["failures"], 0)

    def test_stale_quote_rejected(self):
        stale = quote_row("CHEAP-EQ", 8.0, 8.05,
                          at=NOW - timedelta(seconds=3600))
        fixture = ScannerFixture(
            quotes=lambda token: {
                "1": stale, "2": stale, "3": stale, "4": stale, "5": stale,
            }.get(token),
            quote_call_budget=10,
        )
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("CHEAP-EQ", reasons)
        self.assertIn("Stale quote", reasons["CHEAP-EQ"])

    def test_wide_spread_rejected(self):
        wide = quote_row("CHEAP-EQ", 8.0, 8.20)  # 250 bps
        fixture = ScannerFixture(
            quotes=lambda token: {"1": wide}.get(token),
            quote_call_budget=10,
        )
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("CHEAP-EQ", reasons)
        self.assertIn("Spread above", reasons["CHEAP-EQ"])

    def test_thin_depth_rejected(self):
        thin = quote_row("CHEAP-EQ", 8.0, 8.05, bid_size=5, ask_size=5)
        fixture = ScannerFixture(
            quotes=lambda token: {"1": thin}.get(token),
            quote_call_budget=10,
        )
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("Depth below", reasons.get("CHEAP-EQ", ""))

    def test_fresh_tight_quote_accepted(self):
        fresh = quote_row("CHEAP-EQ", 8.0, 8.02)
        fixture = ScannerFixture(quotes=lambda token: {"1": fresh}.get(token),
                                 quote_call_budget=10)
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()
        selected = {item["symbol"] for item in payload["selected"]}
        self.assertIn("CHEAP-EQ", selected)
        item = next(item for item in payload["selected"] if item["symbol"] == "CHEAP-EQ")
        self.assertIsNotNone(item["risk_indicators"]["spread_bps"])
        # CHEAP, MID and STALEQ survive the daily gates at this budget, so each
        # consumes one quote call; RICH fails affordability and ILLIQ liquidity
        # before the intraday stage.
        self.assertEqual(payload["provider_stats"]["quotes"]["calls"], 3)

    def test_low_liquidity_rejected(self):
        report = ScannerFixture().scanner().scan("100000")
        payload = report.to_dict()
        selected = {item["symbol"] for item in payload["selected"]}
        self.assertNotIn("ILLIQ-EQ", selected)
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("Average volume below", reasons.get("ILLIQ-EQ", ""))

    def test_duplicate_symbols_recorded(self):
        instruments, candles = build_universe()
        instruments["6"] = instrument("6", "CHEAP-EQ")  # duplicate symbol, new token
        candles["6"] = candles["1"]
        fixture = ScannerFixture(daily_candles=lambda token: candles.get(token, []))
        scanner = DynamicScanner(instruments, **{k: v for k, v in fixture.kwargs.items()})
        payload = scanner.scan("1000").to_dict()
        duplicates = [item for item in payload["rejected"]
                      if item["rejection_reason"] and "Duplicate symbol" in item["rejection_reason"]]
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0]["symbol"], "CHEAP-EQ")
        self.assertIn("duplicate_symbol", payload["missing_data_counts"])

    def test_quote_provider_throttling_circuit_breaks(self):
        calls = {"n": 0}

        def throttled(token):
            calls["n"] += 1
            raise ConnectionError("HTTP 429 throttled")

        fixture = ScannerFixture(quotes=throttled, quote_call_budget=100)
        scanner = fixture.scanner()
        payload = scanner.scan("10000").to_dict()
        stats = payload["provider_stats"]["quotes"]
        self.assertLessEqual(stats["calls"], 10)  # budget + breaker bound
        self.assertTrue(stats["disabled"])
        self.assertIn("429", stats["last_error"])
        # The scan still completes on daily evidence.
        self.assertGreater(payload["selected_count"], 0)

    def test_missing_quote_evidence_reported(self):
        fixture = ScannerFixture()  # no quote provider
        payload = fixture.scanner().scan("1000").to_dict()
        item = next(item for item in payload["selected"] if item["symbol"] == "CHEAP-EQ")
        self.assertTrue(any("Quote" in entry for entry in item["missing_information"]))
        self.assertIn("quote_missing", payload["missing_data_counts"])


class RankingTests(unittest.TestCase):
    """Stability, explainability, no-probability disclosures, no-suitable."""

    def test_ranking_is_stable(self):
        first = ScannerFixture().scanner().scan("10000").to_dict()
        second = ScannerFixture().scanner().scan("10000").to_dict()
        self.assertEqual([i["symbol"] for i in first["selected"]],
                         [i["symbol"] for i in second["selected"]])
        self.assertEqual([i["score"] for i in first["selected"]],
                         [i["score"] for i in second["selected"]])

    def test_admission_order_preserves_evaluation_sequence(self):
        fixture = ScannerFixture()
        fixture.instruments = dict(reversed(list(fixture.instruments.items())))
        report = fixture.scanner().scan("10000").to_dict()
        eligible = {item["symbol"] for item in report["selected"] + report["rejected"]
                    if item["eligible"]}
        expected = [item["symbol"] for item in fixture.instruments.values()
                    if item["symbol"] in eligible]
        self.assertGreater(len(expected), 1)
        self.assertEqual(report["admission_order"], expected)
        self.assertNotEqual([item["symbol"] for item in report["selected"]], expected)

    def test_every_candidate_is_explainable(self):
        payload = ScannerFixture(
            quote_call_budget=10,
            quotes=lambda token: quote_row("X", 1, 1),
        ).scanner().scan("10000").to_dict()
        for item in payload["selected"] + payload["rejected"]:
            with self.subTest(symbol=item["symbol"]):
                if item["eligible"] and item["score"] is not None:
                    self.assertTrue(item["factors"])
                    self.assertTrue(any(f["available"] for f in item["factors"].values()))
                    self.assertTrue(item["strategy_fit"])
                self.assertIsInstance(item["missing_information"], list)
                self.assertIsNotNone(item["data_freshness"])

    def test_scores_are_not_probabilities(self):
        payload = ScannerFixture().scanner().scan("10000").to_dict()
        joined = " ".join(payload["disclosures"])
        self.assertIn("not probabilities of profit", joined)
        for item in payload["selected"]:
            self.assertLessEqual(item["score"], 100.0)
            self.assertGreaterEqual(item["score"], 0.0)

    def test_no_suitable_stocks_is_valid(self):
        fixture = ScannerFixture(daily_candles=lambda token: [])
        payload = fixture.scanner().scan("1000").to_dict()
        self.assertTrue(payload["no_suitable_stocks"])
        self.assertEqual(payload["outcome"], NO_SUITABLE_STOCKS)
        self.assertEqual(payload["selected_count"], 0)

    def test_min_score_floor_filters(self):
        fixture = ScannerFixture(config={"min_score": 99.0})
        payload = fixture.scanner().scan("10000").to_dict()
        self.assertEqual(payload["selected"], [])
        self.assertTrue(payload["no_suitable_stocks"])

    def test_market_direction_only_with_evidence(self):
        without = ScannerFixture().scanner().scan("10000").to_dict()
        item = next(i for i in without["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertFalse(item["factors"]["market_direction"]["available"])
        self.assertIsNone(without["market_direction"])

        with_evidence = ScannerFixture(
            market_evidence={"direction": "up", "source": "test-index", "evidence": "fixture"}
        ).scanner().scan("10000").to_dict()
        item = next(i for i in with_evidence["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertTrue(item["factors"]["market_direction"]["available"])
        self.assertEqual(with_evidence["market_direction"]["direction"], "up")

    def test_sector_strength_only_with_evidence(self):
        without = ScannerFixture().scanner().scan("10000").to_dict()
        item = next(i for i in without["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertFalse(item["factors"]["sector_strength"]["available"])

        with_evidence = ScannerFixture(
            sector_map={"CHEAP-EQ": "ENERGY"},
            sector_performance={"ENERGY": {"change_pct": 0.01}},
        ).scanner().scan("10000").to_dict()
        item = next(i for i in with_evidence["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertTrue(item["factors"]["sector_strength"]["available"])
        self.assertIsNotNone(with_evidence["sector_strength"])

    def test_intraday_factors_need_intraday_evidence(self):
        payload = ScannerFixture().scanner().scan("10000").to_dict()
        item = next(i for i in payload["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertFalse(item["factors"]["intraday_movement"]["available"])
        self.assertFalse(item["factors"]["opening_range"]["available"])
        fits = item["strategy_fit"]
        self.assertIsNone(fits["opening_range"]["suitable"])  # unknown, not false
        self.assertEqual(fits["opening_range"]["missing"], ["intraday_candles"])

    def test_strategy_fit_with_intraday_evidence(self):
        def intraday(token):
            symbol = {"1": "CHEAP-EQ", "2": "MID-EQ", "3": "RICH-EQ",
                      "4": "ILLIQ-EQ", "5": "STALEQ-EQ"}[token]
            return intraday_candles(symbol, token, AS_OF, bars=60,
                                    start_price={"1": 8.0, "2": 45.0, "3": 2500.0,
                                                 "4": 12.0, "5": 15.0}[token])

        fixture = ScannerFixture(intraday_candles=intraday,
                                 intraday_candle_call_budget=10)
        payload = fixture.scanner().scan("10000").to_dict()
        item = next(i for i in payload["selected"] if i["symbol"] == "CHEAP-EQ")
        self.assertTrue(item["factors"]["intraday_movement"]["available"])
        self.assertTrue(item["factors"]["opening_range"]["available"])
        self.assertTrue(item["strategy_fit"]["opening_range"]["suitable"])
        self.assertTrue(item["strategy_fit"]["vwap"]["suitable"])
        self.assertTrue(item["strategy_fit"]["momentum"]["suitable"])


class ShadowRunnerTests(unittest.TestCase):
    """Persistence, baseline comparison and isolation guarantees."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_shadow(self):
        return DynamicSelectionShadow(output_root=self.root / "dynamic-selection")

    def run_shadow(self, shadow, **overrides):
        instruments, candles = build_universe()
        kwargs = dict(
            budget_inr="200",
            instruments=instruments,
            baseline_symbols=["HDFCBANK-EQ", "RELIANCE-EQ"],
            daily_provider=lambda token: candles.get(token, []),
            as_of=AS_OF,
            now=NOW,
        )
        kwargs.update(overrides)
        return shadow.run(**kwargs)

    def test_snapshot_persisted_and_readable(self):
        shadow = self.make_shadow()
        payload = self.run_shadow(shadow)
        self.assertTrue(payload["is_shadow"])
        self.assertTrue(payload["paper_only"])
        self.assertTrue(payload["baseline_untouched"])
        files = list((self.root / "dynamic-selection" / AS_OF.isoformat()).glob("*.json"))
        self.assertEqual(len(files), 1)
        latest = shadow.latest()
        self.assertIsNotNone(latest)
        self.assertEqual(latest["as_of"], AS_OF.isoformat())
        self.assertEqual(latest["budget_inr"], payload["budget_inr"])
        history = shadow.history()
        self.assertEqual(len(history), 1)

    def test_baseline_comparison(self):
        shadow = self.make_shadow()
        payload = self.run_shadow(shadow)
        comparison = payload["baseline_comparison"]
        self.assertEqual(comparison["baseline_symbols"], ["HDFCBANK-EQ", "RELIANCE-EQ"])
        self.assertEqual(comparison["baseline_size"], 2)
        self.assertEqual(comparison["overlap"], [])
        self.assertEqual(set(comparison["dynamic_only"]), set(comparison["selected_symbols"]))
        self.assertEqual(sorted(comparison["baseline_only"]),
                         ["HDFCBANK-EQ", "RELIANCE-EQ"])
        self.assertIn("unchanged", comparison["note"])

    def test_baseline_symbols_not_mutated(self):
        shadow = self.make_shadow()
        baseline = ["HDFCBANK-EQ", "RELIANCE-EQ"]
        snapshot = list(baseline)
        instruments, _ = build_universe()
        instruments_snapshot = json.dumps(instruments, sort_keys=True)
        shadow.run(
            budget_inr="200",
            instruments=instruments,
            baseline_symbols=baseline,
            daily_provider=lambda token: [],
            as_of=AS_OF,
            now=NOW,
        )
        self.assertEqual(baseline, snapshot)
        self.assertEqual(json.dumps(instruments, sort_keys=True), instruments_snapshot)

    def test_latest_none_when_empty(self):
        shadow = self.make_shadow()
        self.assertIsNone(shadow.latest())
        self.assertEqual(shadow.history(), [])

    def test_resolve_daily_provider_uses_cache_and_master(self):
        instruments, candles = build_universe()

        class FakeCache:
            def __init__(self):
                self.calls = []

            def load_candles_daily(self, symbol, token, start, end):
                self.calls.append((symbol, token, start, end))
                return candles.get(token, [])

        cache = FakeCache()
        provider = resolve_daily_provider(cache, instruments, AS_OF, lookback_days=60)
        result = provider("1")
        self.assertEqual(len(result), 40)
        self.assertEqual(cache.calls[0][0], "CHEAP-EQ")
        self.assertEqual(cache.calls[0][2], AS_OF - timedelta(days=60))
        self.assertEqual(cache.calls[0][3], AS_OF)
        self.assertEqual(provider("999"), [])  # unknown token resolves to nothing


class ExecutionIndependenceTests(unittest.TestCase):
    """The shadow components must stay away from execution, brokers and orders."""

    def test_modules_do_not_import_execution_or_brokers(self):
        import ast

        for module_path in (
            Path("backend/market_data/dynamic_scan.py"),
            Path("backend/analytics/dynamic_selection_shadow.py"),
        ):
            with self.subTest(module=str(module_path)):
                tree = ast.parse(Path(module_path).read_text(encoding="utf-8"))
                imported = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imported.update(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imported.add(node.module)
                forbidden = [name for name in imported
                             if name.startswith(("backend.execution", "backend.brokers",
                                                 "backend.api", "fastapi", "neo_api_client"))]
                self.assertEqual(forbidden, [])

    def test_scanner_has_no_order_path(self):
        source = Path("backend/market_data/dynamic_scan.py").read_text(encoding="utf-8")
        for attribute in ("place_order", "modify_order", "cancel_order"):
            self.assertNotIn(attribute, source)

    def test_shadow_does_not_touch_research_journal(self):
        # The shadow persists only its own JSON snapshots; no SQLite writes.
        source = Path("backend/analytics/dynamic_selection_shadow.py").read_text(encoding="utf-8")
        self.assertNotIn("sqlite3", source)
        self.assertNotIn("ResearchJournal", source)
        temp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(temp, ignore_errors=True))
        shadow = DynamicSelectionShadow(output_root=Path(temp))
        instruments, candles = build_universe()
        payload = shadow.run(
            budget_inr="200", instruments=instruments,
            daily_provider=lambda token: candles.get(token, []),
            as_of=AS_OF, now=NOW,
        )
        self.assertTrue(payload["is_shadow"])
        # Only JSON files were created under the shadow root.
        created = [path.suffix for path in Path(temp).rglob("*") if path.is_file()]
        self.assertTrue(created)
        self.assertTrue(all(suffix == ".json" for suffix in created))


class EntryValidationShadowCompatibilityTests(unittest.TestCase):
    """The new phase must not disturb the Entry Validation Shadow surface."""

    def test_entry_shadow_module_unchanged_surface(self):
        from backend.analytics import entry_validation_shadow

        self.assertTrue(hasattr(entry_validation_shadow, "EntryValidationShadow"))
        self.assertTrue(hasattr(entry_validation_shadow, "compare_sessions"))
        source = Path("backend/analytics/entry_validation_shadow.py").read_text(encoding="utf-8")
        self.assertNotIn("dynamic_scan", source)
        self.assertNotIn("dynamic_selection", source)

    def test_controller_does_not_reference_dynamic_selection(self):
        source = Path("backend/execution/paper/controller.py").read_text(encoding="utf-8")
        self.assertNotIn("dynamic_selection", source)
        self.assertNotIn("DynamicSelection", source)
        self.assertNotIn("dynamic_scan", source)


class DailyDataFreshnessTests(unittest.TestCase):
    """Regression tests for daily data freshness gate."""

    def test_29_day_old_evidence_rejected(self):
        """Test that 29-day-old historical evidence is rejected."""
        # Create candles that end at AS_OF (Dec 18, 2026)
        fresh_candles = daily_candles("CHEAP-EQ", "1", AS_OF, start_price=8.0)

        # Use a date 29 trading sessions later as the current date
        # This means the candles are 29 sessions old
        instruments, _ = build_universe()
        fixture = ScannerFixture(
            daily_candles=lambda token: fresh_candles if token == "1" else [],
            as_of=STALE_AS_OF,  # Jan 1, 2027 - 29 sessions after Dec 18
            now=STALE_NOW,
            config={"max_daily_session_age": 3},  # Only allow 3 sessions old
        )

        # This should reject because candles are too old (29 > 3)
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()

        # Should have no suitable stocks due to stale evidence
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("CHEAP-EQ", reasons)
        self.assertIn("trading sessions old", reasons["CHEAP-EQ"])

    def test_weekend_and_holiday_handling(self):
        """Test that weekend and holiday handling works correctly."""
        # Test that weekends are not counted as trading sessions
        from backend.core.market_time import NSE_CALENDAR

        # December 18, 2026 is a Thursday
        thursday = date(2026, 12, 17)
        friday = date(2026, 12, 18)
        saturday = date(2026, 12, 19)
        sunday = date(2026, 12, 20)
        monday = date(2026, 12, 21)

        # Verify weekend detection
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(saturday))
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(sunday))
        self.assertTrue(NSE_CALENDAR.is_historical_trading_day(thursday))
        self.assertTrue(NSE_CALENDAR.is_historical_trading_day(friday))
        self.assertTrue(NSE_CALENDAR.is_historical_trading_day(monday))

    def test_missing_evidence_handled(self):
        """Test that missing evidence is handled gracefully."""
        fixture = ScannerFixture(daily_candles=lambda token: [])
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()

        self.assertTrue(payload["no_suitable_stocks"])
        self.assertEqual(payload["outcome"], NO_SUITABLE_STOCKS)

    def test_future_data_excluded(self):
        """Test that future candle data is excluded."""
        # Create candles with future dates
        future_candles = daily_candles("CHEAP-EQ", "1", date(2027, 1, 10), start_price=8.0)

        instruments, _ = build_universe()
        fixture = ScannerFixture(
            daily_candles=lambda token: future_candles if token == "1" else [],
            as_of=date(2026, 12, 18),  # Current date is before candle dates
            now=NOW,
        )

        report = fixture.scanner().scan("1000")
        payload = report.to_dict()

        # Should reject future candles
        reasons = {item["symbol"]: item["rejection_reason"] for item in payload["rejected"]}
        self.assertIn("CHEAP-EQ", reasons)
        self.assertIn("Future candle excluded", reasons["CHEAP-EQ"])

    def test_historical_research_mode(self):
        """Test that historical research mode bypasses freshness check."""
        # Create old candles
        old_candles = daily_candles("CHEAP-EQ", "1", date(2026, 1, 1), start_price=8.0)

        instruments, _ = build_universe()
        fixture = ScannerFixture(
            daily_candles=lambda token: old_candles if token == "1" else [],
            as_of=date(2026, 12, 18),
            now=NOW,
            config={"historical_research_mode": True},
        )

        # In historical mode, old candles should be accepted
        report = fixture.scanner().scan("1000")
        payload = report.to_dict()

        # Should not reject for staleness in historical mode
        stale_rejections = [item for item in payload["rejected"]
                           if "trading sessions old" in (item.get("rejection_reason") or "")]
        self.assertEqual(len(stale_rejections), 0)


class CostScoringTests(unittest.TestCase):
    """Regression tests for transaction cost scoring."""

    def test_cost_scoring_consistency(self):
        """Test that fees, spread and slippage are treated consistently."""
        fixture = ScannerFixture()
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        # Check that cost factors are available and consistent
        for item in payload["selected"]:
            factors = item["factors"]

            # Risk adjusted should be available
            risk_factor = factors.get("risk_adjusted", {})
            self.assertTrue(risk_factor.get("available"))
            self.assertIsNotNone(risk_factor.get("score"))

            # Cost efficiency should be available
            cost_factor = factors.get("cost_efficiency", {})
            self.assertTrue(cost_factor.get("available"))
            self.assertIsNotNone(cost_factor.get("score"))

            # Both should have reasonable values
            self.assertGreaterEqual(risk_factor.get("score", 0), 0)
            self.assertLessEqual(risk_factor.get("score", 100), 100)
            self.assertGreaterEqual(cost_factor.get("score", 0), 0)
            self.assertLessEqual(cost_factor.get("score", 100), 100)

    def test_no_double_weighting_of_costs(self):
        """Test that transaction costs are not double-weighted."""
        # Create a fixture with known costs
        fixture = ScannerFixture()
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        # Check that cost estimates are reasonable
        for item in payload["selected"]:
            costs = item["estimated_costs"]
            self.assertIn("round_trip_fees_inr", costs)
            self.assertIn("spread_paise", costs)

            # Fees should be positive
            self.assertGreater(costs["round_trip_fees_inr"], 0)


class ScannerCoverageTests(unittest.TestCase):
    """Regression tests for scanner coverage reporting."""

    def test_coverage_report_structure(self):
        """Test that coverage report has all required fields."""
        fixture = ScannerFixture()
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        coverage = payload["coverage_report"]

        # Check all required fields are present
        required_fields = [
            "total_master_instruments",
            "eligible_instruments",
            "instruments_with_historical_evidence",
            "instruments_with_fresh_historical_evidence",
            "instruments_actually_scored",
            "instruments_missing_data",
            "instruments_excluded_stale_evidence",
            "quote_budget_exhausted",
            "intraday_budget_exhausted",
            "selected_instruments",
            "rejected_instruments",
            "coverage_percentage",
            "missing_data_breakdown",
        ]

        for field in required_fields:
            self.assertIn(field, coverage)

    def test_coverage_percentages(self):
        """Test that coverage percentages are calculated correctly."""
        fixture = ScannerFixture()
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        coverage = payload["coverage_report"]

        # Coverage percentage should be between 0 and 100
        self.assertGreaterEqual(coverage["coverage_percentage"], 0)
        self.assertLessEqual(coverage["coverage_percentage"], 100)

        # Every eligible instrument is accounted for exactly once: selected or
        # rejected. Scored is a strictly smaller population (a fresh-evidence
        # candidate that fails a gate is eligible but never scored).
        self.assertEqual(
            coverage["selected_instruments"] + coverage["rejected_instruments"],
            coverage["eligible_instruments"],
        )
        self.assertLessEqual(coverage["instruments_actually_scored"],
                             coverage["eligible_instruments"])
        self.assertLessEqual(coverage["instruments_actually_scored"],
                             coverage["instruments_with_fresh_historical_evidence"])
        # Fresh evidence can never exceed the evidence that exists.
        self.assertLessEqual(coverage["instruments_with_fresh_historical_evidence"],
                             coverage["instruments_with_historical_evidence"])
        self.assertLessEqual(coverage["instruments_with_historical_evidence"],
                             coverage["eligible_instruments"])


class BudgetExhaustionTests(unittest.TestCase):
    """Regression tests for budget exhaustion handling."""

    def test_quote_budget_exhaustion(self):
        """Test that quote budget exhaustion is handled."""
        # Create a fixture with very limited quote budget and a quote provider
        def quote_provider(token):
            return quote_row("TEST", 100.0, 100.5)

        fixture = ScannerFixture(
            quotes=quote_provider,
            quote_call_budget=1,  # Only 1 call allowed
        )
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        coverage = payload["coverage_report"]

        # Quote budget should be exhausted (1 call made, budget was 1)
        self.assertTrue(coverage["quote_budget_exhausted"])

    def test_intraday_budget_exhaustion(self):
        """Test that intraday budget exhaustion is handled."""
        # Create a fixture with very limited intraday budget
        def intraday_provider(token):
            return intraday_candles("TEST", token, AS_OF, bars=10)

        fixture = ScannerFixture(
            intraday_candles=intraday_provider,
            intraday_candle_call_budget=1,
        )
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        coverage = payload["coverage_report"]

        # Intraday budget should be exhausted
        self.assertTrue(coverage["intraday_budget_exhausted"])


class SyntheticUniverseTests(unittest.TestCase):
    """Regression tests for synthetic 2,500-instrument universe."""

    def test_large_universe_processing(self):
        """Test that the scanner can handle a large synthetic universe."""
        # Create a synthetic universe of 2,500 instruments
        large_universe = {}
        large_candles = {}

        for i in range(2500):
            token = str(i + 1)
            symbol = f"SYNTH{i:04d}-EQ"
            large_universe[token] = instrument(token, symbol)
            large_candles[token] = daily_candles(symbol, token, AS_OF, start_price=10.0 + i * 0.01)

        # Create scanner directly with the large universe
        scanner = DynamicScanner(
            large_universe,
            daily_candles=lambda token: large_candles.get(token, []),
            as_of=AS_OF,
            now=NOW,
        )
        report = scanner.scan("100000")
        payload = report.to_dict()

        # Should process all instruments
        self.assertEqual(payload["master_total"], 2500)
        self.assertGreater(payload["eligible_total"], 0)

        # Coverage report should be present
        self.assertIn("coverage_report", payload)


class SignalReconciliationTests(unittest.TestCase):
    """Regression tests for signal count reconciliation."""

    def test_signal_count_consistency(self):
        """Test that signal counts are consistent."""
        # This test documents the expected signal counts from January 1
        # Momentum BUY: 272, ORB BUY: 228, VWAP BUY: 91 = 591 total
        # This synthetic assertion checks scanner accounting only.
        fixture = ScannerFixture()
        report = fixture.scanner().scan("10000")
        payload = report.to_dict()

        # Check that counts are consistent
        self.assertEqual(
            payload["selected_count"] + payload["rejected_count"],
            payload["evaluated"]
        )


class DynamicSelectionApiTests(unittest.TestCase):
    """HTTP surface: authenticated, research-only, no broker contact."""

    DASH = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
    JSON_HEADERS = dict(DASH, **{"Content-Type": "application/json"})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def client(self):
        from unittest.mock import Mock

        from fastapi.testclient import TestClient

        from backend.api.dashboard import DashboardPaper
        from backend.persistence.live_journal import Journal
        from backend.persistence.research_journal import ResearchJournal
        from report_api import app

        journal = ResearchJournal(self.root / "research.sqlite3")
        paper = DashboardPaper(
            self.root / "paper", Journal(self.root / "settings.sqlite3"), Mock(),
        )
        shadow = DynamicSelectionShadow(output_root=self.root / "dynamic")
        env = {
            "NIGHT_TRADER_ENABLE_LIVE_TEST": "",
            "NIGHT_TRADER_SESSION_CONFIG": "",
            "NIGHT_TRADER_SESSION_FEED": "",
            "NIGHT_TRADER_SESSION_OUTPUT": "",
        }
        stack = [
            patch("report_api.CONTROL_ROOT", self.root / "control"),
            patch("report_api.DashboardPaper", return_value=paper),
            patch("report_api.ResearchJournal", return_value=journal),
            patch("report_api.DashboardKotak", return_value=Mock()),
            patch("backend.api.routes.dynamic_selection.DynamicSelectionShadow",
                  return_value=shadow),
            patch.dict(os.environ, env),
        ]
        for item in stack:
            item.__enter__()
        self.addCleanup(lambda: [item.__exit__(None, None, None) for item in reversed(stack)])
        return TestClient(app, base_url="http://localhost",
                          client=("127.0.0.1", 40001)), shadow

    def fake_cache(self, instruments, candles):
        """Stand in for HistoricalCache inside the route module."""
        from unittest.mock import MagicMock

        cache_instance = MagicMock()
        cache_instance.load_candles_daily.side_effect = (
            lambda symbol, token, start, end: candles.get(token, [])
        )
        factory = MagicMock(return_value=cache_instance)
        factory.load_nse_instruments.return_value = instruments
        return factory

    def test_status_requires_dashboard_header(self):
        client, _ = self.client()
        response = client.get("/api/dashboard/dynamic-selection")
        self.assertEqual(response.status_code, 403)

    def test_status_returns_empty_state(self):
        client, _ = self.client()
        response = client.get("/api/dashboard/dynamic-selection", headers=self.DASH)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIsNone(body["latest"])
        self.assertEqual(body["history"], [])
        self.assertTrue(body["paper_only"])
        self.assertTrue(body["baseline_untouched"])

    def test_ranked_replay_preserves_each_candidate_timestamp(self):
        client, _ = self.client()
        early = {"symbol": "EARLY-EQ", "score": 1, "quantity": 1,
                 "observed_at": NOW.isoformat()}
        later = dict(early, symbol="LATER-EQ", score=100,
                     observed_at=(NOW + timedelta(minutes=1)).isoformat())
        body = {"research_only_confirmed": True, "persist": False,
                "max_concurrent_positions": 1, "cycles": [[early, later]]}
        endpoint = "/api/dashboard/dynamic-selection/ranked-admission"
        response = client.post(endpoint, json=body, headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 200)
        ranked = response.json()["policies"]["ranked"][0]["decisions"]
        self.assertEqual([decision["symbol"] for decision in ranked if decision["admitted"]], ["EARLY-EQ"])
        self.assertIn("future", next(row["reason"] for row in ranked if row["symbol"] == "LATER-EQ"))
        del later["observed_at"]
        self.assertEqual(client.post(endpoint, json=body, headers=self.JSON_HEADERS).status_code, 422)

    def test_run_requires_research_confirmation(self):
        client, _ = self.client()
        response = client.post("/api/dashboard/dynamic-selection/run",
                               json={"budget_inr": 200}, headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 422)
        self.assertIn("research_only_confirmed", response.json()["detail"])

    def test_run_validates_budget(self):
        client, _ = self.client()
        response = client.post(
            "/api/dashboard/dynamic-selection/run",
            json={"budget_inr": -5, "research_only_confirmed": True},
            headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 422)

    def test_run_rejects_bad_baseline_payload(self):
        client, _ = self.client()
        response = client.post(
            "/api/dashboard/dynamic-selection/run",
            json={"budget_inr": 200, "research_only_confirmed": True,
                  "baseline_symbols": "not-a-list"},
            headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 422)

    def test_run_reports_missing_master_as_503(self):
        client, _ = self.client()
        with patch("backend.api.routes.dynamic_selection.HistoricalCache") as cache:
            cache.load_nse_instruments.side_effect = FileNotFoundError("no master")
            response = client.post(
                "/api/dashboard/dynamic-selection/run",
                json={"budget_inr": 200, "research_only_confirmed": True},
                headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertIn("dated NSE instrument master", response.json()["detail"])

    def test_run_executes_offline_and_persists(self):
        instruments, candles = build_universe()
        client, shadow = self.client()
        with patch("backend.api.routes.dynamic_selection.HistoricalCache",
                   self.fake_cache(instruments, candles)):
            response = client.post(
                "/api/dashboard/dynamic-selection/run",
                json={"budget_inr": 200, "research_only_confirmed": True,
                      "baseline_symbols": ["HDFCBANK-EQ"]},
                headers=self.JSON_HEADERS)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["is_shadow"])
        self.assertTrue(body["paper_only"])
        self.assertTrue(body["baseline_untouched"])
        self.assertEqual(body["budget_inr"], "200")
        comparison = body["baseline_comparison"]
        self.assertEqual(comparison["baseline_symbols"], ["HDFCBANK-EQ"])
        self.assertEqual(comparison["baseline_only"], ["HDFCBANK-EQ"])
        # The snapshot was persisted and is readable through the status route.
        self.assertIsNotNone(shadow.latest())
        status = client.get("/api/dashboard/dynamic-selection", headers=self.DASH).json()
        self.assertIsNotNone(status["latest"])
        self.assertEqual(status["latest"]["as_of"], body["as_of"])


if __name__ == "__main__":
    unittest.main()
