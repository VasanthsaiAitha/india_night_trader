import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from dashboard_backend import recent
from kotak_session import KotakSession, LiveCheckError, SessionExpired
from paper_screen import screen


class Recovery(unittest.TestCase):
    def setUp(self):
        self.s = KotakSession(None, None, None)
        self.ok = {"stat": "Ok", "stCode": 200}
        self.now = datetime(2026, 12, 9, 18, 29, 59, tzinfo=timezone.utc)

    @patch("kotak_session.time.sleep")
    def test_recovery(self, sleep):
        def dependency():
            self.s.http = 424
            return {}
        calls = iter([dependency, lambda: {"stCode": 300015}, lambda: self.ok])
        self.s._once = lambda *args: next(calls)()
        self.assertEqual(self.s._request(None, "limits"), self.ok)
        self.assertEqual(self.s.health["limits"], "responding")
        self.assertEqual([c.args[0] for c in sleep.call_args_list if c.args[0] >= 1], [1, 2])

    @patch("kotak_session.time.sleep")
    def test_timeout_and_writes(self, sleep):
        for method in ("limits", "place_order", "modify_order", "cancel_order"):
            self.s._once = Mock(side_effect=TimeoutError)
            with self.assertRaises(TimeoutError):
                self.s._request(None, method)
            self.assertEqual(self.s._once.call_count, 3 if method == "limits" else 1)

    def test_rate_and_auth(self):
        self.s._once = Mock(return_value={"stCode": 429})
        for _ in range(2):
            with self.assertRaises(LiveCheckError):
                self.s._request(None, "limits")
        self.s._once.assert_called_once()
        self.s._once = Mock(side_effect=SessionExpired("expired"))
        with self.assertRaises(SessionExpired):
            self.s._request(None, "positions")
        self.assertEqual(self.s.health["positions"], "authentication")

    def test_stale(self):
        self.assertTrue(recent(self.now.isoformat(), self.now))
        for seconds in (-120, 1):
            self.assertFalse(recent((self.now + timedelta(seconds=seconds)).isoformat(), self.now))
        self.assertFalse(recent(self.now.isoformat(), self.now + timedelta(seconds=2)))

    def test_screen(self):
        row = dict(symbol="DEMO", bid="20", ask="20.01", bid_size=1, ask_size=1,
                   timestamp=self.now.isoformat())
        data = dict(feed_status="ready", quotes=[row, dict(row, bid="25", ask="25")])
        self.assertEqual(len(screen(data, self.now)), 1)
        self.assertFalse(screen(data, self.now + timedelta(seconds=31)))
        self.assertFalse(screen(dict(data, feed_status="disconnected"), self.now))

    def test_historical_upstream_503_retries_on_central_host_and_restores_base_url(self):
        session = KotakSession(None, None, None)
        session._sdk = SimpleNamespace(configuration=SimpleNamespace(
            base_url="https://e41.kotaksecurities.com"))
        seen = []

        def once(generation, method, *args, **kwargs):
            seen.append(session._sdk.configuration.base_url)
            if len(seen) == 1:
                session.http = 503
                session.historical_diagnostic = {
                    "http_status": 503, "broker_codes": {"code": "503"}, "retry_after": None,
                }
                return {"code": "503", "error": "Service temporarily unavailable",
                        "message": "Circuit breaker is open - too many recent failures"}
            session.http = 200
            session.historical_diagnostic = {
                "http_status": 200, "broker_codes": {}, "retry_after": None,
                "top_level_status": "SUCCESS", "has_candles_list": True,
                "candle_count": 1, "interval_echoed": "",
            }
            return {"status": "SUCCESS", "data": {"candles": [
                ["2026-11-27T00:00:00+0530", 1, 2, 0.5, 1.5, 10],
            ]}}

        session._once = once
        with patch("kotak_session.time.sleep"):
            result = session._request(
                object(), "historical_data", neosymbol="nse_cm|1", interval="D",
                from_date="2026-11-27", to_date="2026-11-27",
            )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(seen, [
            "https://e41.kotaksecurities.com",
            "https://mis.kotaksecurities.com",
        ])
        self.assertEqual(session._sdk.configuration.base_url,
                         "https://e41.kotaksecurities.com")
        self.assertEqual(session.health["historical_data"], "responding")
        self.assertTrue(session.historical_diagnostic["fallback_used"])

    def test_historical_rate_limited_one_minute_is_not_retried(self):
        session = KotakSession(None, None, None)
        session._sdk = SimpleNamespace(configuration=SimpleNamespace(
            base_url="https://e41.kotaksecurities.com"))

        def once(generation, method, *args, **kwargs):
            session.http = 429
            session.retry_after = "60"
            session.historical_diagnostic = {
                "http_status": 429, "broker_codes": {"code": "429"}, "retry_after": "60",
            }
            return {"code": "429", "message": "too many requests"}

        session._once = Mock(side_effect=once)
        with self.assertRaisesRegex(LiveCheckError, "rate limited"):
            session._request(
                object(), "historical_data", neosymbol="nse_cm|1", interval="1min",
                from_date="2026-11-27", to_date="2026-11-27",
            )
        session._once.assert_called_once()
        self.assertEqual(session._sdk.configuration.base_url,
                         "https://e41.kotaksecurities.com")
        self.assertNotIn("fallback_used", session.historical_diagnostic)

    def test_historical_fallback_503_raises_once_and_restores_base_url(self):
        session = KotakSession(None, None, None)
        session._sdk = SimpleNamespace(configuration=SimpleNamespace(
            base_url="https://e41.kotaksecurities.com"))

        def once(generation, method, *args, **kwargs):
            session.http = 503
            session.historical_diagnostic = {
                "http_status": 503, "broker_codes": {"code": "503"}, "retry_after": None,
            }
            return {"code": "503", "message": "Circuit breaker is open"}

        session._once = Mock(side_effect=once)
        with patch("kotak_session.time.sleep"):
            with self.assertRaisesRegex(LiveCheckError, "upstream dependency"):
                session._request(
                    object(), "historical_data", neosymbol="nse_cm|1", interval="D",
                    from_date="2026-11-27", to_date="2026-11-27",
                )
        self.assertEqual(session._once.call_count, 2)
        self.assertEqual(session._sdk.configuration.base_url,
                         "https://e41.kotaksecurities.com")
        self.assertTrue(session.historical_diagnostic["fallback_used"])
