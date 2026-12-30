import json
import tempfile
import unittest
from pathlib import Path

from backend.reporting.standalone import snapshot


class StandaloneMonitorTests(unittest.TestCase):
    def test_partial_heartbeat_skipped_and_unknown_fields_not_exposed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "report.json").write_text(json.dumps({
                "mode": "PAPER ONLY", "strategy": {"session_date": "2026-12-30", "session_id": "one",
                "portfolios": {}, "operational_health": {}},
            }))
            (root / "health.jsonl").write_bytes(
                b'{"at":"2000-01-01T00:00:00+00:00","state":"running","system_health":{"session_id":"one","private":"omit"}}\n{"at":'
            )
            (root / "clock-health.json").write_text(json.dumps({"measured_at":"2000-01-01T00:00:00+00:00",
                                                               "service":"Stopped","samples_seconds":[0.15]}))
            status = snapshot(root)
            self.assertTrue(status["stale"])
            self.assertEqual(status["clock"]["last_offset_ms"], 150.0)
            self.assertNotIn("private", status["health"])
