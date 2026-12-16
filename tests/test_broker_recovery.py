import unittest
from datetime import datetime, timedelta, timezone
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
