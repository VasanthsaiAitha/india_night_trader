"""Synthetic regressions for the Market-Sector Scanner (Phase 5).

Runs the dynamic scanner in four modes and compares them. All fixtures are
offline; no broker, network or order path is exercised.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from backend.analytics.market_sector_scanner import (
    MODE_BASELINE,
    MODE_COMBINED,
    MODE_MARKET,
    MODE_SECTOR,
    MarketSectorScanner,
)
from backend.market_data.cache import Candle

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def ts(day: date, hour=9, minute=15):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def _trading_days(end: date, count: int):
    days = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    return days


def candles(symbol, token, end, count=40, start=10.0, drift=0.001, volume=200_000):
    out = []
    for idx, day in enumerate(_trading_days(end, count)):
        close = start * (1 + drift) ** idx
        out.append(Candle(symbol, token, ts(day), day,
                          int(close * 99.9), int(close * 100.2),
                          int(close * 99.8), int(close * 100), volume))
    return out


def instrument(token, symbol, name=None):
    return {"symbol": symbol, "token": token, "tick": 1,
            "isin": f"INE{token}A0101", "name": name or f"{symbol} Ltd"}


class MarketSectorScannerTests(unittest.TestCase):
    def setUp(self):
        self.instruments = {
            "1": instrument("1", "CHEAP-EQ"),
            "2": instrument("2", "MID-EQ"),
            "3": instrument("3", "RICH-EQ"),
        }
        self.candles = {
            "1": candles("CHEAP-EQ", "1", AS_OF, start=8.0, drift=0.003),
            "2": candles("MID-EQ", "2", AS_OF, start=12.0, drift=0.001),
            "3": candles("RICH-EQ", "3", AS_OF, start=200.0, drift=0.001),
        }

    def daily_provider(self):
        def provider(token):
            symbol = None
            for t, inst in self.instruments.items():
                if t == token:
                    symbol = inst["symbol"]
            if symbol is None:
                return []
            return self.candles[token]
        return provider

    def _run(self, budget_inr=None, **kwargs):
        scanner = MarketSectorScanner(now=NOW)
        return scanner.compare(
            instruments=self.instruments,
            budget_inr=budget_inr if budget_inr is not None else Decimal("1000"),
            daily_provider=self.daily_provider(),
            as_of=AS_OF,
            **kwargs,
        )

    def test_all_modes_run(self):
        result = self._run()
        for mode in (MODE_BASELINE, MODE_MARKET, MODE_SECTOR, MODE_COMBINED):
            self.assertIn(mode, result.modes)
            self.assertTrue(result.modes[mode]["available"], result.modes[mode].get("error"))

    def test_baseline_no_market_sector(self):
        result = self._run()
        base = result.modes[MODE_BASELINE]
        # No evidence supplied â†’ market direction and sector strength absent.
        self.assertIsNone(base["market_direction"])
        self.assertIsNone(base["sector_strength"])

    def test_market_mode_supplied(self):
        market_evidence = {"direction": "up", "source": "test", "evidence": "nifty up"}
        result = self._run(market_evidence=market_evidence)
        self.assertIsNotNone(result.modes[MODE_MARKET]["market_direction"])

    def test_sector_mode_supplied(self):
        sector_map = {"CHEAP-EQ": "Energy", "MID-EQ": "Energy"}
        sector_performance = {"Energy": {"change_pct": 0.02}}
        result = self._run(sector_map=sector_map, sector_performance=sector_performance)
        self.assertIsNotNone(result.modes[MODE_SECTOR]["sector_strength"])

    def test_combined_mode(self):
        result = self._run(
            market_evidence={"direction": "up", "source": "test"},
            sector_map={"CHEAP-EQ": "Energy"},
            sector_performance={"Energy": {"change_pct": 0.02}},
        )
        self.assertIsNotNone(result.modes[MODE_COMBINED]["market_direction"])
        self.assertIsNotNone(result.modes[MODE_COMBINED]["sector_strength"])

    def test_promotions_displacements(self):
        result = self._run()
        # With only 3 cheap instruments and drift differences, modes may differ.
        # Just verify the comparison structures exist.
        self.assertIsInstance(result.promotions, list)
        self.assertIsInstance(result.displacements, list)
        self.assertIsInstance(result.ranking_changes, list)

    def test_no_suitable_stocks_valid(self):
        # Very high budget threshold so nothing is affordable â†’ valid NO SUITABLE outcome.
        result = self._run(budget_inr=Decimal("0.01"))
        # At least one mode may report no suitable stocks.
        self.assertIsInstance(result.missing_evidence_summary, dict)

    def test_disclosures_present(self):
        result = self._run()
        self.assertGreater(len(result.disclosures), 0)

    def test_determinism(self):
        r1 = self._run()
        from dataclasses import replace
        original = self.candles["1"][-1]
        future = original.trade_date + timedelta(days=1)
        self.candles["1"].append(replace(original, trade_date=future))
        r2 = self._run()
        self.assertEqual(r1.modes, r2.modes)


if __name__ == "__main__":
    unittest.main()
