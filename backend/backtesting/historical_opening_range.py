"""Summarize a fixed opening-range replay across complete NSE candle sessions."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, datetime
from html import escape
from pathlib import Path

from backend.core.market_time import IST, timestamp
from backend.core.paths import ROOT
from backend.execution.paper.engine import clock
from backend.backtesting.opening_range import MINUTE, OPENING_MINUTES, WATCHLIST, candle, replay_frames

SESSION_COUNT = 20
CUTOFF = date(2026, 12, 3)
STARTING_CASH = 20000
PRICE_CAP = "25"


ISSUE_LABELS = {
    "missing_open": "Missing opening-range candles",
    "missing_later": "Missing later-session candles",
    "duplicate": "Duplicate timestamp",
    "invalid": "Invalid OHLC",
    "off_minute": "Off-minute timestamp",
}


def scan_coverage(source):
    config = json.loads((ROOT / "config.example.json").read_bytes())
    session = next(iter(config["sessions"].values()))
    opening, close = clock(session["open"]), clock(session["close"])
    prices = defaultdict(dict)
    issues = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    seen = set()
    dates = set()
    for symbol in WATCHLIST:
        for row in json.loads((source / f"{symbol}.json").read_bytes()):
            at = timestamp(row[0]).astimezone(IST)
            day = at.date()
            if day > CUTOFF or day.weekday() >= 5 or not opening <= at.time() < close:
                continue
            dates.add(day)
            key = (at, symbol)
            if key in seen:
                issues[day][symbol]["duplicate"].add(at)
            seen.add(key)
            if at.second or at.microsecond:
                issues[day][symbol]["off_minute"].add(at)
                continue
            try:
                prices[at][symbol] = candle(row[1:5], symbol)
            except (TypeError, ValueError):
                issues[day][symbol]["invalid"].add(at)

    complete = {}
    for day in sorted(dates):
        start = datetime.combine(day, opening, IST)
        end = datetime.combine(day, close, IST)
        expected = [start + index * MINUTE for index in range((end - start) // MINUTE)]
        for index, at in enumerate(expected):
            reason = "missing_open" if index < OPENING_MINUTES else "missing_later"
            for symbol in WATCHLIST:
                if (at, symbol) not in seen:
                    issues[day][symbol][reason].add(at)
        if day not in issues:
            complete[day] = [(at, prices[at]) for at in expected]
    return complete, dict(issues)


def load_sessions(source):
    complete, issues = scan_coverage(source)
    if len(complete) < SESSION_COUNT:
        raise ValueError(f"Only {len(complete)} complete shared sessions available. Need {SESSION_COUNT}.")
    incomplete = {
        day: {
            symbol: ", ".join(f"{len(by_kind[kind])} {label.lower()}"
                              for kind, label in ISSUE_LABELS.items() if kind in by_kind)
            for symbol, by_kind in by_symbol.items()
        }
        for day, by_symbol in issues.items()
    }
    return list(complete.items())[-SESSION_COUNT:], incomplete


def money(paise):
    sign = "-" if paise < 0 else ""
    return f"{sign}₹{abs(paise) / 100:,.2f}"


def table(headers, rows):
    heading = "".join(f"<th scope='col'>{escape(str(cell))}</th>" for cell in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table>"


def format_minutes(minutes):
    def display(minute):
        return minute.strftime("%H:%M:%S" if minute.second or minute.microsecond else "%H:%M")

    ordered = sorted(minutes)
    spans = []
    start = end = ordered[0]
    for minute in ordered[1:]:
        if minute != end + MINUTE:
            spans.append((start, end))
            start = minute
        end = minute
    spans.append((start, end))
    return ", ".join(display(start) if start == end else f"{display(start)}–{display(end)}"
                     for start, end in spans)


def write_coverage(source, output):
    complete, issues = scan_coverage(source)
    dates = sorted(complete.keys() | issues.keys())
    if not dates:
        raise ValueError("No in-window candles to audit.")
    details = []
    affected_days = defaultdict(set)
    totals = Counter()
    for day, by_symbol in sorted(issues.items()):
        for symbol in WATCHLIST:
            if symbol not in by_symbol:
                continue
            affected_days[symbol].add(day)
            for kind, label in ISSUE_LABELS.items():
                times = by_symbol[symbol].get(kind)
                if times:
                    totals[symbol, kind] += len(times)
                    details.append((day, symbol, label, len(times), format_minutes(times)))

    affected = sorted(issues)
    summary = table(("Symbol", "Dates affected", *ISSUE_LABELS.values()), [
        (symbol, len(affected_days[symbol]), *(totals[symbol, kind] for kind in ISSUE_LABELS))
        for symbol in WATCHLIST
    ])
    detail_table = table(("India date", "Symbol", "Issue", "Minutes", "Time in IST"), details)
    output.mkdir(parents=True, exist_ok=True)
    report = output / "coverage.html"
    report.write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NSE historical candle coverage</title>
<style>
body{{margin:0;background:#101827;color:#edf3fa;font:16px/1.55 system-ui}}
main{{max-width:72rem;margin:auto;padding:2rem 1rem}}
section{{margin:1rem 0;padding:1rem;background:#172335;border:1px solid #35455f;border-radius:.6rem;overflow-x:auto}}
table{{width:100%;border-collapse:collapse;text-align:left;font-size:.9rem}}
th,td{{padding:.45rem .6rem;border-bottom:1px solid #35455f;vertical-align:top}}
th{{color:#abdcc9}} td:nth-child(4){{font-variant-numeric:tabular-nums}}
a{{color:#abdcc9}}
</style>
<main><h1>NSE historical candle coverage</h1>
<p>TRIDENT, YESBANK, and HCC · {dates[0]} through {dates[-1]} · all times in IST.</p>
<p><strong>{len(affected)} of {len(dates)} candidate dates excluded ({len(affected) / len(dates):.0%})</strong>
· {len(complete)} complete dates. The baseline uses the latest {min(SESSION_COUNT, len(complete))} complete dates.</p>
<section><h2>Issues by symbol</h2>{summary}</section>
<section><h2>Excluded dates and affected minutes</h2>{detail_table if details else '<p>No exclusions.</p>'}</section>
<section><h2>Coverage rules</h2>
<p>Each candidate is a weekday with an in-window candle for at least one watchlist symbol.
A usable session needs exactly one valid candle for every symbol at each minute from 09:15 to 15:14.
Opening-range candles cover 09:15 to 09:29. Later-session checks start at 09:30.
A repeated timestamp counts once per symbol and minute. Invalid OHLC means the candle did not pass
the replay's price consistency checks. Issue categories can overlap at the same minute.</p>
<p>Source: <a href="https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md">Kotak Neo historical NSE candles</a>.
Dates from December 4 onward are excluded from this audit and reserved for holdout testing.</p></section>
</main></html>""", encoding="utf-8")
    print(f"Coverage: {len(complete)} complete, {len(affected)} excluded out of {len(dates)} candidate dates.")
    for symbol in WATCHLIST:
        print(f"{symbol}: {len(affected_days[symbol])} excluded dates; "
              + ", ".join(f"{label.lower()}={totals[symbol, kind]}" for kind, label in ISSUE_LABELS.items()))
    print(f"Report: {report}")

def run(source, output):
    sessions, incomplete = load_sessions(source)
    output.mkdir(parents=True, exist_ok=False)
    cash = peak = STARTING_CASH
    drawdown = fees = 0
    drawdown_percent = 0
    peak_at = trough_at = sessions[0][1][0][0].isoformat()
    peak_for_drop = peak_at
    daily, fills, skipped = [], [], []
    counts = Counter()
    for day, frames in sessions:
        report = replay_frames(frames, output / "sessions" / day.isoformat(), cash=cash / 100,
                               cap=PRICE_CAP, historical=True)
        if report["state"]["positions"]:
            raise ValueError(f"Unclosed positions on {day}; cannot carry the ending equity forward as cash.")
        estimates = report["fills"]
        session_skips = [event for event in report["events"] if event["kind"] == "STRATEGY"
                         and event["detail"].startswith("Skipped:")]
        counts.update(event["detail"] for event in session_skips)
        skipped.extend((day, event["symbol"], event["detail"]) for event in session_skips)
        for fill in estimates:
            at = timestamp(fill["at"]).astimezone(IST).strftime("%H:%M")
            pnl = money(fill["pnl"]) if fill["side"] == "SELL" else ""
            fills.append((day, at, fill["symbol"], fill["side"], fill["qty"], money(fill["price"]),
                          money(fill["fee"]), pnl, fill["reason"]))
        for point in report["curve"]:
            value = point["value"]
            point_at = timestamp(point["at"]).astimezone(IST).isoformat()
            if value > peak:
                peak, peak_at = value, point_at
            if peak - value > drawdown:
                drawdown = peak - value
                drawdown_percent = drawdown / peak * 100
                peak_for_drop, trough_at = peak_at, point_at
        ending = report["equity"]
        fees += report["state"]["fees"]
        daily.append((day, sum(fill["side"] == "BUY" for fill in estimates), len(session_skips),
                      money(ending - cash), money(ending)))
        cash = ending

    summary = table(("India date", "Entries", "Skipped", "Net P&L", "Ending balance"), daily)
    fill_table = table(("Date", "IST", "Symbol", "Side", "Shares", "Est. price", "Fee", "Net exit P&L", "Reason"), fills)
    skips = table(("Reason", "Count"), counts.most_common())
    skipped_details = table(("Date", "Symbol", "Reason"), skipped)
    exclusions = table(("Date", "Unusable candles"), [
        (day, ", ".join(f"{symbol}: {count}" for symbol, count in missing.items()))
        for day, missing in sorted(incomplete.items())
    ])
    entries = sum(day[1] for day in daily)
    result = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Opening-range historical paper replay</title>
<style>
body{{font:16px/1.5 system-ui;color:#e8eff7;background:#101827;margin:0}}
main{{max-width:72rem;margin:auto;padding:2rem 1rem}} h1,h2{{line-height:1.25}}
table{{border-collapse:collapse;width:100%;font-size:.9rem;text-align:left}}
td,th{{padding:.45rem;border-bottom:1px solid #35455f}} th{{color:#abdcc9}}
section,details{{background:#172335;border:1px solid #35455f;border-radius:.6rem;margin:1rem 0;padding:1rem;overflow-x:auto}}
summary{{cursor:pointer}} a{{color:#9ae4cd}}
</style>
<main><h1>Opening-range historical paper replay</h1>
<p>20 complete sessions from {sessions[0][0]} through {sessions[-1][0]} (India dates).
TRIDENT, YESBANK, HCC. Starting virtual cash ₹200 carried forward across sessions.
No orders were submitted.</p>
<section><h2>Result</h2>
<p><strong>{money(cash - STARTING_CASH)} net after costs</strong> · Ending balance {money(cash)}
 · {entries} completed trades · {len(fills)} estimated fills · {len(skipped)} skipped symbol-sessions
 · {money(fees)} modeled fees.</p>
<p>Maximum peak-to-trough drawdown was <strong>{money(drawdown)} ({drawdown_percent:.2f}% of its peak)</strong>
from {escape(peak_for_drop)} to {escape(trough_at)} (IST). It uses the simulated equity curve,
including the estimated liquidation value of any open position.</p></section>
<section><h2>Session results</h2>{summary}</section>
<section><h2>Estimated fills</h2>{fill_table if fills else '<p>No fills.</p>'}</section>
<section><h2>Why entries were skipped</h2>{skips}</section>
<details><summary>Skip details by symbol and date</summary>{skipped_details}</details>
<details><summary>Dates excluded for missing or invalid candles</summary>{exclusions}</details>
<section><h2>Method and holdout</h2>
<p>Source: <a href="https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md">Kotak Neo historical NSE cash-market candles</a>.
Each included date has every one-minute candle from 09:15 through 15:14 IST for all three symbols.
The existing rules use the first 15 minutes, two consecutive breakout closes, and the next candle's
open for any entry attempt, with an entry strictly below ₹25. The modeled stop and target are evaluated
at candle opens. The existing scheduled exit remains 15:10 IST.</p>
<p>Historical candles do not contain bid, ask, or available shares. Estimates use the open as the ask,
a one-paise spread, 100 modeled shares per side, 5 bps adverse slippage, and a 10 bps fee per fill.
Those assumptions are not measured execution. December 4, 2026 and later dates are reserved for holdout tests.
No rules were tuned on this batch.</p></section>
</main></html>"""
    destination = output / "summary.html"
    destination.write_text(result, encoding="utf-8")
    print(f"{sessions[0][0]} to {sessions[-1][0]} | {entries} trades | {len(skipped)} skips | "
          f"net INR {(cash - STARTING_CASH) / 100:.2f} | ending INR {cash / 100:.2f} | max drawdown INR {drawdown / 100:.2f} "
          f"({drawdown_percent:.2f}%)\nReport: {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Directory containing one Kotak candle array per symbol")
    parser.add_argument("--output", type=Path, required=True, help="Fresh output directory")
    parser.add_argument("--coverage-only", action="store_true", help="Audit the candle files without replaying trades")
    args = parser.parse_args()
    if args.coverage_only:
        write_coverage(args.source, args.output)
    else:
        run(args.source, args.output)
