"""Rank candidates from an existing PAPER quote adapter snapshot. Never submits orders."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from backend.core.market_time import timestamp
from backend.core.money import paise


def screen(snapshot, now, cap="25", budget="200", spread_bps=50, age=30):
    if snapshot.get("feed_status") != "ready":
        return []
    ranked = []
    for row in snapshot["quotes"]:
        bid, ask = paise(row["bid"]), paise(row["ask"])
        if not (0 < bid <= ask < paise(cap) and ask <= paise(budget)):
            continue
        if min(row["ask_size"], row["bid_size"]) < 1:
            continue
        if not 0 <= (now - timestamp(row["timestamp"])).total_seconds() <= age:
            continue
        spread = (ask - bid) * 10000 / bid
        if spread <= spread_bps:
            ranked.append(dict(symbol=row["symbol"], ask_paise=ask, spread_bps=round(spread, 2)))
    return sorted(ranked, key=lambda item: (item["spread_bps"], item["symbol"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--cap", default="25")
    parser.add_argument("--budget", default="200")
    args = parser.parse_args()
    data = json.loads(args.snapshot.read_text(encoding="utf-8"))
    print(json.dumps(screen(data, datetime.now(timezone.utc), args.cap, args.budget)))
