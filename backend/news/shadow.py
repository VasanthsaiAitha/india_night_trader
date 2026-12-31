"""Post-session comparison of recorded ORB fills. No execution or network dependencies."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import sqrt
from sqlite3 import Error as SQLiteError

from backend.core.market_time import IST
from backend.news.research import ResearchService, normalize_symbol


def classify_context(events, symbol, at, hours, materiality):
    eligible = []
    stale = False
    seen = set()
    for event in events:
        identity = event["event_id"]
        if (identity in seen or event.get("review_required") or event.get("is_duplicate")
                or event.get("published_at_inferred") or event.get("published_at_clamped")):
            continue
        if not any(normalize_symbol(m["symbol"]) == normalize_symbol(symbol) and not m.get("review_required")
                   for m in event.get("matches", event.get("symbols", []))):
            continue
        publication = datetime.fromisoformat(event["published_at"])
        if publication > at or datetime.fromisoformat(event["first_observed_at"]) > at:
            continue
        seen.add(identity)
        if at - publication > timedelta(hours=hours):
            stale = True
            continue
        eligible.append(event)
    polarity = {event["sentiment"] for event in eligible}
    if "mixed" in polarity or {"positive", "negative"} <= polarity:
        return "conflicting", eligible
    if any(event["sentiment"] == "negative" and event["materiality"] >= materiality for event in eligible):
        return "negative_material", eligible
    return ("positive" if "positive" in polarity else "negative_nonmaterial" if "negative" in polarity
            else "neutral" if eligible else "stale" if stale else "missing"), eligible


def metrics(rows):
    gains = [row["net_paise"] for row in rows]
    equity = peak = drawdown = 0
    for row in sorted(rows, key=lambda row: row["exit_at"]):
        equity += row["net_paise"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    wins = sum(value > 0 for value in gains)
    losses = sum(value < 0 for value in gains)
    total = len(gains)
    interval = None
    if total:
        z = 1.96
        rate = wins / total
        center = (rate + z*z/(2*total))/(1+z*z/total)
        width = z*sqrt(rate*(1-rate)/total + z*z/(4*total*total))/(1+z*z/total)
        interval = [max(0, center-width), min(1, center+width)]
    return dict(executed=total, wins=wins, losses=losses, win_rate_interval_95=interval,
                breakeven=total-wins-losses,
                net_paise=sum(gains), gross_paise=sum(row["gross_paise"] for row in rows),
                charges_paise=sum(row["charges_paise"] for row in rows),
                realized_drawdown_paise=drawdown, expectancy_paise=sum(gains)/total if total else None,
                profit_factor=sum(v for v in gains if v > 0)/-sum(v for v in gains if v < 0) if losses else None)


def evaluate(reports, journal, *, hours=24, materiality=0.65, skip_negative=True):
    if not 0 < hours <= 720 or not 0 <= materiality <= 1:
        raise ValueError("Invalid research thresholds")
    research = ResearchService(journal)
    rows, days = [], set()
    for report in reports:
        strategy = report["strategy"]
        portfolios = strategy.get("portfolios", {})
        book = portfolios.get("opening_range")
        if strategy.get("strategies") == ["opening_range"] and strategy.get("evaluation_mode") == "shared":
            book = portfolios.get("shared")
        if (report["mode"] != "PAPER ONLY" or book is None
                or book["starting_capital_paise"] != 20_000 or book["open_positions"]
                or strategy["operational_health"]["completion_status"] != "complete"):
            raise ValueError("Expected a completed, flat INR 200 PAPER ORB book")
        day = strategy["session_date"]
        if day in days:
            raise ValueError("Only one baseline per trading date")
        days.add(day)
        for trade in book["closed_trades"]:
            if trade["strategy"] != "opening_range":
                raise ValueError("Expected ORB fills")
            at = datetime.fromisoformat(trade["entry_at"])
            if at.tzinfo is None or at.astimezone(IST).date().isoformat() != day:
                raise ValueError("Expected an aware entry timestamp on the session date")
            symbol = trade["symbol"]
            try:
                payload = research.events(as_of=at.isoformat(), symbol=symbol, limit=200)
                context, relevant = classify_context(payload["events"], symbol, at, hours, materiality)
                if payload["total_matching"] > len(payload["events"]):
                    context = "coverage_limited"
            except (OSError, ValueError, SQLiteError):
                context, relevant = "unavailable", []
            rows.append(dict(day=day, symbol=symbol, entry_at=at.isoformat(),
                             exit_at=datetime.fromisoformat(trade["exit_at"]).astimezone(IST).isoformat(),
                             gross_paise=trade["gross_pnl_paise"], net_paise=trade["net_pnl_paise"],
                             charges_paise=trade["entry_fee_paise"]+trade["exit_fee_paise"],
                             news=context, skipped=bool(skip_negative and context == "negative_material"),
                             headlines=[{k: e.get(k) for k in ("title", "event_id", "sentiment", "category",
                                         "published_at", "materiality")} for e in relevant[:10]]))
    def comparison(sample):
        baseline = metrics(sample)
        shadow = metrics([row for row in sample if not row["skipped"]])
        skipped = [row["net_paise"] for row in sample if row["skipped"]]
        return dict(paired_entries=len(sample), total_technical_signals=None,
                    baseline=baseline, shadow=shadow, skipped=len(skipped),
                    losses_avoided_paise=-sum(v for v in skipped if v < 0),
                    profits_missed_paise=sum(v for v in skipped if v > 0),
                    delta_paise=shadow["net_paise"]-baseline["net_paise"],
                    coverage=dict(Counter(row["news"] for row in sample)))
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["day"]].append(row)
    daily = {}
    for day in sorted(days):
        day_result = comparison(grouped[day])
        for book in ("baseline", "shadow"):
            day_result[book]["ending_equity_paise"] = 20_000 + day_result[book]["net_paise"]
        daily[day] = day_result
    return dict(daily=daily, cumulative=comparison(rows),
                entries=rows, budget_per_book_paise=20_000,
                method="Paired completed baseline fills; no freed-capital replacement trades or intratrade marks.",
                configuration=dict(hours=hours, materiality=materiality, skip_negative=skip_negative))
