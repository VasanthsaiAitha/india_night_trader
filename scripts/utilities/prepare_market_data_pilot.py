"""Prepare, inspect or import an authorized local TejHQ watchlist capture."""

import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3
from decimal import InvalidOperation

from backend.market_data.daily_pipeline import PipelineError
from backend.market_data.providers.pilot import MarketDataPilot, pilot_sessions
from backend.market_data.providers.request_budget import ProviderError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--inspect", action="store_true", help="Open an existing pilot read-only.")
    parser.add_argument("--capture", type=Path, help="Import local snapshots and actions.")
    parser.add_argument("--captured-on", type=date.fromisoformat)
    parser.add_argument("--nse-rights-reference", help="Reference to reviewed access and retention authorization.")
    parser.add_argument("--rank-budget-inr")
    parser.add_argument("--synthetic", action="store_true", help="Use a separate synthetic pilot database.")
    args = parser.parse_args(argv)
    if bool(args.capture) != bool(args.captured_on):
        parser.error("--capture and --captured-on must be used together.")
    if args.capture and args.inspect:
        parser.error("--inspect is read-only.")
    if args.capture and not args.synthetic and not (args.nse_rights_reference or "").strip():
        parser.error("An authorized local capture requires --nse-rights-reference.")

    try:
        pilot = MarketDataPilot(args.database, **({} if args.inspect else {
            "sessions": pilot_sessions(args.end_date),
            "input_kind": "synthetic" if args.synthetic else "authorized_local",
        }))
        report = pilot.coverage()
        report["session_dates"] = [day.isoformat() for day in pilot.sessions]
        if args.capture:
            imported = pilot.import_capture(
                args.capture, captured_on=args.captured_on, rights_reference=args.nse_rights_reference)
            report.update(pilot.coverage())
            report["import"] = imported
        if args.rank_budget_inr:
            report["ranking"] = pilot.rank(args.rank_budget_inr)
    except (OSError, sqlite3.Error, ProviderError, PipelineError, InvalidOperation, ValueError) as exc:
        if isinstance(exc, (ProviderError, PipelineError)):
            parser.exit(2, f"Pilot failed. {exc}\n")
        parser.exit(2, "Pilot failed. Check the local inputs and pilot database.\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
