"""Run the bundled synthetic paper session on a chosen date in India."""

import argparse
import json
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.core.market_time import IST, timestamp
from backend.core.paths import ROOT
from backend.execution.paper.engine import PaperEngine


def wait_until(when):
    remaining = (when - datetime.now(IST)).total_seconds()
    while remaining > 0:
        time.sleep(min(remaining, 30))
        remaining = (when - datetime.now(IST)).total_seconds()


def run(session_date, output) -> int:
    config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    demo_date, session = next(iter(config["sessions"].items()))
    offset = timedelta(days=(session_date - date.fromisoformat(demo_date)).days)
    config["sessions"] = {session_date.isoformat(): session}
    closes_at = datetime.fromisoformat(f"{session_date}T{session['close']}").replace(tzinfo=IST)
    if datetime.now(IST) >= closes_at:
        raise ValueError("The requested synthetic session has already closed.")

    output.mkdir(parents=True, exist_ok=False)
    with closing(PaperEngine(config, output / "state.sqlite3")) as engine:
        engine.report(output)
        print(f"PAPER ONLY · Synthetic India session {session_date} · closes {closes_at.isoformat()}", flush=True)
        snapshots = (ROOT / "data" / "demo_quotes.jsonl").read_text(encoding="utf-8").splitlines()
        missed = 0
        for line in snapshots:
            if not line.strip():
                continue
            snapshot = json.loads(line)
            observed = timestamp(snapshot["observed_at"]) + offset
            snapshot["observed_at"] = observed.isoformat()
            for quote in snapshot["quotes"]:
                quote["timestamp"] = (timestamp(quote["timestamp"]) + offset).isoformat()
            wait_until(observed)
            now = datetime.now(IST)
            if (now - observed).total_seconds() > config["max_quote_age_seconds"]:
                missed += 1
                engine.record_problem(f"Missed scheduled synthetic snapshot: {snapshot['id']}", now)
                result = "missed"
            else:
                result = engine.process(snapshot, now, (ROOT / "PAUSE_ENTRIES").exists())
            engine.report(output)
            print(f"{datetime.now(IST).isoformat()} {snapshot['id']}: {result}", flush=True)
        wait_until(closes_at)
        report = engine.report(output)
        status = f"Session incomplete ({missed} missed snapshots)" if missed else "Session complete"
        print(f"{status} · {len(report['fills'])} fills · {len(report['state']['positions'])} open positions", flush=True)
        print(f"Morning report: {output / 'report.html'}", flush=True)
    return int(missed > 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("india_date", type=date.fromisoformat)
    args = parser.parse_args()
    raise SystemExit(run(args.india_date, ROOT / "output" / f"overnight-{args.india_date}"))
