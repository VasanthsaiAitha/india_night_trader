"""Offline integration of mounted market/sector routes with dated fixtures."""
from datetime import date, datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_market_intelligence import index_candles

PATH = "/api/dashboard/market-sector-intelligence"
HEADERS = {"X-Night-Trader-Dashboard": "1", "Origin": "http://127.0.0.1"}
DAY = date(2026, 12, 3)


class MarketSectorRouteTests(TestCase):
    def test_mounted_controls_and_four_mode_pipeline(self):
        symbols = {"1": "NIFTY 50", "2": "NIFTY BANK", "3": "INDIA VIX",
                   "4": "NIFTY IT", "5": "TEST-EQ"}
        instruments = {token: {"symbol": sym, "token": token, "tick": 1}
                       for token, sym in symbols.items()}
        history = {token: index_candles(sym, token, DAY, start=40 if token == "3" else 80,
                                       drift=0 if token == "3" else .004)
                   for token, sym in symbols.items()}
        cache = MagicMock()
        cache.__enter__.return_value = cache
        cache.load_candles_daily.side_effect = lambda sym, token, start, end: history[token]
        payload = {"research_only_confirmed": True, "as_of": str(DAY), "budget_inr": 10000,
                   "sector_membership": {"IT": [{"symbol": "TEST-EQ", "effective_from": "2026-01-01"}]}}
        client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50001))
        self.addCleanup(client.close)
        for path in (PATH, PATH + "/run", PATH + "/scan"):
            response = client.get(path) if path == PATH else client.post(path, json=payload)
            self.assertEqual(response.status_code, 403)
        self.assertTrue(client.get(PATH, headers=HEADERS).json()["disabled_by_default"])
        self.assertEqual(client.post(PATH + "/run", headers=HEADERS, json={}).status_code, 422)
        self.assertEqual(client.post(PATH + "/run", headers=HEADERS,
                         json={**payload, "as_of": "2026-12-04"}).status_code, 422)
        with patch("backend.api.routes.market_sector_intelligence._instruments", return_value=instruments), patch(
                "backend.api.routes.market_sector_intelligence._shadow_cache", return_value=cache):
            response = client.post(PATH + "/run", headers=HEADERS, json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["market"]["volatility_class"], "Extreme")
            self.assertTrue(result["market"]["banknifty"]["available"])
            self.assertIn("outcome", result["strategies"])
            response = client.post(PATH + "/scan", headers=HEADERS, json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            modes = response.json()["modes"]
            self.assertEqual(set(modes), {"baseline", "market_only", "sector_only", "combined"})
            self.assertTrue(all(mode["available"] for mode in modes.values()))
            self.assertIsNone(modes["baseline"]["market_direction"])
            self.assertIsNotNone(modes["market_only"]["market_direction"])
            self.assertIsNotNone(modes["sector_only"]["sector_strength"])
            self.assertIsNotNone(modes["combined"]["sector_strength"])
