"""Offline regressions for ranked admission, the daily pipeline, staged scanning,
the coverage/freshness corrections and full-universe benchmarking.

Synthetic fixtures only. No broker network request, credentials, cache write or
order route is exercised. The fixed baseline PAPER session is never referenced.
"""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from typing import Optional
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path

from backend.analytics.ranked_admission_shadow import (
    CycleCandidate,
    RankedAdmissionShadow,
    build_cycle_from_scan,
)
from backend.core.market_time import NSE_CALENDAR
from backend.core.money import paise
from backend.market_data.cache import Candle
from backend.market_data.daily_pipeline import DailyPipeline, PipelineError
from backend.market_data.dynamic_scan import DynamicScanner
from backend.market_data.staged_scanner import StagedScanner

AS_OF = date(2026, 12, 18)  # Friday
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def ts_(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def trading_sessions(end: date, count: int) -> list[date]:
    days, day = [], end
    while len(days) < count:
        if NSE_CALENDAR.is_historical_trading_day(day):
            days.append(day)
        day -= timedelta(days=1)
    return list(reversed(days))


def candles(symbol, token, end, count=40, price0=10.0, volume=100_000):
    out, day = [], end
    price = price0
    for day in trading_sessions(end, count):
        out.append(Candle(symbol, token, ts_(day), day, paise(price), paise(price + .1),
                          paise(price - .1), paise(price + .05), volume))
        price += 0.05
    return out


def instrument(token, symbol):
    return {"symbol": symbol, "token": token, "tick": 1, "isin": f"INE{token}A0101"}


def universe(size, start_price=10.0, volume=100_000):
    return {str(i + 1): instrument(str(i + 1), f"SYN{i:04d}-EQ") for i in range(size)}


def scan_of(instruments, candle_map, budget="10000", as_of=AS_OF, **cfg):
    scanner = DynamicScanner(
        instruments, daily_candles=lambda t: candle_map.get(t, []),
        as_of=as_of, now=NOW, config=cfg or None)
    return scanner.scan(budget).to_dict()


# ---------------------------------------------------------------------------
# Phase 1 corrections
# ---------------------------------------------------------------------------
class FreshnessGateTests(unittest.TestCase):
    def test_session_age_is_zero_for_same_day_evidence(self):
        """Same-day evidence is age 0, not 1 (D1 off-by-one)."""
        candles_map = {"1": candles("A-EQ", "1", AS_OF)}
        payload = scan_of({"1": instrument("1", "A-EQ")}, candles_map, "10000")
        item = payload["selected"][0]
        self.assertEqual(item["data_freshness"]["daily_session_age"], 0)
        self.assertEqual(item["data_freshness"]["daily_freshness_status"], "fresh")

    def test_previous_session_age_is_one(self):
        prev = NSE_CALENDAR.previous_trading_day(AS_OF - timedelta(days=1))
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", prev)}, "10000")
        self.assertEqual(payload["selected"][0]["data_freshness"]["daily_session_age"], 1)

    def test_stale_evidence_rejected_and_counted(self):
        old = NSE_CALENDAR.previous_trading_day(
            NSE_CALENDAR.previous_trading_day(AS_OF - timedelta(days=1)) - timedelta(days=10))
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", old)}, "10000")
        self.assertTrue(payload["no_suitable_stocks"])
        reasons = [i["rejection_reason"] for i in payload["rejected"]]
        self.assertTrue(any("DAILY EVIDENCE STALE" in (r or "") for r in reasons))
        self.assertEqual(payload["coverage_report"]["instruments_excluded_stale_evidence"], 1)

    def test_weekends_do_not_inflate_age(self):
        """A weekend adds no sessions: Friday->Monday is age 1, not age 3."""
        friday = date(2026, 12, 18)
        monday = date(2026, 12, 21)
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2026, 12, 19)))
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2026, 12, 20)))
        scanner = DynamicScanner(
            {"1": instrument("1", "A-EQ")},
            daily_candles=lambda t: candles("A-EQ", "1", friday),
            as_of=monday, now=datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc))
        payload = scanner.scan("10000").to_dict()
        self.assertEqual(payload["selected"][0]["data_freshness"]["daily_session_age"], 1,
                         "Sat+Sun must not be counted as trading sessions")

    def test_holiday_as_of_adds_no_session(self):
        """Republic Day 2027 is not a session, so a Mon candle is age 0 on Tue."""
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2027, 1, 26)))
        scanner = DynamicScanner(
            {"1": instrument("1", "A-EQ")},
            daily_candles=lambda t: candles("A-EQ", "1", date(2027, 1, 25)),
            as_of=date(2027, 1, 26),
            now=datetime(2027, 1, 26, 10, 0, tzinfo=timezone.utc))
        payload = scanner.scan("10000").to_dict()
        self.assertEqual(payload["selected"][0]["data_freshness"]["daily_session_age"], 0)

    def test_holiday_between_sessions_does_not_count(self):
        """Jan 25 (Mon) -> Jan 27 (Wed) spans the Jan 26 holiday: age 1, not 2."""
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2027, 1, 26)))
        scanner = DynamicScanner(
            {"1": instrument("1", "A-EQ")},
            daily_candles=lambda t: candles("A-EQ", "1", date(2027, 1, 25)),
            as_of=date(2027, 1, 27),
            now=datetime(2027, 1, 27, 10, 0, tzinfo=timezone.utc))
        payload = scanner.scan("10000").to_dict()
        self.assertEqual(payload["selected"][0]["data_freshness"]["daily_session_age"], 1)

    def test_future_candle_excluded(self):
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", date(2027, 1, 8))}, "10000")
        self.assertTrue(any("Future candle excluded" in (i["rejection_reason"] or "")
                            for i in payload["rejected"]))
        self.assertEqual(payload["coverage_report"]["instruments_excluded_future_evidence"], 1)

    def test_historical_mode_reports_age_but_does_not_reject(self):
        old = NSE_CALENDAR.previous_trading_day(
            NSE_CALENDAR.previous_trading_day(AS_OF - timedelta(days=1)) - timedelta(days=10))
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", old)}, "10000",
                          historical_research_mode=True)
        self.assertFalse(payload["no_suitable_stocks"])
        self.assertGreater(payload["selected"][0]["data_freshness"]["daily_session_age"], 3)

    def test_missing_evidence_returns_no_suitable(self):
        payload = scan_of({"1": instrument("1", "A-EQ")}, {}, "10000")
        self.assertTrue(payload["no_suitable_stocks"])
        self.assertEqual(payload["coverage_report"]["instruments_with_historical_evidence"], 0)


class CoverageMetricTests(unittest.TestCase):
    """D2/D3/D4: every coverage metric must be measured, not aliased."""

    def test_metrics_are_zero_when_nothing_is_cached(self):
        payload = scan_of({"1": instrument("1", "A-EQ"), "2": instrument("2", "B-EQ")}, {}, "10000")
        cov = payload["coverage_report"]
        self.assertEqual(cov["instruments_with_historical_evidence"], 0)
        self.assertEqual(cov["instruments_with_fresh_historical_evidence"], 0)
        self.assertEqual(cov["instruments_actually_scored"], 0)
        self.assertEqual(cov["coverage_percentage"], 0.0)

    def test_metrics_reflect_the_real_population(self):
        stale = NSE_CALENDAR.previous_trading_day(
            NSE_CALENDAR.previous_trading_day(AS_OF - timedelta(days=1)) - timedelta(days=10))
        instruments = {str(i): instrument(str(i), s) for i, s in
                       enumerate(["A-EQ", "B-EQ", "C-EQ"], start=1)}
        candle_map = {"1": candles("A-EQ", "1", AS_OF),
                      "2": candles("B-EQ", "2", AS_OF),
                      "3": candles("C-EQ", "3", stale)}
        cov = scan_of(instruments, candle_map, "100000")["coverage_report"]
        self.assertEqual(cov["instruments_with_historical_evidence"], 3)
        self.assertEqual(cov["instruments_with_fresh_historical_evidence"], 2)
        self.assertEqual(cov["instruments_excluded_stale_evidence"], 1)
        self.assertEqual(cov["coverage_percentage"], 66.67)

    def test_selected_plus_rejected_equals_eligible(self):
        instruments = {str(i): instrument(str(i), f"S{i}-EQ") for i in range(1, 6)}
        candle_map = {str(i): candles(f"S{i}-EQ", str(i), AS_OF) for i in range(1, 6)}
        cov = scan_of(instruments, candle_map, "100000")["coverage_report"]
        self.assertEqual(cov["selected_instruments"] + cov["rejected_instruments"],
                         cov["eligible_instruments"])

    def test_budget_state_distinguishes_unconfigured_from_exhausted(self):
        instruments = {"1": instrument("1", "A-EQ")}
        candle_map = {"1": candles("A-EQ", "1", AS_OF)}
        base = scan_of(instruments, candle_map, "10000")["coverage_report"]
        self.assertEqual(base["quote_budget_state"], "not_configured")
        self.assertFalse(base["quote_budget_exhausted"])

        def quote(token):
            return {"symbol": token, "timestamp": NOW.isoformat(), "bid": "10.00",
                    "ask": "10.05", "bid_size": 5000, "ask_size": 5000}

        scanner = DynamicScanner(instruments, daily_candles=lambda t: candle_map.get(t, []),
                                 as_of=AS_OF, now=NOW, quotes=quote,
                                 config={"quote_call_budget": 1})
        spent = scanner.scan("10000").to_dict()["coverage_report"]
        self.assertEqual(spent["quote_budget_state"], "exhausted")
        self.assertTrue(spent["quote_budget_exhausted"])

    def test_all_coverage_keys_present(self):
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", AS_OF)}, "10000")
        for key in ("total_master_instruments", "eligible_instruments",
                    "instruments_with_historical_evidence",
                    "instruments_with_fresh_historical_evidence",
                    "instruments_actually_scored", "instruments_missing_data",
                    "instruments_excluded_stale_evidence",
                    "instruments_excluded_future_evidence",
                    "quote_budget_state", "quote_budget_exhausted",
                    "intraday_budget_state", "intraday_budget_exhausted",
                    "selected_instruments", "rejected_instruments",
                    "coverage_percentage", "historical_coverage_percentage",
                    "scored_coverage_percentage", "missing_data_breakdown"):
            with self.subTest(key=key):
                self.assertIn(key, payload["coverage_report"])


class CostScoringTests(unittest.TestCase):
    def test_costs_counted_once_and_shared_across_factors(self):
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", AS_OF)}, "10000")
        item = payload["selected"][0]
        risk = item["factors"]["risk_adjusted"]
        cost = item["factors"]["cost_efficiency"]
        self.assertTrue(risk["available"] and cost["available"])
        # cost_efficiency is a bps figure; risk_adjusted is a ratio. Different
        # units, one shared cost basis -- not the same number counted twice.
        self.assertGreater(cost["value"], 0)
        self.assertNotEqual(risk["value"], cost["value"])

    def test_cost_bps_independent_of_weights(self):
        """Re-weighting changes ranking influence, never the measured cost."""
        candles_map = {"1": candles("A-EQ", "1", AS_OF)}
        instruments = {"1": instrument("1", "A-EQ")}
        # Both sets sum to 1.0: base 0.15+0.05, shifted 0.20+0.00.
        base = {"weight_risk_adjusted": 0.15, "weight_cost_efficiency": 0.05}
        shifted = {"weight_risk_adjusted": 0.20, "weight_cost_efficiency": 0.00}
        a = scan_of(instruments, candles_map, "10000", **base)
        b = scan_of(instruments, candles_map, "10000", **shifted)
        va = a["selected"][0]["factors"]["cost_efficiency"]["value"]
        vb = b["selected"][0]["factors"]["cost_efficiency"]["value"]
        self.assertEqual(va, vb, "Re-weighting must not change the cost measurement")
        self.assertEqual(a["selected"][0]["factors"]["risk_adjusted"]["value"],
                         b["selected"][0]["factors"]["risk_adjusted"]["value"])

    def test_base_weights_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            scan_of({"1": instrument("1", "A-EQ")}, {"1": candles("A-EQ", "1", AS_OF)},
                    "10000", weight_risk_adjusted=0.25)


# ---------------------------------------------------------------------------
# Phase 2 -- ranked admission
# ---------------------------------------------------------------------------
class RankedAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.shadow = RankedAdmissionShadow(output_root=Path(self.tmp.name))

    def cycle(self):
        return [
            CycleCandidate("LOW-EQ", 10.0, 1000, 5, NOW, "m"),
            CycleCandidate("HIGH-EQ", 95.0, 1000, 5, NOW, "m"),
            CycleCandidate("MID-EQ", 55.0, 1000, 5, NOW, "m"),
        ]

    def test_first_eligible_takes_arrival_ranked_takes_score(self):
        rep = self.shadow.replay([self.cycle()], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW)
        admitted = {p: [d["symbol"] for d in rec["decisions"] if d["admitted"]]
                    for p, recs in rep["policies"].items() for rec in recs}
        self.assertEqual(admitted["first_eligible"], ["LOW-EQ"])
        self.assertEqual(admitted["ranked"], ["HIGH-EQ"])

    def test_displacement_and_promotion_recorded(self):
        rep = self.shadow.replay([self.cycle()], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW)
        cmp_ = rep["comparison"]
        self.assertEqual([d["symbol"] for d in cmp_["would_have_displaced"]], ["LOW-EQ"])
        self.assertEqual([d["symbol"] for d in cmp_["would_have_promoted"]], ["HIGH-EQ"])
        self.assertEqual(cmp_["cycles_with_divergence"], 1)

    def test_promotions_and_displacements_retain_cycle_timing(self):
        later = NOW + timedelta(minutes=1)
        cycles = [
            [CycleCandidate("LOW-EQ", 10, 1000, 1, NOW, "m", exit_at=later),
             CycleCandidate("HIGH-EQ", 95, 1000, 1, NOW, "m", exit_at=later)],
            [CycleCandidate("HIGH-EQ", 10, 1000, 1, later, "m"),
             CycleCandidate("LOW-EQ", 95, 1000, 1, later, "m")],
        ]
        comparison = self.shadow.replay(cycles, max_concurrent_positions=1,
                                        max_daily_entries=2, now=later)["comparison"]
        self.assertEqual(comparison["cycles_with_divergence"], 2)
        self.assertEqual(comparison["would_have_displaced"], [
            {"symbol": "LOW-EQ", "strategy": "m", "cycle_at": NOW.isoformat()},
            {"symbol": "HIGH-EQ", "strategy": "m", "cycle_at": later.isoformat()},
        ])
        self.assertEqual(comparison["would_have_promoted"], [
            {"symbol": "HIGH-EQ", "strategy": "m", "cycle_at": NOW.isoformat()},
            {"symbol": "LOW-EQ", "strategy": "m", "cycle_at": later.isoformat()},
        ])

    def test_no_profitability_claim(self):
        rep = self.shadow.replay([self.cycle()], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW)
        self.assertFalse(rep["profitability_claimed"])
        self.assertNotIn("hypothetical_pnl", str(rep))
        self.assertNotIn("net_pnl", str(rep))

    def test_stale_candidates_rejected_under_both_policies(self):
        cycle = self.cycle() + [CycleCandidate("STALE-EQ", 99.0, 1000, 5, NOW, "m",
                                               evidence_status="stale")]
        rep = self.shadow.replay([cycle], max_concurrent_positions=1, max_daily_entries=5,
                                 now=NOW)
        for policy in ("first_eligible", "ranked"):
            decisions = rep["policies"][policy][0]["decisions"]
            stale = next(d for d in decisions if d["symbol"] == "STALE-EQ")
            self.assertFalse(stale["admitted"])
            self.assertIn("stale", stale["reason"].lower())

    def test_identical_limits_for_both_policies(self):
        cycle = [CycleCandidate(f"S{i}-EQ", 90.0 + i, 1000, 5, NOW, "m") for i in range(10)]
        rep = self.shadow.replay([cycle], max_concurrent_positions=10,
                                 max_daily_entries=3, now=NOW)
        self.assertEqual(rep["policies"]["first_eligible"][0]["admitted_count"], 3)
        self.assertEqual(rep["policies"]["ranked"][0]["admitted_count"], 3)

    def test_deterministic_tie_breaking(self):
        cycle = [CycleCandidate(s, 50.0, 1000, 5, NOW, "m") for s in ("Z-EQ", "A-EQ", "M-EQ")]
        first = self.shadow.replay([cycle], max_concurrent_positions=1, max_daily_entries=5,
                                   now=NOW)
        second = self.shadow.replay([cycle], max_concurrent_positions=1, max_daily_entries=5,
                                    now=NOW)
        self.assertEqual(
            [d["symbol"] for d in first["policies"]["ranked"][0]["decisions"]],
            [d["symbol"] for d in second["policies"]["ranked"][0]["decisions"]])
        self.assertEqual(first["policies"]["ranked"][0]["decisions"][0]["symbol"], "A-EQ")

    def test_unscored_never_beats_scored(self):
        cycle = [CycleCandidate("NONE-EQ", None, 1000, 5, NOW, "m"),
                 CycleCandidate("SCORED-EQ", 1.0, 1000, 5, NOW, "m")]
        rep = self.shadow.replay([cycle], max_concurrent_positions=1, max_daily_entries=5,
                                 now=NOW)
        admitted = [d["symbol"] for d in rep["policies"]["ranked"][0]["decisions"] if d["admitted"]]
        self.assertEqual(admitted, ["SCORED-EQ"])

    def test_no_look_ahead_across_cycles(self):
        early = [CycleCandidate("EARLY-EQ", 50.0, 1000, 5, NOW, "m")]
        late = [CycleCandidate("LATE-EQ", 99.0, 1000, 5, NOW + timedelta(minutes=5), "m")]
        rep = self.shadow.replay([early, late], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW)
        rec = rep["policies"]["ranked"][0]
        self.assertEqual(rec["candidate_count"], 1)
        self.assertEqual([d["symbol"] for d in rec["decisions"]], ["EARLY-EQ"])

    def test_future_observation_cannot_win_earlier_cycle(self):
        later = NOW + timedelta(minutes=1)
        future = CycleCandidate("FUTURE-EQ", 100, 1000, 1, later, "m")
        result = self.shadow.replay([[self.cycle()[0], future]], max_concurrent_positions=1,
                                    max_daily_entries=5, now=later)
        for records in result["policies"].values():
            decisions = records[0]["decisions"]
            rejected = next(decision for decision in decisions if decision["symbol"] == "FUTURE-EQ")
            self.assertFalse(rejected["admitted"])
            self.assertIn("future", rejected["reason"])

    def test_position_exit_frees_slot_without_resetting_daily_limit(self):
        exit_at = NOW + timedelta(minutes=2)
        tomorrow = NOW + timedelta(days=1)
        cycles = [
            [CycleCandidate("FIRST-EQ", 10, 1000, 1, NOW, "m", exit_at=exit_at)],
            [CycleCandidate("BLOCKED-EQ", 20, 1000, 1, NOW + timedelta(minutes=1), "m")],
            [CycleCandidate("AFTER-EQ", 20, 1000, 1, exit_at, "m")],
            [CycleCandidate("TOMORROW-EQ", 20, 1000, 1, tomorrow, "m")],
        ]
        result = self.shadow.replay(cycles, max_concurrent_positions=1,
                                    max_daily_entries=1, now=tomorrow)
        for records in result["policies"].values():
            self.assertEqual([row["admitted_count"] for row in records], [1, 0, 0, 1])
            self.assertIn("concurrent slot", records[1]["decisions"][0]["reason"])
            self.assertIn("daily entries", records[2]["decisions"][0]["reason"].lower())

    def test_policies_release_only_their_own_positions(self):
        later = NOW + timedelta(minutes=1)
        cycles = [[CycleCandidate("EARLY-EQ", 10, 1000, 1, NOW, "m", exit_at=later),
                   CycleCandidate("HIGH-EQ", 100, 1000, 1, NOW, "m")],
                  [CycleCandidate("NEXT-EQ", 20, 1000, 1, later, "m")]]
        result = self.shadow.replay(cycles, max_concurrent_positions=1,
                                    max_daily_entries=2, now=later)
        self.assertEqual(result["policies"]["first_eligible"][1]["admitted_count"], 1)
        self.assertEqual(result["policies"]["ranked"][1]["admitted_count"], 0)

    def test_replay_horizons_and_cycle_order(self):
        later = NOW + timedelta(days=1)
        future_cycle = [CycleCandidate("FUTURE-EQ", 100, 1000, 1, later, "m")]
        for horizon in ({"now": NOW}, {"now": later, "as_of": AS_OF}):
            result = self.shadow.replay([future_cycle], max_concurrent_positions=1,
                                        max_daily_entries=1, **horizon)
            for records in result["policies"].values():
                self.assertEqual(records[0]["admitted_count"], 0)
        with self.assertRaisesRegex(ValueError, "strictly increase"):
            self.shadow.replay([future_cycle, self.cycle()], max_concurrent_positions=1,
                               max_daily_entries=1, now=later)

    def test_budget_infeasible_candidate_not_admitted(self):
        cycle = [CycleCandidate("POOR-EQ", 99.0, 1000, 0, NOW, "m")]
        rep = self.shadow.replay([cycle], max_concurrent_positions=1, max_daily_entries=5,
                                 now=NOW)
        decision = rep["policies"]["ranked"][0]["decisions"][0]
        self.assertFalse(decision["admitted"])
        self.assertIn("Budget", decision["reason"])

    def test_snapshot_persisted_and_readable(self):
        rep = self.shadow.replay([self.cycle()], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW, persist=True)
        latest = self.shadow.latest()
        self.assertIsNotNone(latest)
        self.assertEqual(latest["as_of"], rep["as_of"])
        self.assertFalse(latest["profitability_claimed"])

    def test_invalid_limits_rejected(self):
        with self.assertRaises(ValueError):
            self.shadow.replay([self.cycle()], max_concurrent_positions=0, max_daily_entries=5)

    def test_build_cycle_from_scan_marks_evidence_status(self):
        payload = scan_of({"1": instrument("1", "A-EQ")},
                          {"1": candles("A-EQ", "1", AS_OF)}, "10000")
        cycle = build_cycle_from_scan(payload, observed_at=NOW)
        self.assertTrue(cycle)
        self.assertEqual(cycle[0].symbol, "A-EQ")
        self.assertEqual(cycle[0].evidence_status, "fresh")

    def test_baseline_untouched_flags(self):
        rep = self.shadow.replay([self.cycle()], max_concurrent_positions=1,
                                 max_daily_entries=5, now=NOW)
        self.assertTrue(rep["is_shadow"] and rep["paper_only"] and rep["baseline_untouched"])


# ---------------------------------------------------------------------------
# Phase 3 -- daily pipeline
# ---------------------------------------------------------------------------
class DailyPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pipe = DailyPipeline(Path(self.tmp.name) / "dh.sqlite3")
        self.rows = []
        day = date(2026, 11, 2)
        price = 100.0
        while len(self.rows) < 30:
            if NSE_CALENDAR.is_historical_trading_day(day):
                self.rows.append({"token": "T1", "symbol": "AAA-EQ",
                                  "isin": "INE001A0101", "trade_date": day,
                                  "open": price, "high": price + 1, "low": price - 1,
                                  "close": price + .5, "volume": 500_000})
                price += 0.4
            day += timedelta(days=1)

    def test_ingest_and_duplicate_prevention(self):
        fixed_time = datetime(2026, 12, 19, tzinfo=timezone.utc)

        class FixedClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_time

        with patch("backend.market_data.daily_pipeline.datetime", FixedClock):
            first = self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
            second = self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(first.rows_accepted, 30)
        self.assertEqual(second.rows_accepted, 0)
        self.assertEqual(second.rows_skipped_duplicate, 30)

    def test_incremental_resume(self):
        self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
        new_day = NSE_CALENDAR.next_trading_day(AS_OF)
        extra = [{"token": "T1", "symbol": "AAA-EQ", "trade_date": new_day,
                  "open": 150, "high": 151, "low": 149, "close": 150.5, "volume": 600_000}]
        result = self.pipe.ingest(self.rows + extra, source="fixture",
                                  as_of=new_day, resume=True)
        self.assertEqual(result.rows_accepted, 1)
        self.assertGreaterEqual(result.rows_skipped_duplicate, 30)

    def test_rejects_weekend_holiday_future_and_bad_ohlc(self):
        bad = [
            {"token": "T1", "trade_date": date(2026, 12, 19), "open": 1, "high": 2,
             "low": .5, "close": 1.5, "volume": 1},                       # Saturday
            {"token": "T1", "trade_date": date(2027, 1, 26), "open": 1, "high": 2,
             "low": .5, "close": 1.5, "volume": 1},                       # Republic Day
            {"token": "T1", "trade_date": date(2027, 6, 1), "open": 1, "high": 2,
             "low": .5, "close": 1.5, "volume": 1},                       # future
            {"token": "T1", "trade_date": date(2026, 12, 17), "open": 10,
             "high": 5, "low": 20, "close": 15, "volume": 1},             # bad OHLC
        ]
        result = self.pipe.ingest(bad, source="fixture", as_of=AS_OF)
        self.assertEqual(result.rows_rejected, 4)
        self.assertEqual(result.rows_accepted, 0)
        joined = " ".join(result.rejections)
        self.assertIn("weekend", joined.lower())
        self.assertIn("holiday", joined.lower())
        self.assertIn("future", joined.lower())

    def test_corporate_action_and_identity(self):
        self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
        action_id = self.pipe.record_corporate_action(
            token="T1", kind="split", numerator=1, denominator=2,
            effective_date=AS_OF, source="operator", available_on=AS_OF)
        self.assertEqual(self.pipe.adjustment_factor("T1", date(2026, 11, 2), as_of=AS_OF), 2)
        self.assertEqual(self.pipe.adjustment_factor("T1", AS_OF + timedelta(days=1)), 1)
        self.assertTrue(action_id)
        ident = self.pipe.identity_as_of("T1", AS_OF)
        self.assertEqual(ident["symbol"], "AAA-EQ")

    def test_adjustments_respect_effective_and_availability_dates_per_row(self):
        before = date(2026, 12, 16)
        split = date(2026, 12, 17)
        later_split = date(2026, 12, 21)
        self.pipe.ingest([dict(self.rows[0], trade_date=day) for day in
                          (before, split, AS_OF, later_split)], source="fixture", as_of=later_split)
        self.pipe.record_corporate_action(token="T1", kind="split", numerator=1, denominator=2,
                                          effective_date=split, available_on=AS_OF, source="fixture")
        self.pipe.record_corporate_action(token="T1", kind="bonus", numerator=1, denominator=3,
                                          effective_date=later_split, available_on=before, source="fixture")
        self.assertEqual([r[1] for r in self.pipe.load_daily("T1", before, split)], [10000, 10000])
        self.assertEqual([r[1] for r in self.pipe.load_daily("T1", before, AS_OF)], [20000, 10000, 10000])
        self.assertEqual([r[1] for r in self.pipe.load_daily("T1", before, later_split)],
                         [60000, 30000, 30000, 10000])
        self.assertEqual([r[1] for r in self.pipe.load_daily("T1", before, AS_OF, apply_actions=False)],
                         [10000, 10000, 10000])

    def test_older_identity_backfill_preserves_newer_identity(self):
        earlier = date(2026, 12, 16)
        self.pipe.ingest([dict(self.rows[0], trade_date=AS_OF, symbol="NEW-EQ")], source="fixture")
        self.pipe.ingest([dict(self.rows[0], trade_date=earlier, symbol="OLD-EQ")], source="fixture")
        self.assertEqual(self.pipe.identity_as_of("T1", earlier)["valid_to"], AS_OF.isoformat())
        self.assertEqual(self.pipe.identity_as_of("T1", AS_OF)["symbol"], "NEW-EQ")

    def test_migrate_legacy_actions_and_identity_windows(self):
        path = Path(self.tmp.name) / "legacy.sqlite3"
        from backend.market_data.daily_pipeline import SCHEMA
        conn = sqlite3.connect(path)
        try:
            conn.executescript(SCHEMA)
            conn.execute("INSERT INTO pipeline_meta VALUES ('schema_version', '1')")
            conn.execute("INSERT INTO corporate_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         ("legacy", "T1", "split", 1, 2, "2026-12-17", "fixture",
                          "2026-12-17T20:00:00+00:00"))
            conn.executemany("INSERT INTO instrument_identity VALUES (?, ?, ?, ?, ?, ?)", [
                ("T1", "NEW-EQ", None, "EQ", "2026-12-18", "2026-12-16"),
                ("T1", "OLD-EQ", None, "EQ", "2026-12-16", None),
            ])
            conn.commit()
        finally:
            conn.close()
        pipe = DailyPipeline(path)
        self.assertEqual(pipe.identity_as_of("T1", AS_OF)["symbol"], "NEW-EQ")
        before = date(2026, 12, 16)
        self.assertEqual(pipe.adjustment_factor("T1", before, as_of=date(2026, 12, 17)), 1)
        self.assertEqual(DailyPipeline(path).adjustment_factor("T1", before, as_of=AS_OF), 2)

    def test_invalid_corporate_action_rejected(self):
        with self.assertRaises(PipelineError):
            self.pipe.record_corporate_action(token="T1", kind="split", numerator=0,
                                              denominator=1, effective_date=AS_OF,
                                              source="operator")

    def test_coverage_and_gap_detection(self):
        self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
        cov = self.pipe.coverage(["T1", "T2"], date(2026, 12, 1), AS_OF)
        self.assertEqual(cov["per_token"]["T2"]["sessions_present"], 0)
        self.assertFalse(cov["per_token"]["T2"]["fresh"])
        self.assertGreater(cov["cells_missing"], 0)
        self.assertGreater(self.pipe.record_gaps(["T1", "T2"], date(2026, 12, 1), AS_OF), 0)

    def test_run_audit_and_stats(self):
        self.pipe.ingest(self.rows, source="fixture", as_of=AS_OF)
        runs = self.pipe.runs()
        self.assertEqual(runs[0]["status"], "complete")
        stats = self.pipe.stats()
        self.assertEqual(stats["distinct_tokens"], 1)
        self.assertEqual(stats["rows"], 30)


# ---------------------------------------------------------------------------
# Phase 4 -- staged scanning
# ---------------------------------------------------------------------------
class StagedScannerTests(unittest.TestCase):
    def setUp(self):
        self.instruments = universe(60)
        self.candle_map = {str(i + 1): candles(f"SYN{i:04d}-EQ", str(i + 1), AS_OF,
                                              price0=10 + i * .3, volume=50_000 + i * 900)
                           for i in range(60)}

    def run_scanner(self, **cfg):
        return StagedScanner(cfg or None).run(
            self.instruments, budget_inr=10000, as_of=AS_OF,
            daily_provider=lambda t: self.candle_map.get(t, []), now=NOW)

    def test_seven_stages_in_order(self):
        out = self.run_scanner()
        self.assertEqual([s["stage"] for s in out["stages"]],
                         ["universe", "fresh_history", "budget_liquidity",
                          "technical_rank", "intraday_shortlist",
                          "final_ranking", "strategy_fit"])

    def test_no_suitable_is_valid(self):
        out = StagedScanner().run(self.instruments, budget_inr=10000, as_of=AS_OF,
                                  daily_provider=lambda t: [], now=NOW)
        self.assertTrue(out["no_suitable_stocks"])
        self.assertEqual(out["outcome"], "NO SUITABLE STOCKS")
        self.assertEqual(out["candidate_count"], 0)

    def test_shortlist_size_is_advisory_only(self):
        out = self.run_scanner(shortlist_size=5)
        self.assertGreater(out["candidate_count"], 5)
        self.assertEqual(out["advisory_shortlist_size"], 5)

    def test_drop_off_is_attributed(self):
        instruments = dict(self.instruments)
        instruments["BAD"] = {"symbol": "NOTANEQ", "token": "900", "tick": 1}
        out = StagedScanner().run(instruments, budget_inr=10000, as_of=AS_OF,
                                  daily_provider=lambda t: self.candle_map.get(t, []),
                                  now=NOW)
        self.assertEqual(out["stages"][0]["drop_reasons"].get("not_an_eq_symbol"), 1)

    def test_missing_history_attributed(self):
        candle_map = dict(self.candle_map)
        candle_map["7"] = []
        out = StagedScanner().run(self.instruments, budget_inr=10000, as_of=AS_OF,
                                  daily_provider=lambda t: candle_map.get(t, []), now=NOW)
        self.assertEqual(out["stages"][1]["drop_reasons"].get("no_daily_history"), 1)

    def test_staged_and_scan_agree_on_coverage_direction(self):
        out = self.run_scanner()
        self.assertGreater(out["candidate_count"], 0)
        self.assertLessEqual(out["candidate_count"], out["stages"][0]["passed"])


# ---------------------------------------------------------------------------
# Phase 6 -- benchmarking
# ---------------------------------------------------------------------------
def peak_working_set_mb() -> Optional[float]:
    """Portable peak working-set sample; None where the OS provides no facility."""
    try:
        import ctypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)  # noqa: C406 - Windows path
        if psapi.GetProcessMemoryInfo(ctypes.c_void_p(-2).__class__(-1),
                                      ctypes.byref(counters), counters.cb):
            return round(counters.PeakWorkingSetSize / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001 - measurement is best-effort and never fatal
        pass
    try:
        import resource  # POSIX only

        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:  # noqa: BLE001
        return None


class BenchmarkTests(unittest.TestCase):
    SIZES = (100, 500, 1000)

    def test_universe_benchmarks(self):
        results = []
        for size in self.SIZES:
            instruments = universe(size)
            candle_map = {str(i + 1): candles(f"SYN{i:04d}-EQ", str(i + 1), AS_OF,
                                              price0=10 + (i % 50) * .3,
                                              volume=50_000 + (i % 30) * 900)
                          for i in range(size)}
            started = time.perf_counter()
            payload = scan_of(instruments, candle_map, "100000")
            elapsed = time.perf_counter() - started
            results.append({
                "size": size,
                "seconds": round(elapsed, 3),
                "scored": payload["coverage_report"]["instruments_actually_scored"],
                "peak_rss_mb": peak_working_set_mb(),
            })
            self.assertEqual(payload["master_total"], size)
            self.assertGreater(payload["coverage_report"]
                               ["instruments_with_historical_evidence"], 0)
        self.assertLessEqual(results[0]["scored"], results[-1]["scored"])
        print("\n  BENCHMARKS (this machine, ACTUAL):", results)

    def test_2500_instrument_universe_is_reachable(self):
        size = 2500
        instruments = universe(size)
        candle_map = {str(i + 1): candles(f"SYN{i:04d}-EQ", str(i + 1), AS_OF,
                                          price0=10 + (i % 50) * .3,
                                          volume=50_000 + (i % 30) * 900)
                      for i in range(size)}
        started = time.perf_counter()
        payload = scan_of(instruments, candle_map, "100000")
        elapsed = time.perf_counter() - started
        self.assertEqual(payload["master_total"], 2500)
        self.assertEqual(payload["coverage_report"]["total_master_instruments"], 2500)
        print(f"\n  2,500-instrument scan (ACTUAL): {elapsed:.1f}s, "
              f"peak RSS {peak_working_set_mb()} MB")


class BudgetScenarioTests(unittest.TestCase):
    def test_budgets_from_100_to_100000(self):
        instruments = {str(i): instrument(str(i), s) for i, s in
                       enumerate(["CHEAP-EQ", "MID-EQ", "RICH-EQ"], start=1)}
        candle_map = {"1": candles("CHEAP-EQ", "1", AS_OF, price0=8.0),
                      "2": candles("MID-EQ", "2", AS_OF, price0=45.0),
                      "3": candles("RICH-EQ", "3", AS_OF, price0=2500.0)}
        for budget in ("100", "200", "1000", "10000", "100000"):
            with self.subTest(budget=budget):
                payload = scan_of(instruments, candle_map, budget)
                for item in payload["selected"]:
                    self.assertGreaterEqual(item["quantity_available"], 1)
        small = scan_of(instruments, candle_map, "100")
        self.assertNotIn("RICH-EQ", {i["symbol"] for i in small["selected"]})
        large = scan_of(instruments, candle_map, "100000")
        self.assertIn("RICH-EQ", {i["symbol"] for i in large["selected"]})


if __name__ == "__main__":
    unittest.main()
