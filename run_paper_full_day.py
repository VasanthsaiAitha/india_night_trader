"""Validate or start the dated, read-only prospective PAPER session."""

import argparse
import json
import logging
import os
import time
from collections import Counter
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path

from backend.market_data.discovery import Discovery
from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.live_feed import KotakReadOnlyMarketData
from backend.market_data.cache import HistoricalCache
from backend.execution.paper.engine import clock, validate_config
from backend.execution.paper.strategy_bridge import validate_strategy_config
from backend.execution.paper.controller import StrategyPaperSessionController

from backend.brokers.kotak.credentials import local_credential
from backend.persistence.research_journal import ResearchJournal
from backend.reporting.strategy_morning import build_morning_report, write_morning_report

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
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--credential-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--check-feed", action="store_true")
    parser.add_argument("--baseline-report", type=Path)
    parser.add_argument("--exit-buffer-seconds", type=int, choices=range(121), metavar="0..120", default=30)
    args = parser.parse_args()
    config = validate_config(json.loads(args.config.read_bytes()))
    strategy = validate_strategy_config(config["strategy"])
    watchlist = strategy["live_symbols"]
    (session_date,) = map(date.fromisoformat, config["sessions"])
    schedule = config["sessions"][str(session_date)]
    if (
        config["data_label"] != "external"
        or config["starting_cash_inr"] != 100_000
        or strategy["enabled"] is not True
        or strategy["signal_mode"] != "live"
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
        print(f"Config: {args.config}; schedule (IST): {schedule}; pacing: {PACING_SECONDS}s.")
        return 0

    evaluation = strategy["evaluation_mode"]
    suffix = "-independent" if evaluation == "independent" else ""
    output = ROOT / "output" / f"paper-full-day-{session_date}{suffix}"
    now = datetime.now(IST)
    if not args.check_feed and (now.date() != session_date or now.time() >= clock(schedule["open"])):
        parser.exit(1, f"Launch on {session_date} IST before {schedule['open']} for a full day.\n")

    baseline = None
    if args.baseline_report is not None:
        baseline = json.loads(args.baseline_report.read_bytes())
        baseline_strategy = baseline.get("strategy", {})
        if (
            baseline.get("mode") != "PAPER ONLY"
            or baseline_strategy.get("signal_mode") != "live"
            or baseline_strategy.get("evaluation_mode", "shared") != "shared"
            or date.fromisoformat(baseline_strategy["session_date"]) >= session_date
        ):
            parser.error("The baseline must be an earlier prospective shared PAPER report.")

    if not args.check_feed:
        from scripts.utilities.check_paper_readiness import windows_watchers
        if os.name == "nt" and windows_watchers() > 1:
            parser.exit(1, "Another standalone PAPER watcher is present.\n")
        if output.exists():
            parser.exit(1, "Dated output already exists; inspect the session evidence.\n")

    # A connectivity check records only today's prospective master. The actual
    # session requires the master dated for its own India trading day.
    os.environ["NEO_LOG_FILE_ENABLED"] = "false"
    try:
        key = local_credential("NEO_CONSUMER_KEY", "", args.credential_file, allow_prompt=False)
        discovery = Discovery(consumer_key=key)
        discovery.load(str(now.date() if args.check_feed else session_date))
        instruments = discovery.data["instruments"]
        validate_symbols(watchlist, instruments)
        provider = KotakReadOnlyMarketData(consumer_key=key, min_request_interval=PACING_SECONDS)
        if args.check_feed:
            print("Master covers 14/14 watchlist symbols.", flush=True)
            quotes = provider.quotes(watchlist, instruments)
            print(f"Read-only feed responded with "
                  f"{len(quotes)}/14 usable two-sided quotes. Outside market hours, "
                  "this check does not establish session freshness.")
            return 0
    except Exception as exc:
        parser.exit(1, f"Read-only Kotak preflight failed ({type(exc).__name__}).\n")

    now = datetime.now(IST)
    if now.date() != session_date or now.time() >= clock(schedule["open"]):
        parser.exit(1, "Master validation finished after the opening deadline.\n")

    output.mkdir(parents=True, exist_ok=False)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        handlers=[logging.FileHandler(output / "session.log", encoding="utf-8"), logging.StreamHandler()],
    )
    logger = logging.getLogger("paper_full_day")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("backend.market_data.live_feed").setLevel(logging.DEBUG)
    database = output / "research.sqlite3"
    journal = ResearchJournal(database) if evaluation == "independent" else None
    if journal is not None:
        journal.ensure_schema()
    controller = StrategyPaperSessionController(
        args.config, output / "unused-quotes.jsonl", output,
        live_market_data=provider, instruments=instruments, research_journal=journal,
        exit_buffer_seconds=args.exit_buffer_seconds,
    )
    controller.start()
    logger.info("Controller started. PID=%s config=%s output=%s symbols=%s",
                os.getpid(), args.config, output, len(watchlist))
    last_data = None
    monitor = output / "health.jsonl"

    def record_health():
        status = controller.status()
        research_bytes = 0
        for path in (database, database.with_name(database.name + "-wal")):
            with suppress(FileNotFoundError):
                research_bytes += path.stat().st_size
        sample = {
            "at": datetime.now(IST).isoformat(),
            "state": status["state"],
            "system_health": status.get("system_health"),
            "research_bytes": research_bytes,
        }
        with monitor.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(sample) + "\n")
        return status

    try:
        while controller.worker.is_alive():
            record_health()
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
    result = record_health()
    if result["state"] == "complete" and not controller.report.is_file():
        logger.error("PAPER completed without a persisted report.")
        return 1
    if journal is not None:
        with journal.connect(read_only=True) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                logger.error("Research database quick_check failed.")
                return 1
        if controller.report.is_file():
            report = json.loads(controller.report.read_bytes())
            payload = build_morning_report(report, completion_status=result["state"])
            cutoff = datetime.combine(session_date, clock(schedule["exit_after"]), IST)
            holdings = Counter()
            for fill in report.get("fills", []):
                if datetime.fromisoformat(fill["at"]) < cutoff:
                    direction = 1 if fill["side"] == "BUY" else -1
                    holdings[fill["portfolio"], fill["symbol"]] += direction * fill["qty"]
            cutoff_positions = [
                {"portfolio": portfolio, "symbol": symbol, "qty": qty}
                for (portfolio, symbol), qty in sorted(holdings.items()) if qty
            ]
            payload["sections"][0]["data"]["positions_entering_cutoff"] = cutoff_positions
            if baseline is not None:
                comparison = next(section for section in payload["sections"]
                                  if section["id"] == "strategy_comparison")
                comparison["data"]["prior_shared_session"] = {
                    "session_date": baseline["strategy"]["session_date"],
                    "starting_equity_inr": baseline["starting_cash"] / 100,
                    "ending_equity_inr": baseline["equity"] / 100,
                    "performance": baseline["strategy"]["performance"],
                    "limitations": (
                        "Days differ in prices, signals and feed conditions. The shared account "
                        "also allowed cross-strategy exits and had one set of capital and risk "
                        "limits. Compare descriptively without attributing differences to mode."
                    ),
                }
            write_morning_report(payload, output / "morning")
    logger.info("Controller ended. State=%s report=%s", result["state"], controller.report)
    return 0 if result["state"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
