"""Local API state and path defaults."""

import os
from pathlib import Path
from backend.persistence.live_journal import Journal
from backend.core.paths import ROOT


DEFAULT_REPORT = ROOT / "output" / "report.json"
CONTROL_ROOT = Path(os.environ.get("NIGHT_TRADER_DASHBOARD_ROOT", ROOT / "output" / "dashboard"))
LIVE_POLICY = Path(os.environ.get("NIGHT_TRADER_LIVE_ROOT", ROOT / "output" / "live-test")) / "policy.json"


def live_journal():
    return Journal(LIVE_POLICY.with_name("journal.sqlite3")) if "NIGHT_TRADER_LIVE_ROOT" in os.environ else Journal()
