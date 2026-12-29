"""Check local PAPER prerequisites without starting a session."""

import argparse
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.core.market_time import IST, NSE_CALENDAR
from backend.core.paths import ROOT
from backend.execution.paper.engine import clock, validate_config
from backend.execution.paper.strategy_bridge import resolve_signal_date, validate_strategy_config
from backend.persistence.research_journal import ResearchJournal
from backend.strategies.registry import load_strategy
from backend.backtesting.window import DEFAULT_HOLDOUT_FROM


def windows_watchers() -> int:
    # Count only known standalone Python launch commands. Do not return
    # command lines, and do not mistake dashboard services for active workers.
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "$watchers = Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | "
        "Where-Object { $_.CommandLine -match 'run_paper_full_day\\.py|night_trader\\.py[\x22 ]+watch' }; "
        "$ids = @($watchers | ForEach-Object { $_.ProcessId }); "
        "@($watchers | Where-Object { $_.ParentProcessId -notin $ids }).Count"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, check=True, timeout=15,
    )
    return int(result.stdout.strip())


def check(config_path: Path, workspace: Path) -> list[tuple[str, str, str]]:
    results = []

    def record(status, name, detail):
        results.append((status, name, detail))

    for name in ("fastapi", "httpx", "uvicorn", "neo_api_client"):
        try:
            importlib.import_module(name)
        except ImportError:
            record("FAIL", name, "Dependency import failed.")
        else:
            record("PASS", name, "Dependency imported.")

    build = ROOT / "dashboard" / "dist"
    ready = (build / "index.html").is_file() and any((build / "assets").glob("*.js"))
    record("PASS" if ready else "WARNING", "Dashboard build",
           "Build artifacts present." if ready else "Run npm run build from dashboard.")

    try:
        raw = json.loads(config_path.read_bytes())
        if str(raw.get("mode", "paper")).lower() != "paper":
            raise ValueError("PAPER configuration required")
        config = validate_config(raw)
        strategy = validate_strategy_config(config.get("strategy"))
        if not strategy["enabled"]:
            raise ValueError("Strategy is disabled")
        for name in strategy["strategies"]:
            load_strategy(name)
        for day, schedule in config["sessions"].items():
            if not NSE_CALENDAR.is_trading_day(date.fromisoformat(day)):
                raise ValueError("Schedule includes a non-trading day")
            opening, entry, exit_at, closing = (
                clock(schedule[key]) for key in ("open", "entries_until", "exit_after", "close")
            )
            if not opening <= entry <= exit_at < closing:
                raise ValueError("Invalid schedule order")
        record("PASS", "Configuration", "PAPER mode, schema, budgets, risk, strategies and schedule validated.")
        now = datetime.now(IST)
        upcoming = [
            day for day, schedule in config["sessions"].items()
            if datetime.combine(date.fromisoformat(day), clock(schedule["open"]), IST) > now
        ]
        record("PASS" if upcoming else "WARNING", "Session opening",
               "A scheduled opening is upcoming." if upcoming else "All scheduled openings have passed.")
        if any((workspace / "output" / f"paper-full-day-{day}").exists() for day in upcoming):
            record("WARNING", "Dated output",
                   "A scheduled full-day output already exists. Confirm ownership before launch.")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        record("FAIL", "Configuration", f"Validation failed ({type(exc).__name__}).")

    try:
        with TemporaryDirectory(prefix="paper-readiness-", dir=workspace) as folder:
            probe = Path(folder)
            (probe / "report.json").write_text("{}", encoding="utf-8")
            journal = ResearchJournal(probe / "research.sqlite3")
            journal.ensure_schema()
            with journal.connect(read_only=True) as db:
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("SQLite quick check failed")
        record("PASS", "Workspace and SQLite", "Disposable report and database checks passed.")
        free = shutil.disk_usage(workspace).free
        record("PASS" if free >= 1024**3 else "WARNING", "Available disk",
               f"{free / 1024**3:.2f} GiB free in the probe workspace.")
    except (OSError, ValueError, sqlite3.Error) as exc:
        record("FAIL", "Workspace and SQLite", f"Local probe failed ({type(exc).__name__}).")

    protected = resolve_signal_date(DEFAULT_HOLDOUT_FROM) < DEFAULT_HOLDOUT_FROM
    record("PASS" if protected else "FAIL", "Holdout date guard", "Checked date selection without loading data.")
    record("NOT VERIFIED", "Broker and dated master", "Requires a separate authorized live observation.")
    output = workspace / "output"
    if output.is_dir():
        accessible = os.access(output, os.R_OK | os.W_OK)
        record("PASS" if accessible else "WARNING", "Report directory",
               "Existing output directory is accessible." if accessible else "Check directory permissions.")
    else:
        record("NOT VERIFIED", "Report directory", "No existing output directory in the probe workspace.")
    if os.name == "nt":
        try:
            count = windows_watchers()
        except (OSError, subprocess.SubprocessError, ValueError):
            record("NOT VERIFIED", "Standalone watchers", "Windows process inventory was unavailable.")
        else:
            record("WARNING" if count else "PASS", "Standalone watchers",
                   f"{count} recognizable standalone PAPER watcher process(es).")
    record("NOT VERIFIED", "Dashboard worker ownership", "Verify ownership of the target session before launch.")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config.paper-full-day.json")
    parser.add_argument("--workspace", type=Path, default=ROOT)
    args = parser.parse_args()
    results = check(args.config, args.workspace)
    for status, name, detail in results:
        print(f"{status:<12} {name} — {detail}")
    return int(any(status == "FAIL" for status, _, _ in results))


if __name__ == "__main__":
    raise SystemExit(main())
