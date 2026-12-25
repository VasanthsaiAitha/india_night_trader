"""Prepare a deterministic research record using the real PAPER controller."""

import json
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

from backend.core.market_time import IST
from backend.execution.paper.controller import StrategyPaperSessionController
from backend.persistence.research_journal import ResearchJournal
from tests.test_paper_strategy_bridge import FakeCache, instruments_fixture
from tests.test_paper_strategy_session import MutableClock, read_report, strategy_config, wait_for


def main(journal_root: Path, output: Path):
    output.mkdir(parents=True)
    journal = ResearchJournal(journal_root / "research.sqlite3")
    clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
    config = strategy_config(
        strategies=("opening_range", "momentum", "vwap"),
        sessions={"2026-12-15": {
            "open": "09:15", "entries_until": "14:30", "exit_after": "15:00", "close": "15:06",
        }},
    )
    config["strategy"]["evaluation_mode"] = "independent"
    config_path = output / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    broker_quotes = Mock(side_effect=AssertionError("Unexpected broker access"))
    controller = StrategyPaperSessionController(
        config_path, output / "feed.json", output / "report",
        cache_factory=FakeCache, instruments=instruments_fixture(),
        broker_quotes=broker_quotes, now_fn=clock, poll_seconds=0.05,
        research_journal=journal,
    )
    try:
        controller.start()
        wait_for(lambda: (read_report(controller.report) or {}).get("state", {}).get("positions"))
        clock.set(datetime(2026, 12, 15, 15, 5, 10, tzinfo=IST))
        wait_for(lambda: any(
            row["side"] == "SELL"
            for row in (read_report(controller.report) or {}).get("fills", [])
        ))
        clock.set(datetime(2026, 12, 15, 15, 6, tzinfo=IST))
        wait_for(lambda: controller.status()["state"] == "complete")
    finally:
        controller.close()
    broker_quotes.assert_not_called()
    report = read_report(controller.report)
    with journal.connect(read_only=True) as db:
        session = db.execute("SELECT session_id FROM research_sessions").fetchone()
        session_id = session["session_id"]
    portfolios = journal.list_portfolios(session_id)
    trades = journal.list_trades(session_id)
    assert len(portfolios) == 3 and trades and not report["state"]["positions"]
    for row in portfolios:
        completed = [trade for trade in trades if trade["portfolio"] == row["strategy"]]
        assert row["cash_paise"] == row["starting_capital_paise"] + sum(
            (trade["exit_price_paise"] - trade["entry_price_paise"]) * trade["quantity"]
            - trade["entry_fee_paise"] - trade["exit_fee_paise"]
            for trade in completed
        )
    print(json.dumps({"sessionId": session_id, "portfolioCount": len(portfolios),
                      "tradeCount": len(trades)}))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
