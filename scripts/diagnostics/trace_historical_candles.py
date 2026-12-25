"""Trace fixed historical candle samples from the captured response to validation."""

import argparse
import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from html import escape
from os.path import relpath
from pathlib import Path
from urllib.parse import quote

from backend.backtesting.historical_opening_range import table
from backend.core.market_time import IST, timestamp
from backend.core.money import paise
from backend.backtesting.opening_range import MINUTE, WATCHLIST, candle


CASES = [
    *((symbol, "2026-10-28", "09:15", "Affected opening candle") for symbol in WATCHLIST),
    ("HCC", "2026-11-12", "13:56", "Before the reported gap"),
    ("HCC", "2026-11-12", "13:57", "Reported later-session gap"),
    ("HCC", "2026-11-12", "13:58", "After the reported gap"),
    *((symbol, "2026-12-02", "09:15", "Clean comparison") for symbol in WATCHLIST),
]
CHECKS = ("low > 0", "low ≤ min(open, close)", "max(open, close) ≤ high")


def by_minute(rows, day):
    found = {}
    for row in rows:
        at = timestamp(row[0]).astimezone(IST)
        if at.date().isoformat() == day:
            found.setdefault(at, []).append(row)
    return found


def checks(values):
    opening, high, low, close = values
    return (low > 0, low <= min(opening, close), max(opening, close) <= high)


def check_text(results):
    return " · ".join(f"{label}: {'PASS' if result else 'FAIL'}" for label, result in zip(CHECKS, results))


def coverage(rows, day, symbol):
    start = datetime.fromisoformat(f"{day}T09:15:00").replace(tzinfo=IST)
    totals = Counter()
    for i in range(360):
        matching = rows.get(start + i * MINUTE, [])
        if not matching:
            totals["missing"] += 1
        elif len(matching) > 1:
            totals["duplicates"] += 1
        else:
            try:
                candle(matching[0][1:5], symbol)
                totals["valid"] += 1
            except ValueError:
                totals["invalid"] += 1
    return tuple(totals[name] for name in ("valid", "missing", "duplicates", "invalid"))


def write_trace(baseline, capture, report):
    manifest = json.loads((capture / "manifest.json").read_bytes())
    captures = {}
    for row in manifest:
        path = capture / row["file"]
        raw = path.read_bytes()
        normal = json.loads(raw)["data"]["candles"]
        exact = json.loads(raw, parse_float=Decimal)["data"]["candles"]
        day = row["date"]
        captures[row["symbol"], day] = (by_minute(normal, day), by_minute(exact, day), row, path)
    original = {symbol: json.loads((baseline / f"{symbol}.json").read_bytes()) for symbol in WATCHLIST}

    rows, sample_results = [], Counter()
    for symbol, day, minute, description in CASES:
        normalized, exact, _, _ = captures[symbol, day]
        at = datetime.fromisoformat(f"{day}T{minute}:00").replace(tzinfo=IST)
        fresh = normalized.get(at, [])
        previous = by_minute(original[symbol], day).get(at, [])
        same = [row[:5] for row in fresh] == [row[:5] for row in previous]
        if len(fresh) != 1:
            state = "MISSING" if not fresh else "DUPLICATE"
            rows.append((description, symbol, f"{day} {minute}", state, "—", "—",
                         "No OHLC check run", "No OHLC check run", "Yes" if same else "No"))
            sample_results[state] += 1
            continue

        raw = exact[at][0]
        values = [Decimal(str(value)) for value in raw[1:5]]
        converted = [paise(value) for value in fresh[0][1:5]]
        raw_checks, app_checks = checks(values), checks(converted)
        try:
            candle(fresh[0][1:5], symbol)
            disposition = "PASS"
        except ValueError:
            disposition = "FAIL"
        assert (disposition == "PASS") == all(app_checks)
        assert timestamp(raw[0]).astimezone(IST) == at
        sample_results[disposition] += 1
        rows.append((description, symbol, raw[0], disposition, ", ".join(map(str, values)),
                     ", ".join(map(str, converted)), check_text(raw_checks), check_text(app_checks),
                     "Yes" if same else "No"))

    details = table(("Sample", "Symbol", "Returned timestamp or missing minute (IST)", "Result",
                     "Raw O, H, L, C (INR)", "Parsed O, H, L, C (paise)", "Raw checks",
                     "App checks", "Baseline row matches"), rows)
    clean = table(("Symbol", "Valid", "Missing", "Duplicate", "Invalid"), [
        (symbol, *coverage(captures[symbol, "2026-12-02"][0], "2026-12-02", symbol))
        for symbol in WATCHLIST
    ])
    links = []
    for _, _, row, path in captures.values():
        link = quote(Path(relpath(path, report.parent)).as_posix())
        text = f"{row['date']} {row['symbol']} · NSE token {row['token']} · requested {row['from_date']} to {row['to_date']}"
        links.append(f'<li><a href="{escape(link, quote=True)}">{escape(text)}</a></li>')

    report.write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kotak historical candle trace</title>
<style>
body{{margin:0;background:#101827;color:#edf3fa;font:15px/1.5 system-ui}}
main{{max-width:90rem;margin:auto;padding:2rem 1rem}}
section{{margin:1rem 0;padding:1rem;background:#172335;border:1px solid #35455f;border-radius:.6rem;overflow-x:auto}}
table{{width:100%;border-collapse:collapse;text-align:left;font-size:.86rem}}
th,td{{padding:.45rem .55rem;border-bottom:1px solid #35455f;vertical-align:top}}
th,a{{color:#abdcc9}}
</style>
<main><h1>Kotak historical candle trace</h1>
<p>Read-only diagnostics for the pre-holdout dataset. This trace did not modify the saved baseline data or replay trades.</p>
<section><h2>Targeted samples</h2>{details}
<p>Returned timestamps are converted from their explicit offset to IST and matched to the expected minute.
Raw checks use the decimal values from the HTTP body. App checks use the integer paise conversion
and the same OHLC validator as the replay.</p></section>
<section><h2>Clean comparison session · December 2, 2026</h2>{clean}
<p>Coverage is measured from 09:15 through 15:14 IST, or 360 expected minutes per symbol.</p></section>
<section><h2>Raw HTTP response bodies</h2><ul>{"".join(links)}</ul>
<p>See the capture manifest for retrieval times and HTTP status. Only successful candle response bodies were saved.
The positional OHLC order follows the <a href="https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md">Kotak historical-data specification</a>.</p></section>
</main></html>""", encoding="utf-8")
    print(dict(sample_results), report)
    for row in rows:
        print(row[:6])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_trace(args.baseline, args.capture, args.output)
