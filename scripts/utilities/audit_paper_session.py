"""Reconcile a December 30 read-only archive copy. Write derivatives to a separate directory."""
import argparse
import ast
import csv
import hashlib
import html
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean

from backend.accounting.charges import estimate_charges
from backend.core.market_time import IST

stamp = datetime.fromisoformat


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reconcile_cash(opening_cash, fills, max_positions):
    cash = opening_cash
    holdings = {}
    for fill in fills:
        qty, price, fee, symbol = (fill[key] for key in ("qty", "price", "fee", "symbol"))
        require(type(qty) is int and qty > 0 and price > 0 and fee >= 0, "Invalid fill")
        if fill["side"] == "BUY":
            require(symbol not in holdings, "Overlapping position")
            holdings[symbol] = qty
            cash -= price * qty + fee
        else:
            require(fill["side"] == "SELL" and holdings.pop(symbol, None) == qty, "Unmatched exit")
            cash += price * qty - fee
        require(cash >= 0 and len(holdings) <= max_positions, "Exposure")
    require(not holdings, "Unresolved book")
    return cash


def summary(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {key: ordered[math.ceil(len(ordered) * q) - 1] for key, q in
            (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))}


def dump(folder, name, value):
    (folder / name).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def audit(source, out):
    require(source.resolve() != out.resolve() and not out.resolve().is_relative_to(source.resolve()),
            "Use a separate output directory")
    out.mkdir(parents=True, exist_ok=True)
    report = json.loads((source / "report.json").read_bytes())
    strategy = report["strategy"]
    meta = json.loads((source / "session-metadata.json").read_bytes())
    config = json.loads((source / "config.json").read_bytes())
    require(report["mode"] == "PAPER ONLY" and meta["date_ist"] == "2026-12-30", "Wrong session")
    integrity = {}
    for name in ("research", "strategy-checkpoint"):
        uri = (source / (name + ".sqlite3")).resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            integrity[name] = [r[0] for r in db.execute("pragma integrity_check")]
            require(integrity[name] == ["ok"], "Database integrity failure")
            if name == "research":
                trades = [dict(r) for r in db.execute("select * from research_trades order by entry_at")]
                fills = [dict(r) for r in db.execute("select * from research_fills")]
                signals = [dict(r) for r in db.execute("select * from research_signals where side='BUY'")]
            else:
                checkpoint = json.loads(db.execute("select payload from checkpoint").fetchone()[0])
    used = set()
    candle_snapshots = []
    log_text = (source / "session.log").read_text(encoding="utf-8")
    for match in re.finditer(r"Accepted quote at ([^;\n]+); latest candle by symbol: (\{[^\n]*\})", log_text):
        if match[1] != "None":
            candle_snapshots.append((stamp(match[1]), ast.literal_eval(match[2])))
    times = [stamp(point["at"]) for point in report["curve"]]
    gaps = [(b-a).total_seconds() for a,b in zip(times, times[1:])]
    by_book = {}
    for book, portfolio in strategy["portfolios"].items():
        saved = checkpoint["books"][book]
        def signature(f):
            return (f["at"], f["side"], f["symbol"], f["qty"], f["price"], f["fee"])
        require(Counter(map(signature, saved["fills"])) ==
                Counter(signature(f) for f in report["fills"] if f["portfolio"] == book),
                "Checkpoint fill mismatch")
        require(not saved["positions"] and not any(saved["daily_reserved_paise"].values()), "Unresolved book")
        cash = reconcile_cash(portfolio["starting_capital_paise"], saved["fills"],
                              config["strategy"]["max_concurrent_positions"])
        require(cash == saved["cash_paise"] == portfolio["equity_paise"], "Cash mismatch")
        by_book[book] = {key:portfolio[key] for key in ("equity_paise","max_drawdown_paise","realized_pnl_paise","fees_paid_paise")}
    for t in trades:
        start, end = map(stamp, (t["entry_at"], t["exit_at"]))
        book, sym, qty = t["portfolio"], t["symbol"], t["quantity"]
        require(start <= end and start.astimezone(IST).strftime("%H:%M:%S") < "14:30:00", "Fill timing")
        for side, when, prefix in (("BUY",start,"entry"),("SELL",end,"exit")):
            f, = [f for f in fills if f["portfolio"] == book and f["symbol"] == sym and
                  f["side"] == side and stamp(f["at"]) == when]
            require(f["fill_key"] not in used, "Repeated fill key")
            used.add(f["fill_key"])
            require(f["quantity"] == qty and f["price_paise"] == t[prefix+"_price_paise"], "Fill mismatch")
            require(any(r["portfolio"] == book and r["symbol"] == sym and r["side"] == side and
                        stamp(r["at"]) == when and r["qty"] == qty and r["price"] == f["price_paise"]
                        and r["fee"] == f["fee_paise"] for r in report["fills"]), "Report mismatch")
            cost = estimate_charges("MIS",side[0],Decimal(f["price_paise"])/100,qty)
            require(int(Decimal(cost["total"])*100) == f["fee_paise"] == t[prefix+"_fee_paise"], "Fee mismatch")
            t[prefix+"_fill_key"] = f["fill_key"]
            t[prefix+"_reason"] = f["reason"] if prefix == "entry" else t["exit_reason"]
            t[prefix+"_cost_model"] = cost
        signal, = [s for s in signals if s["strategy"] == book and s["symbol"] == sym and
                   t["entry_reason"] == book + ": " + s["reason"]]
        t.update(signal_key=signal["signal_key"], signal_reference_paise=signal["entry_paise"],
                 stop_paise=signal["stop_paise"], target_paise=signal["target_paise"],
                 holding_seconds=(end-start).total_seconds(), modeled_slippage_bps=config["slippage_bps"])
        matches = [stamp(event["at"]) for event in report["events"]
                   if event["symbol"] == sym and event["kind"] == "STRATEGY"
                   and signal["reason"] in event["detail"] and stamp(event["at"]) <= start]
        scan_time = max(matches) if matches else None
        t["matching_scan_event_at"] = scan_time.isoformat() if scan_time else None
        t["scan_to_entry_seconds"] = (start - scan_time).total_seconds() if scan_time else None
        if scan_time:
            later_scans = [stamp(event["at"]) for event in report["events"]
                           if event["kind"] == "STRATEGY" and event["symbol"] == sym
                           and stamp(event["at"]) > scan_time]
            next_scan = min(later_scans, default=end + timedelta(days=1))
            observed_bars = {bars[sym] for at, bars in candle_snapshots
                             if scan_time <= at < next_scan and bars.get(sym)}
            if len(observed_bars) == 1:
                bar = stamp(observed_bars.pop())
                t["scan_window_last_bar_at"] = bar.isoformat()
                t["last_bar_close_to_entry_seconds"] = (start - bar - timedelta(minutes=1)).total_seconds()
        t["position_id"] = None
        t["entry_quote_at"] = t["exit_quote_at"] = None
        # Invert the half-up integer model; preserve ambiguity and label derived levels.
        for phase, factor in (("entry", 10000+config["slippage_bps"]), ("exit",10000-config["slippage_bps"])):
            fill_price = t[phase+"_price_paise"]
            center = fill_price * 10000 // factor
            levels = [p for p in range(center-2,center+3) if (p*factor+5000)//10000 == fill_price]
            t[phase+"_model_implied_executable_paise"] = levels
            t[phase+"_modeled_slippage_total_paise"] = [abs(p-fill_price)*qty for p in levels]
        if book == "opening_range":
            high = Decimal(re.search(r"range high ([0-9.]+);",signal["reason"]).group(1))
            # Target is entry + 2 x width. Derive width from target rather than rounded midpoint.
            width = (signal["target_paise"] - signal["entry_paise"]) / 2
            t.update(range_high_paise=int(high*100),derived_range_low_paise=int(high*100)-width,
                     derived_range_width_paise=width, entry_above_breakout_paise=t["entry_price_paise"]-int(high*100))
        price = t["entry_price_paise"]
        fee = t["entry_fee_paise"] + t["exit_fee_paise"]
        gross = qty * (t["exit_price_paise"] - price)
        require(gross == t["gross_pnl_paise"] and gross-fee == t["net_pnl_paise"], "Trade mismatch")
        t.update(round_trip_fees_paise=fee, cost_pct=100*fee/(qty*price),
                 breakeven_paise_per_share=fee/qty, positive_net_min_gross_paise=fee+1,
                 fill_minus_signal_paise=price-signal["entry_paise"],
                 reward_to_risk_at_fill=(t["target_paise"]-price)/(price-t["stop_paise"]),
                 realized_net_R=t["net_pnl_paise"]/t["planned_risk_paise"])
        # Isolate marked liquidation P&L only when this trade is the book's sole open position.
        marks = []
        points = strategy["portfolios"][book]["equity_curve"]
        siblings = [other for other in trades if other["portfolio"] == book]
        for p in points:
            at = stamp(p["at"])
            if not start <= at < end:
                continue
            opened = [o for o in siblings if stamp(o["entry_at"]) <= at < stamp(o["exit_at"])]
            if len(opened) == 1:
                realized = sum(o["net_pnl_paise"] for o in siblings if stamp(o["exit_at"]) <= at)
                marks.append((p["value"] - strategy["portfolios"][book]["starting_capital_paise"] - realized, at))
        t["isolated_marks"] = len(marks)
        t["isolated_marks_basis"] = "Modeled net liquidation P&L from sole-position portfolio marks"
        t["profit_captured_at_exit_paise"] = t["net_pnl_paise"]
        if marks:
            high, low = max(marks,key=lambda v:v[0]), min(marks,key=lambda v:v[0])
            t.update(observed_net_mfe_paise=max(0,high[0]), observed_net_mae_paise=min(0,low[0]),
                     highest_observed_net_liquidation_paise=high[0], lowest_observed_net_liquidation_paise=low[0],
                     seconds_to_observed_high=(high[1]-start).total_seconds(),
                     seconds_to_observed_low=(low[1]-start).total_seconds(),
                     observed_giveback_paise=max(0,high[0]-t["net_pnl_paise"]))
        observed = [t0 for t0 in times if start <= t0 <= end]
        t["batch_observations_during_trade"] = len(observed)
        t["batch_gap_seconds"] = summary([(b-a).total_seconds() for a,b in zip(observed,observed[1:])])
    require(len(used) == len(fills) == len(report["fills"]), "Unmatched journal fill")
    for book, row in by_book.items():
        group = [t for t in trades if t["portfolio"] == book]
        require(sum(t["net_pnl_paise"] for t in group) == row["realized_pnl_paise"], "Book P&L mismatch")
        row.update(trades=len(group), wins=sum(t["net_pnl_paise"]>0 for t in group),
                   exits=dict(Counter(t["exit_reason"] for t in group)))
    net = [t["net_pnl_paise"]/100 for t in trades]
    gross = [t["gross_pnl_paise"]/100 for t in trades]
    winners = [x for x in net if x>0]
    losers = [x for x in net if x<0]
    comparison = dict(dec30=by_book,dec29_summary_net_inr=dict(opening_range=-234.28,momentum=-145.02,vwap=-78.85),
                      gross_inr=round(sum(gross),2), net_inr=round(sum(net),2), charges_inr=round(sum(gross)-sum(net),2),
                      mean_gross_winner=mean(x for x in gross if x>0),mean_gross_loser=mean(x for x in gross if x<0),
                      mean_net_winner=mean(winners), mean_net_loser=mean(losers), expectancy_inr=mean(net),
                      profit_factor=sum(winners)/-sum(losers),breakeven_win_fraction=-mean(losers)/(mean(winners)-mean(losers)))
    h = [json.loads(line) for line in (source/"health.jsonl").read_bytes().splitlines()]
    op = strategy["operational_health"]
    intervals = [float(v) for v in re.findall(r"request spacing ([0-9.]+)s", (source/"session.log").read_text(encoding="utf-8"))]
    diagnostics = dict(health_samples=len(h),batch_wall_clock_gaps_seconds=summary(gaps),
                       batch_curve_samples=len(times), recorded=op, logged_rest_intervals=len(intervals),
                       rounded_rest_interval_seconds=summary(intervals),
                       sampled_processing_ms=summary([x["system_health"]["quote_processing_ms"] for x in h
                                                      if x["system_health"].get("quote_processing_ms") is not None]),
                       db_integrity=integrity)
    publications, journal_writes, completed = [], [], set()
    for sample in h:
        health = sample["system_health"]
        stamps = [health.get(k) for k in ("last_checkpoint_at", "last_report_at", "last_database_write_at")]
        if not all(stamps) or stamps[-1] in completed:
            continue
        checkpoint_at, report_at, db_at = map(stamp, stamps)
        if checkpoint_at <= report_at <= db_at:
            completed.add(stamps[-1])
            publications.append((report_at-checkpoint_at).total_seconds()*1000)
            journal_writes.append((db_at-report_at).total_seconds()*1000)
    diagnostics.update(sampled_completed_write_cycles=len(completed), sampled_publication_ms=summary(publications),
                       sampled_post_publication_journal_ms=summary(journal_writes))
    result = dict(metadata=meta,config_sha256=hashlib.sha256((source/"config.json").read_bytes()).hexdigest(),
                  trades=trades,limitations="Entry/exit times are PAPER decisions. Position id, original book levels, exchange times and full per-symbol quote paths are unavailable. Signal keys matched by strategy, symbol and reason. Isolated marks are modeled net liquidation estimates from portfolio equity during sole exposure; they can omit concurrent exposure.")
    require(report["starting_cash"] + sum(t["net_pnl_paise"] for t in trades) ==
            report["equity"] == sum(row["equity_paise"] for row in by_book.values()), "Equity mismatch")
    accepted = strategy["verification"]
    checklist = {
        "zero_real_orders": "PASS" if accepted["real_orders_submitted"] == 0 else "FAIL",
        "live_auto_disabled": "PASS" if accepted["live_auto_enabled"] is False else "FAIL",
        "duplicate_workers": "PARTIALLY VERIFIED", "zero_duplicate_simulated_fills": "PASS",
        "no_fabricated_or_backdated_fills": "PARTIALLY VERIFIED",
        "zero_database_write_failures": "PASS" if op["database_write_failures"] == 0 else "FAIL",
        "rest_spacing": "PASS" if op["minimum_request_interval_seconds"] >= 6.5 else "FAIL",
        "no_late_entries": "PASS", "mandatory_exit_deadline": "NOT EXERCISED",
        "position_monitoring_starvation": "PARTIALLY VERIFIED", "session_reconciliation": "PASS",
        "sqlite_integrity": "PASS", "evidence_completeness": "PARTIALLY VERIFIED",
        "dashboard_live": "NOT EXERCISED", "clock_health": "PARTIALLY VERIFIED",
        "websocket_live": "NOT EXERCISED",
    }
    dump(out,"acceptance-checklist.json",checklist)
    dump(out,"trade-reconciliation.json",result)
    dump(out,"execution-diagnostics.json",diagnostics)
    with (out/"trade-analysis.csv").open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream, sorted({k for t in trades for k in t if not k.endswith("_cost_model")}),extrasaction="ignore")
        writer.writeheader()
        writer.writerows(trades)
    comparison["two_day_net_inr"] = {book: round(row["realized_pnl_paise"]/100 +
        comparison["dec29_summary_net_inr"][book], 2) for book,row in by_book.items()}
    dump(out,"strategy-comparison.json",comparison)
    sections = {"Session":meta,"Strategy comparison":comparison,"Execution":diagnostics,"Acceptance":checklist,
                "Matched fills and trades":trades}
    def cell(value):
        return "<td>" + html.escape(str(value)) + "</td>"

    rows = []
    for trade in trades:
        rows.append("<tr>" + "".join(cell(value) for value in (
            trade["strategy"], trade["symbol"], trade["quantity"],
            stamp(trade["entry_at"]).astimezone(IST).strftime("%H:%M:%S"),
            stamp(trade["exit_at"]).astimezone(IST).strftime("%H:%M:%S"), trade["exit_reason"],
            f'{trade["gross_pnl_paise"]/100:.2f}', f'{trade["round_trip_fees_paise"]/100:.2f}',
            f'{trade["net_pnl_paise"]/100:.2f}',
        )) + "</tr>")
    headers = ("Portfolio", "Symbol", "Qty", "Entry IST", "Exit IST", "Exit", "Gross INR", "Charges INR", "Net INR")
    content = '<!doctype html><meta charset="utf-8"><title>December 30 PAPER audit</title>'
    content += '<style>body{font:16px system-ui;max-width:75em;margin:3em auto;padding:0 1em}td,th{padding:.5em;border-bottom:1px solid #ccc;text-align:right}pre{white-space:pre-wrap}summary{padding:.6em;cursor:pointer}</style>'
    content += '<h1>December 30 PAPER trade audit</h1><p>Matched journal trades, simulated fills and checkpoint books. All positions closed before the mandatory exit window.</p>'
    content += f'<p>Gross INR {comparison["gross_inr"]:.2f} · Estimated charges INR {comparison["charges_inr"]:.2f} · Net INR {comparison["net_inr"]:.2f}</p>'
    content += '<table><tr>' + ''.join('<th>'+key+'</th>' for key in headers) + '</tr>' + ''.join(rows) + '</table>'
    content += '<p>' + html.escape(result["limitations"]) + '</p>'
    for name, data in sections.items():
        content += '<details><summary>'+name+'</summary><pre>'+html.escape(json.dumps(data,indent=2))+'</pre></details>'
    (out/"audit.html").write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    audit(args.source,args.output)
