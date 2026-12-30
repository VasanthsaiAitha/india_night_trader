"""Read only the operator-selected standalone worker's published files."""
import json
from datetime import datetime, timezone
from pathlib import Path


def clock_sample(folder: Path):
    try:
        sample = json.loads((folder / "clock-health.json").read_bytes())
        measured = datetime.fromisoformat(sample["measured_at"])
        offsets = [float(value) for value in sample["samples_seconds"][:3]]
        if not offsets or not all(abs(value) < 86400 for value in offsets):
            return None
        return {"at": measured.isoformat(), "last_offset_ms": round(offsets[-1] * 1000, 1),
                "service": "running" if sample["service"] == "Running" else "inactive or unknown"}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def snapshot(folder: Path, metadata: Path | None = None) -> dict:
    report = json.loads((folder / "report.json").read_bytes())
    if report["mode"] != "PAPER ONLY":
        raise ValueError("A PAPER report is required")
    with (folder / "health.jsonl").open("rb") as stream:
        stream.seek(0, 2)
        stream.seek(max(0, stream.tell() - 131072))
        lines = stream.read().splitlines(keepends=True)
    heartbeat = json.loads(next(line for line in reversed(lines) if line.endswith(b"\n")))
    health = heartbeat["system_health"]
    if health.get("session_id") and health["session_id"] != report["strategy"]["session_id"]:
        raise ValueError("Session mismatch")
    meta = json.loads(metadata.read_bytes()) if metadata and metadata.is_file() else {}
    if meta.get("date_ist") != report["strategy"]["session_date"]:
        meta = {}
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat["at"])).total_seconds()
    keys = ("market_data_source", "maximum_quote_gap_seconds", "seconds_since_accepted_quote",
            "rest_spacing", "feed_recoveries", "rate_limit", "consecutive_feed_failures", "process")
    portfolios = {}
    for name, book in report["strategy"]["portfolios"].items():
        portfolios[name] = {key: book[key] for key in ("starting_capital_paise", "equity_paise",
            "realized_pnl_paise", "unrealized_pnl_paise", "fees_paid_paise")}
        portfolios[name].update(open=len(book["open_positions"]), completed=len(book["closed_trades"]))
    positions = [{"strategy": name, "symbol": symbol, "quantity": pos.get("qty", pos.get("quantity"))}
                 for name, book in report["strategy"]["portfolios"].items()
                 for symbol, pos in book["open_positions"].items()]
    trades = [{"strategy": name, "symbol": t["symbol"], "quantity": t["quantity"], "exit_at": t["exit_at"],
               "net_pnl_paise": t["net_pnl_paise"]} for name, book in report["strategy"]["portfolios"].items()
              for t in book["closed_trades"]]
    return {"positions": positions, "trades": trades, "state": heartbeat["state"], "at": heartbeat["at"], "stale": age < 0 or age > 45,
            "branch": meta.get("branch"), "commit": meta.get("commit"), "portfolios": portfolios,
            "health": {key: health.get(key) for key in keys},
            "clock": clock_sample(folder),
            "quote_age_max": report["strategy"]["operational_health"].get("max_accepted_quote_age_seconds"),
            "report_available": True, "manifest_available": (folder / "SHA256SUMS.txt").is_file()}
