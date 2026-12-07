import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from historical_opening_range import scan_coverage
from night_trader import IST
from opening_range import MINUTE, WATCHLIST


class HistoricalCoverageTests(unittest.TestCase):
    def test_audit_classifies_each_symbol_and_excludes_holdout(self):
        start = datetime(2026, 12, 3, 9, 15, tzinfo=IST)
        earlier = start.replace(day=2)
        holdout = start.replace(day=4)

        def row(at, low=19):
            return [at.isoformat(), 20, 21, low, 20, 100]

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for symbol in WATCHLIST:
                rows = [row(earlier + i * MINUTE) for i in range(360)]
                rows.extend(row(start + i * MINUTE) for i in range(360)
                            if symbol != "TRIDENT" or i not in (0, 30))
                if symbol == "HCC":
                    rows.append(row(start))
                if symbol == "YESBANK":
                    rows[360] = row(start, low=22)
                rows.append(row(holdout))
                (folder / f"{symbol}.json").write_text(json.dumps(rows))
            complete, issues = scan_coverage(folder)

        self.assertEqual(list(complete), [earlier.date()])
        self.assertEqual(list(issues), [start.date()])
        self.assertEqual(issues[start.date()]["TRIDENT"]["missing_open"], {start})
        self.assertEqual(issues[start.date()]["TRIDENT"]["missing_later"], {start + 30 * MINUTE})
        self.assertEqual(issues[start.date()]["YESBANK"]["invalid"], {start})
        self.assertEqual(issues[start.date()]["HCC"]["duplicate"], {start})
