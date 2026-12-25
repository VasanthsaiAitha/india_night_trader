"""Loopback FastAPI server with a deterministic PAPER market input."""

import json
import os
from pathlib import Path
import socket
import sys

import uvicorn

from backend import main
from backend.api.dashboard import DashboardPaper
from backend.persistence.live_journal import Journal
from tests.test_paper_strategy_bridge import FakeCache, instruments_fixture
from tests.test_paper_strategy_session import strategy_config


def run(root):
    from datetime import datetime

    def snapshot():
        return json.loads((root / "feed.json").read_bytes())

    def now():
        return datetime.fromisoformat(snapshot()["at"])

    def quotes(symbols):
        current = snapshot()
        return [{
            "symbol": name, "timestamp": current["at"], "bid": current["bid"],
            "ask": current["ask"], "bid_size": 100, "ask_size": 100,
        } for name in symbols]

    def paper_factory(workspace, settings, broker_quotes, *, research_journal):
        return DashboardPaper(
            workspace, settings, quotes, now_fn=now, cache_factory=FakeCache,
            instruments=instruments_fixture(), poll_seconds=0.05,
            research_journal=research_journal,
        )

    os.environ["NIGHT_TRADER_ENABLE_LIVE_TEST"] = ""
    os.environ["NIGHT_TRADER_RESEARCH_ROOT"] = str(root / "research")
    main.CONTROL_ROOT = root / "dashboard"
    main.DashboardPaper = paper_factory
    main.LIVE_POLICY = root / "inactive-policy.json"
    main.live_journal = lambda: Journal(root / "inactive-live.sqlite3")

    config = strategy_config(data_label="external", strategies=("opening_range", "momentum"))
    config["strategy"].update(evaluation_mode="independent", portfolios={
        "opening_range": {"max_entries_per_day": 1},
        "momentum": {"daily_loss_inr": 1},
    })
    (root / "config-template.json").write_text(json.dumps(config), encoding="utf-8")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        print(listener.getsockname()[1], flush=True)
        uvicorn.Server(uvicorn.Config(main.app, log_level="warning")).run(sockets=[listener])


if __name__ == "__main__":
    run(Path(sys.argv[1]))
