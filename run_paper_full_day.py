"""Validate or start the dated, shared-capital prospective PAPER session."""

import argparse
import json
import logging
import os
import time
from datetime import date, datetime
from pathlib import Path

from backend.market_data.discovery import Discovery
from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.live_feed import KotakReadOnlyMarketData
from backend.market_data.cache import HistoricalCache
from backend.execution.paper.engine import clock, validate_config
from backend.execution.paper.strategy_bridge import validate_strategy_config
from backend.execution.paper.controller import StrategyPaperSessionController

from backend.core.paths import ROOT
CONFIG = ROOT / "config.paper-full-day.json"
PACING_SECONDS = 6.5


def validate_symbols(watchlist, instruments):
    available = {row["symbol"] for row in instruments.values()}
    if missing := sorted(set(watchlist) - available):
        raise ValueError("Missing NSE EQ instruments: " + ", ".join(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    config = validate_config(json.loads(CONFIG.read_bytes()))
    strategy = validate_strategy_config(config["strategy"])
    watchlist = strategy["live_symbols"]
    (session_date,) = map(date.fromisoformat, config["sessions"])
    schedule = config["sessions"][str(session_date)]
    if (
        config["data_label"] != "external"
        or config["starting_cash_inr"] != 100_000
        or strategy["enabled"] is not True
        or strategy["signal_mode"] != "live"
        or strategy.get("evaluation_mode", "shared") != "shared"
        or set(strategy["strategies"]) != {"opening_range", "momentum", "vwap"}
        or len(watchlist) != 14
        or not NSE_CALENDAR.is_trading_day(session_date)
        or schedule != {
            "open": "09:15", "entries_until": "14:30",
            "exit_after": "15:05", "close": "15:30",
        }
    ):
        raise ValueError("The configuration does not match the full-day PAPER plan.")

    if args.validate_only:
        instruments = HistoricalCache.load_nse_instruments(as_of=session_date)
        validate_symbols(watchlist, instruments)
        print(f"Offline validation passed for {session_date}: 14/14 symbols in dated local master.")
        print(f"Config: {CONFIG}; schedule (IST): {schedule}; pacing: {PACING_SECONDS}s.")
        return 0

    now = datetime.now(IST)
    if now.date() != session_date or now.time() >= clock(schedule["open"]):
        parser.exit(1, f"Launch on {session_date} IST before {schedule['open']} for a full day.\n")

    # Refresh the same-day master through the existing read-only discovery workflow.
    discovery = Discovery()
    discovery.load(str(session_date))
    instruments = discovery.data["instruments"]
    validate_symbols(watchlist, instruments)
    now = datetime.now(IST)
    if now.date() != session_date or now.time() >= clock(schedule["open"]):
        parser.exit(1, "Master validation finished after the opening deadline.\n")

    output = ROOT / "output" / f"paper-full-day-{session_date}"
    output.mkdir(parents=True, exist_ok=False)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        handlers=[logging.FileHandler(output / "session.log", encoding="utf-8"), logging.StreamHandler()],
    )
    logger = logging.getLogger("paper_full_day")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("live_market_data").setLevel(logging.DEBUG)
    provider = KotakReadOnlyMarketData(min_request_interval=PACING_SECONDS)
    controller = StrategyPaperSessionController(
        CONFIG, output / "unused-quotes.jsonl", output,
        live_market_data=provider, instruments=instruments,
    )
    controller.start()
    logger.info("Controller started. PID=%s config=%s output=%s symbols=%s",
                os.getpid(), CONFIG, output, len(watchlist))
    last_data = None
    try:
        while controller.worker.is_alive():
            if controller.report.is_file():
                report = json.loads(controller.report.read_bytes())
                verification = report.get("strategy", {}).get("verification") or {}
                market = verification.get("market_data", {})
                if market and market != last_data:
                    logger.info(
                        "Accepted quote at %s; latest candle by symbol: %s",
                        market.get("last_quote_accepted_at"),
                        {symbol: row.get("last_bar_at")
                         for symbol, row in market["symbols"].items()},
                    )
                    last_data = market
            time.sleep(15)
    except KeyboardInterrupt:
        controller.stop()
        controller.worker.join()
    result = controller.status()
    logger.info("Controller ended. State=%s report=%s", result["state"], controller.report)
    return 0 if result["state"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
