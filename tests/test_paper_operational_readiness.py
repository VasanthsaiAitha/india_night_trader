from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from backend.research.service import ResearchNotFound, ResearchService, _inr, _paise_from_inr
from backend.reporting.strategy_morning import build_morning_report
from scripts.utilities.simulate_paper_pacing import simulate
from tests.test_paper_full_day_regimes import OPEN, play_day


class PaperOperationalTests(unittest.TestCase):
    def test_containment_and_numeric_projection(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder)
            reports = workspace / "reports"
            reports.mkdir()
            outside = workspace / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            inside = reports / "inside.json"
            inside.write_text("{}", encoding="utf-8")
            journal = Mock()
            service = ResearchService(journal=journal, reports_root=reports)
            for path in (outside, reports / ".." / outside.name):
                journal.get_export.return_value = {"session_id": "test", "json_path": str(path)}
                with self.assertRaises(ResearchNotFound):
                    service.download_export("example", "json")
            journal.get_export.return_value = {"session_id": "test", "json_path": str(inside)}
            self.assertEqual(service.download_export("example", "json")["content"], b"{}")
        self.assertIsNone(_inr(10**100))
        self.assertIsNone(_paise_from_inr("NaN"))
        self.assertEqual(_paise_from_inr("1.005"), 101)

    def test_pacing_peak(self):
        for symbols in (1, 5, 10, 14, 20):
            with self.subTest(symbols=symbols):
                measured = simulate(symbols)
                self.assertLessEqual(measured["peak_requests_in_60_seconds"], 10)
                self.assertGreaterEqual(measured["scan_max_seconds"], (symbols - 1) * 6.5)
        fourteen = simulate(14)
        self.assertEqual(fourteen["quote_gap_max_seconds"], 97.5)
        self.assertEqual(fourteen["candle_age_at_first_quote_max_seconds"], 150.5)
        delayed = simulate(1, duration=1800, latency=1, quote_lag=4)
        self.assertGreaterEqual(delayed["synthetic_quote_age_mean_seconds"], 5)
        self.assertLess(delayed["synthetic_quote_age_max_seconds"], 6)

    def test_feed_recovery_report(self):
        with TemporaryDirectory() as folder:
            report, metrics = play_day(Path(folder), "failed_breakout", poll_seconds=60)
        health = report["strategy"]["operational_health"]
        self.assertEqual(health["quote_provider_failures"], 1)
        self.assertGreaterEqual(health["feed_recoveries"], 1)
        self.assertGreaterEqual(health["feed_interruption_seconds"], timedelta(minutes=2).total_seconds())
        self.assertGreater(health["strategy_scans"], 0)
        self.assertGreater(health["requested_quote_coverage_pct"], 0)
        self.assertLess(health["requested_quote_coverage_pct"], 100)
        self.assertEqual([event["level"] for event in health["recent_feed_events"][:2]],
                         ["WARNING", "INFO"])
        self.assertEqual(health["database_write_failures"], 0)
        self.assertEqual(health["completion_status"], metrics["status"])
        self.assertGreaterEqual(health["started_at"], (OPEN - timedelta(minutes=1)).isoformat())
        morning = build_morning_report(report)
        self.assertEqual(morning["sections"][0]["data"]["operational_health"], health)
