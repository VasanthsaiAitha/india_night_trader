import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from paper_session import PaperSession
from night_trader import timestamp


class Receipt(unittest.TestCase):
    def test_publish_preserves_source_and_prior_receipt(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            session = PaperSession(root/"config",root/"feed",root)
            old = "2020-01-01T00:00:00+00:00"
            session._publish_feed([dict(timestamp=old),dict(timestamp=old,received_at=old)])
            snap = json.loads(session.feed.read_text())
            a,b = snap["quotes"]
            self.assertEqual(a["timestamp"],old)
            self.assertEqual(timestamp(a["received_at"]),timestamp(snap["observed_at"]))
            self.assertEqual(b["received_at"],old)
