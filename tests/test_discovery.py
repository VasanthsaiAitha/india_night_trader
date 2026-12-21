import unittest
from unittest.mock import Mock
from datetime import date, datetime, timedelta, timezone
from discovery import Discovery, IST, master, evaluate, build_ranked_discovery
from market_data_cache import Candle
from night_trader import paise


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.stock = dict(symbol="ABC-EQ", tick=1)
        self.q = dict(display_symbol="ABC-EQ", exchange="nse_cm", lstup_time=int(self.now.timestamp()),
                      last_volume=50000, ltp=150, ohlc=dict(low=149, high=151),
                      depth=dict(buy=[dict(price="149.99", quantity=100)], sell=[dict(price="150", quantity=100)]))

    def test_budgets(self):
        for budget in [100,200,1000,10000]:
            result = evaluate(self.stock,self.q,self.now,budget,500)
            self.assertEqual(isinstance(result,dict),budget>150)
        self.assertIsInstance(evaluate(self.stock,self.q,self.now,1000,150),str)

    def test_bad_data(self):
        for q in [None, {}, dict(self.q,last_volume=0),dict(self.q,depth={}),
                  dict(self.q,lstup_time=0),dict(self.q,lstup_time=self.now.timestamp()+60)]:
            self.assertIsInstance(evaluate(self.stock,q,self.now,200,500),str)

    def test_incomplete_master(self):
        for text in ["", "pSymbol,pGroup", "pSymbol,pGroup,pExchSeg,pTrdSymbol,pISIN,dTickSize,lLotSize,pDesc\n1,EQ"]:
            with self.assertRaises(ValueError):
                master(text)

    def test_outage(self):
        d = Discovery()
        d.day = datetime.now(IST).date().isoformat()
        d.data = dict(rows=1,instruments={"1":self.stock})
        d._request = Mock(return_value=[dict(self.q,exchange_token="1")])
        self.assertEqual(len(d.scan(200,500)["candidates"]),1)
        d.next_batch = 0
        d._request.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            d.scan(200,500)
        self.assertFalse(d.samples)


class DiscoveryRankingTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.stock = dict(symbol="ABC-EQ", tick=1)
        self.q = dict(display_symbol="ABC-EQ", exchange="nse_cm", lstup_time=int(self.now.timestamp()),
                      last_volume=50000, ltp=150, ohlc=dict(low=149, high=151),
                      depth=dict(buy=[dict(price="149.99", quantity=100)], sell=[dict(price="150", quantity=100)]))
        self.instruments = {
            "1": {"symbol": "ABC-EQ", "token": "1", "tick": 1, "isin": "INE000A01010", "name": "ABC"},
            "2": {"symbol": "XYZ-EQ", "token": "2", "tick": 1, "isin": "INE000B01010", "name": "XYZ"},
            "3": {"symbol": "PQR-EQ", "token": "3", "tick": 1, "isin": "INE000C01010", "name": "PQR"},
        }

    def test_scan_reports_sampled_and_master(self):
        d = Discovery()
        d.day = datetime.now(IST).date().isoformat()
        d.data = dict(rows=3, instruments=self.instruments)
        d._request = Mock(return_value=[dict(self.q, exchange_token="1")])
        res = d.scan(200, 500)
        self.assertEqual(res["master"], 3)
        self.assertEqual(res["sampled"], 3)

    def test_ranking_order_changes_batch(self):
        d = Discovery()
        d.day = datetime.now(IST).date().isoformat()
        d.data = dict(rows=3, instruments=self.instruments)
        # Reverse priority by token: token "3" (PQR) first, then "1" (ABC), then "2" (XYZ).
        d.set_ranking_order(["3", "1", "2"])
        d._request = Mock(return_value=[dict(self.q, exchange_token="3")])
        d.next_batch = 0
        d.scan(200, 500)
        # First batch should be the top-ranked token ("3") first.
        called = d._request.call_args
        tokens = called.kwargs["instrument_tokens"]
        self.assertEqual(tokens[0]["instrument_token"], "3")
        self.assertEqual([t["instrument_token"] for t in tokens], ["3", "1", "2"])

    def test_ranking_skips_unknown_tokens(self):
        d = Discovery()
        d.day = datetime.now(IST).date().isoformat()
        d.data = dict(rows=3, instruments=self.instruments)
        d.set_ranking_order(["99", "1", "2"])
        d._request = Mock(return_value=[dict(self.q, exchange_token="1")])
        d.next_batch = 0
        d.scan(200, 500)
        called = d._request.call_args
        tokens = called.kwargs["instrument_tokens"]
        self.assertEqual(tokens[0]["instrument_token"], "1")
        self.assertNotIn("99", [t["instrument_token"] for t in tokens])


class FakeCacheForRanking:
    """Minimal cache for build_ranked_discovery testing."""

    def __init__(self, candles_by_symbol, completeness=1.0):
        self._candles = candles_by_symbol
        self.completeness = completeness

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]

    def coverage_in_window(self, symbol, token, from_date, to_date):
        fetched = len(self.load_candles_daily(symbol, token, from_date, to_date))
        expected = 0
        d = from_date
        while d <= to_date:
            if d.weekday() < 5:
                expected += 1
            d += timedelta(days=1)
        comp = (fetched / expected) if expected else 0.0
        return {"from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
                "fetched_window": fetched, "expected_window": expected,
                "completeness_window": round(comp, 4)}

    def opening_range(self, candles, opening_minutes=15):
        from market_data_cache import HistoricalCache
        return HistoricalCache.opening_range(candles, opening_minutes=opening_minutes)


class DiscoveryRankingIntegrationTests(unittest.TestCase):
    def test_build_ranked_discovery_wires_order(self):
        from market_data_cache import Candle
        from night_trader import paise
        from datetime import timedelta
        from market_ranking import DEFAULT_CONFIG

        base = date(2026, 12, 18)
        days = []
        day = base
        while len(days) < 25:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        candles = []
        for idx, d in enumerate(days):
            # Use prices that stay within the default max_price_inr of 25.0
            price = 20.0 + idx * 0.05  # Starts at 20.0, ends at 21.20
            candles.append(Candle("REL-EQ", "1", datetime(d.year, d.month, d.day, tzinfo=timezone.utc), d,
                                  paise(price), paise(price + 0.10), paise(price - 0.10),
                                  paise(price + 0.05), 100000 + idx * 1000))
        cache = FakeCacheForRanking({"REL-EQ": candles}, completeness=1.0)
        instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
            "2": {"symbol": "XYZ-EQ", "token": "2", "name": "XYZ"},
        }
        # Use a config with smaller shortlist bounds and lower completeness requirement for testing
        # (default requires 50+ stocks and 80% completeness over 90-day lookback)
        test_config = dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=2, min_completeness=0.30)

        # Test with include_rejected=True to verify both symbols are in the order
        disc, result = build_ranked_discovery(cache, instruments, config=test_config, as_of=base, include_rejected=True)
        # Ranking order should contain both tokens (shortlist + rejected).
        self.assertEqual(set(disc.ranking_order), {"1", "2"})
        self.assertEqual(result.universe_size, 2)
        self.assertEqual(len(result.shortlist) + len(result.rejected), 2)

        # Test default behavior (include_rejected=False) - only shortlisted symbols
        disc2, result2 = build_ranked_discovery(cache, instruments, config=test_config, as_of=base)
        # Only REL-EQ (token "1") has candles, so only it should be in the ranking order
        self.assertIn("1", disc2.ranking_order)
        # XYZ-EQ (token "2") has no candles, so it should be rejected and excluded
        self.assertNotIn("2", disc2.ranking_order)


if __name__ == "__main__":
    unittest.main()

