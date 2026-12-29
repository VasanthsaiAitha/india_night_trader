"""Automated point-in-time-safe news reports (HTML, Markdown and JSON).

Reports are generated only from stored news records visible at ``as_of``.
Historical report generation reconstructs events using the stored correction
history and never contacts providers. All report content is derived from
sanitized plain text; HTML output escapes every dynamic value and includes no
scripts. Reports are research context only.
"""

from __future__ import annotations

import html
import secrets
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Mapping
from urllib.parse import quote

from backend.core.market_time import IST, UTC
from backend.news import RULESET_VERSION, SCORE_METHOD
from backend.news.formatting import DISCLOSURES, LOOK_AHEAD_GUARD, format_event
from backend.news.research import reconstruct_event_at
from backend.news.scoring import (
    aggregate_events_for_symbol,
    aggregate_market,
    event_effective_time,
    event_visible_at,
)
from backend.news.text import clean_label, iso_utc, parse_aware_timestamp

REPORT_TYPES = ("premarket", "intraday", "eod")
REPORT_LABELS = {
    "premarket": "Pre-market news briefing",
    "intraday": "Intraday news summary",
    "eod": "End-of-day news report",
}
MAX_TOP_EVENTS = 20
MAX_REPORT_SYMBOLS = 20
MAX_MARKDOWN_ROWS = 20


def _parse_hhmm(value: str) -> time:
    text = str(value or "").strip()
    try:
        hour_text, minute_text = text.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
        return time(hour=hour, minute=minute)
    except Exception:
        raise ValueError("Time must use 24-hour HH:MM format.") from None


def _visible_reconstructed_events(
    journal,
    *,
    as_of_iso: str,
    reference: datetime,
    window_start: datetime,
) -> list[dict[str, Any]]:
    candidates = journal.research_events(as_of=as_of_iso, include_duplicates=False)
    selected: list[dict[str, Any]] = []
    for raw_event in candidates:
        event, applied = reconstruct_event_at(raw_event, as_of_iso)
        if event.get("is_duplicate"):
            continue
        if not event_visible_at(event, reference):
            continue
        effective = event_effective_time(event)
        if effective < window_start or effective > reference:
            continue
        event["_corrections_applied"] = applied
        event["_effective_dt"] = effective
        selected.append(event)
    selected.sort(key=lambda item: (-item["_effective_dt"].timestamp(), str(item.get("event_id") or "")))
    return selected


def _compact_aggregate(aggregate: Mapping[str, Any], *, contributions_limit: int = 10) -> dict[str, Any]:
    output = dict(aggregate)
    contributions = list(aggregate.get("contributions") or [])
    output["contributions_total"] = len(contributions)
    output["contributions"] = contributions[:contributions_limit]
    output["contributions_truncated"] = len(contributions) > len(output["contributions"])
    return output


def _md(value: Any) -> str:
    text = " ".join(str(value if value is not None else "").split())
    text = html.escape(text, quote=False)
    return text.translate(str.maketrans({char: "\\" + char for char in "\\|`[]*_~!"}))


def _safe_url(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("http://") or text.startswith("https://"):
        return text
    return ""


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def _format_report_event(event: Mapping[str, Any], *, as_of: datetime, as_of_iso: str) -> dict[str, Any]:
    corrected = int(event.get("_corrections_applied") or 0)
    clean_event = {
        key: value
        for key, value in event.items()
        if not key.startswith("_") and key != "future_corrections"
    }
    formatted = format_event(
        clean_event,
        as_of=as_of,
        matches=event.get("matches") or [],
        research=True,
        corrections_applied=corrected,
    )
    # Keep the report snapshot explicit even for current-time reports.
    formatted["report_as_of"] = as_of_iso
    formatted["impact_score"] = float((formatted.get("scores") or {}).get("event", {}).get("impact_score") or 0.0)
    formatted["signed_score"] = float((formatted.get("scores") or {}).get("event", {}).get("signed_score") or 0.0)
    return formatted


def _build_payload(
    journal,
    *,
    report_type: str,
    reference: datetime,
    generated_at: datetime,
    trigger: str,
    window_hours: float | None = None,
    market_open_time: str = "09:15",
) -> dict[str, Any]:
    as_of_iso = iso_utc(reference)
    session_date = reference.astimezone(IST).date().isoformat()
    open_time = _parse_hhmm(market_open_time)
    session_open = datetime.combine(
        reference.astimezone(IST).date(), open_time, tzinfo=IST
    ).astimezone(UTC)
    if window_hours is not None:
        window = float(window_hours)
        if not (1.0 <= window <= 720.0):
            raise ValueError("window_hours must be between 1 and 720.")
    elif report_type == "premarket":
        window = 24.0
    elif report_type == "intraday":
        if reference >= session_open:
            window = max(1.0, (reference - session_open).total_seconds() / 3600.0)
        else:
            window = 1.0
    else:  # eod
        if reference >= session_open:
            window = max(1.0, (reference - session_open).total_seconds() / 3600.0)
        else:
            window = 24.0
    window_start = reference - timedelta(hours=window)
    raw_events = _visible_reconstructed_events(
        journal,
        as_of_iso=as_of_iso,
        reference=reference,
        window_start=window_start,
    )
    formatted_events = [
        _format_report_event(event, as_of=reference, as_of_iso=as_of_iso)
        for event in raw_events
    ]
    formatted_events.sort(
        key=lambda item: (
            -abs(float(item.get("signed_score") or 0.0)),
            -float(item.get("materiality") or 0.0),
            str(item.get("event_id") or ""),
        )
    )
    top_events = formatted_events[:MAX_TOP_EVENTS]
    metrics_events = [
        {key: value for key, value in event.items() if key != "future_corrections"}
        for event in raw_events
    ]
    market = aggregate_market(metrics_events, as_of=reference, window_hours=window)
    by_sentiment: dict[str, int] = {}
    by_category: dict[str, int] = {}
    for event in metrics_events:
        sentiment = str(event.get("sentiment") or "neutral")
        category = str(event.get("category") or "general")
        by_sentiment[sentiment] = by_sentiment.get(sentiment, 0) + 1
        by_category[category] = by_category.get(category, 0) + 1
    symbols_seen = sorted({
        str(match.get("symbol") or "")
        for event in metrics_events
        for match in event.get("matches") or []
        if match.get("symbol")
    })
    symbol_aggregates = [
        aggregate_events_for_symbol(metrics_events, symbol, as_of=reference, window_hours=window)
        for symbol in symbols_seen
    ]
    symbol_aggregates.sort(
        key=lambda item: (-abs(float(item.get("net_signed_score") or 0.0)), -int(item.get("event_count") or 0), item["symbol"])
    )
    symbols = [
        {
            "symbol": item["symbol"],
            "event_count": item["event_count"],
            "positive_event_count": item["positive_event_count"],
            "negative_event_count": item["negative_event_count"],
            "neutral_event_count": item["neutral_event_count"],
            "conflict_detected": item["conflict_detected"],
            "net_signed_score": item["net_signed_score"],
            "gross_impact_score": item["gross_impact_score"],
            "heuristic_confidence": item["heuristic_confidence"],
            "latest_event_at": item.get("latest_event_at"),
            "categories": item.get("categories") or {},
        }
        for item in symbol_aggregates[:MAX_REPORT_SYMBOLS]
    ]
    conflicts = [
        {
            "symbol": item["symbol"],
            "net_signed_score": item["net_signed_score"],
            "positive_event_count": item["positive_event_count"],
            "negative_event_count": item["negative_event_count"],
            "conflicting_event_ids": item.get("conflicting_event_ids") or [],
        }
        for item in symbol_aggregates
        if item.get("conflict_detected")
    ]
    source_counts: dict[str, dict[str, Any]] = {}
    for event in raw_events:
        provider_id = str(event.get("provider_id") or "unknown")
        source = source_counts.setdefault(
            provider_id,
            {
                "provider_id": provider_id,
                "source_name": str(event.get("source_name") or "Unknown source"),
                "event_count": 0,
                "attribution": str((event.get("source_meta") or {}).get("attribution") or event.get("source_name") or ""),
                "terms_url": str((event.get("source_meta") or {}).get("terms_url") or ""),
            },
        )
        source["event_count"] += 1
    sources = sorted(source_counts.values(), key=lambda item: (-item["event_count"], item["provider_id"]))
    for source in sources:
        url = _safe_url(source.get("terms_url"))
        source["terms_url"] = url or None
    title = f"{REPORT_LABELS[report_type]} — {session_date}"
    total = len(metrics_events)
    positive = by_sentiment.get("positive", 0)
    negative = by_sentiment.get("negative", 0)
    neutral = by_sentiment.get("neutral", 0)
    mixed = by_sentiment.get("mixed", 0)
    matched_symbols = len(symbols_seen)
    payload: dict[str, Any] = {
        "report_type": report_type,
        "title": title,
        "session_date": session_date,
        "generated_at": iso_utc(generated_at),
        "as_of": as_of_iso,
        "trigger": clean_label(trigger, max_length=40, fallback="manual"),
        "window_start": iso_utc(window_start),
        "window_end": as_of_iso,
        "window_hours": round(window, 4),
        "market_open_time_ist": f"{open_time.hour:02d}:{open_time.minute:02d}",
        "look_ahead_safe": True,
        "is_current_snapshot": False,
        "read_only_source": True,
        "triggers_provider_requests": False,
        "ruleset": RULESET_VERSION,
        "score_method": SCORE_METHOD,
        "calibrated_probability": False,
        "counts": {
            "events": total,
            "symbol_matched_events": sum(1 for event in raw_events if event.get("matches")),
            "symbols_matched": matched_symbols,
            "by_sentiment": dict(sorted(by_sentiment.items())),
            "by_category": dict(sorted(by_category.items())),
            "positive": positive,
            "negative": negative,
            "neutral": neutral,
            "mixed": mixed,
        },
        "market": _compact_aggregate(market, contributions_limit=10),
        "symbols": symbols,
        "total_symbols": len(symbol_aggregates),
        "conflicts": conflicts,
        "top_events": top_events,
        "sources": sources,
        "disclosures": list(DISCLOSURES),
        "look_ahead_guard": LOOK_AHEAD_GUARD,
        "integration": "research_context_only_not_connected_to_strategy_or_execution",
    }
    return payload


def _markdown_report(payload: Mapping[str, Any]) -> str:
    counts = payload.get("counts") or {}
    market = payload.get("market") or {}
    lines: list[str] = [
        f"# {_md(payload['title'])}",
        "",
        f"- Session date: {payload['session_date']}",
        f"- Generated at: {payload['generated_at']}",
        f"- Point-in-time as of: {payload['as_of']}",
        f"- Window: {payload['window_start']} to {payload['window_end']} ({payload['window_hours']}h)",
        f"- Trigger: {payload['trigger']}",
        f"- Ruleset / score method: {payload['ruleset']} / {payload['score_method']}",
        "- Calibrated probability: false (deterministic heuristics only)",
        "",
        "## Executive summary",
        "",
        f"{counts.get('events', 0)} primary news event(s) were visible in the window; "
        f"{counts.get('positive', 0)} positive, {counts.get('negative', 0)} negative, "
        f"{counts.get('neutral', 0)} neutral and {counts.get('mixed', 0)} mixed. "
        f"{counts.get('symbols_matched', 0)} NSE symbol(s) were matched. "
        f"Market heuristic net signed score: {_fmt(market.get('net_signed_score'))}; "
        f"market conflict: {'detected' if market.get('conflict_detected') else 'none'}.",
        "",
        "## Key developments",
        "",
    ]
    events = payload.get("top_events") or []
    if not events:
        lines.append("No visible primary events matched the report window.")
    else:
        lines.extend([
            "| Published (IST) | Source | Headline | Category | Sentiment | Materiality | Impact | Symbols |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for event in events:
            symbols = ", ".join(
                str(item.get("symbol")) for item in event.get("symbols") or [] if item.get("symbol")
            ) or "—"
            headline = _md(event.get("title"))
            url = _safe_url(event.get("url"))
            if url:
                destination = quote(url, safe=":/?#@!$&'*+,;=%-._~")
                headline = f"[{headline}]({destination})"
            published = str(event.get("published_at_ist") or event.get("published_at") or "")
            lines.append(
                f"| {_md(published)} | {_md(event.get('source_name'))} | {headline} | "
                f"{_md(event.get('category'))} | {_md(event.get('sentiment'))} | "
                f"{_fmt(event.get('materiality'))} | {_fmt(event.get('impact_score'))} | {_md(symbols)} |"
            )
    lines.extend(["", "## Symbol news summary", ""])
    symbols = payload.get("symbols") or []
    if not symbols:
        lines.append("No symbol-matched visible events in the window.")
    else:
        lines.extend([
            "| Symbol | Events | Positive | Negative | Conflict | Net signed score | Gross impact | Confidence |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for item in symbols[:MAX_MARKDOWN_ROWS]:
            lines.append(
                f"| {_md(item['symbol'])} | {item['event_count']} | {item['positive_event_count']} | "
                f"{item['negative_event_count']} | {'yes' if item['conflict_detected'] else 'no'} | "
                f"{_fmt(item['net_signed_score'])} | {_fmt(item['gross_impact_score'])} | "
                f"{_fmt(item['heuristic_confidence'], 4)} |"
            )
    lines.extend(["", "## Risk and conflict flags", ""])
    conflicts = payload.get("conflicts") or []
    if conflicts:
        for item in conflicts:
            lines.append(
                f"- **{_md(item['symbol'])}**: {item['positive_event_count']} positive / "
                f"{item['negative_event_count']} negative, net {_fmt(item['net_signed_score'])} "
                f"(conflict dampening 0.5x)."
            )
    else:
        lines.append("No symbol conflict flags were detected in this window.")
    lines.extend(["", "## Category breakdown", ""])
    categories = counts.get("by_category") or {}
    if categories:
        for category, count in sorted(categories.items()):
            lines.append(f"- {_md(category)}: {count}")
    else:
        lines.append("No categorised events.")
    lines.extend(["", "## Sources", ""])
    sources = payload.get("sources") or []
    if sources:
        for source in sources:
            terms = source.get("terms_url")
            link = f" ([terms]({terms}))" if terms else ""
            lines.append(
                f"- {_md(source.get('source_name'))} ({_md(source.get('provider_id'))}): "
                f"{source.get('event_count', 0)} event(s), attribution: {_md(source.get('attribution'))}{link}"
            )
    else:
        lines.append("No source rows in this report.")
    lines.extend(["", "## Disclosures", ""])
    for line in payload.get("disclosures") or []:
        lines.append(f"- {_md(line)}")
    lines.append("")
    lines.append(f"Point-in-time guard: {_md(payload.get('look_ahead_guard'))}")
    return "\n".join(lines) + "\n"


def _html_report(payload: Mapping[str, Any]) -> str:
    esc = html.escape
    counts = payload.get("counts") or {}
    market = payload.get("market") or {}
    parts: list[str] = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(str(payload['title']))}</title>",
        "<style>",
        "body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:24px;line-height:1.45;color:#e6edf7;background:#0d1626;}",
        "h1,h2{color:#a6c3f0;}table{border-collapse:collapse;width:100%;margin:12px 0;}",
        "th,td{border:1px solid #2b3e5c;padding:6px 8px;text-align:left;vertical-align:top;}",
        "th{background:#16233a;}a{color:#8cc8ff;}.muted{color:#a9bdd4;font-size:.9rem;}",
        ".warn{color:#ffc6a1;}code{font-size:.85rem;}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{esc(str(payload['title']))}</h1>",
        '<p class="muted">',
        f"Session date: {esc(str(payload['session_date']))} · Generated: {esc(str(payload['generated_at']))} · "
        f"As of: {esc(str(payload['as_of']))} · Window: {esc(str(payload['window_start']))} to "
        f"{esc(str(payload['window_end']))} ({esc(str(payload['window_hours']))}h) · Trigger: {esc(str(payload['trigger']))}",
        "</p>",
        f"<p class=\"muted\">Ruleset {esc(str(payload['ruleset']))} · Score method {esc(str(payload['score_method']))} · "
        "Calibrated probability: false (deterministic heuristics only)</p>",
        "<h2>Executive summary</h2>",
        f"<p>{esc(str(counts.get('events', 0)))} primary news event(s) visible; "
        f"{esc(str(counts.get('positive', 0)))} positive, {esc(str(counts.get('negative', 0)))} negative, "
        f"{esc(str(counts.get('neutral', 0)))} neutral and {esc(str(counts.get('mixed', 0)))} mixed; "
        f"{esc(str(counts.get('symbols_matched', 0)))} NSE symbol(s) matched. "
        f"Market heuristic net signed score: {esc(_fmt(market.get('net_signed_score')))}; "
        f"market conflict: {'detected' if market.get('conflict_detected') else 'none'}.</p>",
        "<h2>Key developments</h2>",
    ]
    events = payload.get("top_events") or []
    if not events:
        parts.append("<p>No visible primary events matched the report window.</p>")
    else:
        parts.append(
            "<table><thead><tr><th>Published (IST)</th><th>Source</th><th>Headline</th>"
            "<th>Category</th><th>Sentiment</th><th>Materiality</th><th>Impact</th><th>Symbols</th></tr></thead><tbody>"
        )
        for event in events:
            symbols = ", ".join(
                str(item.get("symbol")) for item in event.get("symbols") or [] if item.get("symbol")
            ) or "—"
            title = esc(str(event.get("title") or ""))
            url = _safe_url(event.get("url"))
            if url:
                title_html = f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{title}</a>'
            else:
                title_html = title
            parts.append(
                "<tr>"
                f"<td>{esc(str(event.get('published_at_ist') or event.get('published_at') or ''))}</td>"
                f"<td>{esc(str(event.get('source_name') or ''))}</td>"
                f"<td>{title_html}</td>"
                f"<td>{esc(str(event.get('category') or ''))}</td>"
                f"<td>{esc(str(event.get('sentiment') or ''))}</td>"
                f"<td>{esc(_fmt(event.get('materiality')))}</td>"
                f"<td>{esc(_fmt(event.get('impact_score')))}</td>"
                f"<td>{esc(symbols)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")
    parts.append("<h2>Symbol news summary</h2>")
    symbols = payload.get("symbols") or []
    if not symbols:
        parts.append("<p>No symbol-matched visible events in the window.</p>")
    else:
        parts.append(
            "<table><thead><tr><th>Symbol</th><th>Events</th><th>Positive</th><th>Negative</th>"
            "<th>Conflict</th><th>Net signed score</th><th>Gross impact</th><th>Confidence</th></tr></thead><tbody>"
        )
        for item in symbols[:MAX_MARKDOWN_ROWS]:
            parts.append(
                "<tr>"
                f"<td><strong>{esc(str(item['symbol']))}</strong></td>"
                f"<td>{esc(str(item['event_count']))}</td>"
                f"<td>{esc(str(item['positive_event_count']))}</td>"
                f"<td>{esc(str(item['negative_event_count']))}</td>"
                f"<td>{'yes' if item['conflict_detected'] else 'no'}</td>"
                f"<td>{esc(_fmt(item['net_signed_score']))}</td>"
                f"<td>{esc(_fmt(item['gross_impact_score']))}</td>"
                f"<td>{esc(_fmt(item['heuristic_confidence'], 4))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")
    parts.append("<h2>Risk and conflict flags</h2>")
    conflicts = payload.get("conflicts") or []
    if conflicts:
        parts.append("<ul>")
        for item in conflicts:
            parts.append(
                f"<li><strong>{esc(str(item['symbol']))}</strong>: {esc(str(item['positive_event_count']))} positive / "
                f"{esc(str(item['negative_event_count']))} negative, net {esc(_fmt(item['net_signed_score']))} "
                "(conflict dampening 0.5x).</li>"
            )
        parts.append("</ul>")
    else:
        parts.append("<p>No symbol conflict flags were detected in this window.</p>")
    parts.append("<h2>Category breakdown</h2>")
    categories = counts.get("by_category") or {}
    if categories:
        parts.append("<ul>")
        for category, count in sorted(categories.items()):
            parts.append(f"<li>{esc(str(category))}: {esc(str(count))}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p>No categorised events.</p>")
    parts.append("<h2>Sources</h2>")
    sources = payload.get("sources") or []
    if sources:
        parts.append("<ul>")
        for source in sources:
            terms = source.get("terms_url")
            terms_html = ""
            if terms:
                terms_html = f' (<a href="{esc(str(terms))}" target="_blank" rel="noopener noreferrer">terms</a>)'
            parts.append(
                f"<li>{esc(str(source.get('source_name')))} (<code>{esc(str(source.get('provider_id')))}</code>): "
                f"{esc(str(source.get('event_count', 0)))} event(s), attribution: "
                f"{esc(str(source.get('attribution')))} {terms_html}</li>"
            )
        parts.append("</ul>")
    else:
        parts.append("<p>No source rows in this report.</p>")
    parts.append("<h2>Disclosures</h2><ul>")
    for line in payload.get("disclosures") or []:
        parts.append(f"<li>{esc(str(line))}</li>")
    parts.append("</ul>")
    parts.append(f'<p class="muted">Point-in-time guard: {esc(str(payload.get("look_ahead_guard") or ""))}</p>')
    parts.extend(["</body>", "</html>"])
    return "\n".join(parts) + "\n"


class ReportService:
    """Generate, store and list automated point-in-time-safe news reports."""

    def __init__(self, journal, *, now_fn: Callable[[], datetime] | None = None) -> None:
        self.journal = journal
        self._now = now_fn or (lambda: datetime.now(UTC))

    def _reference_now(self) -> datetime:
        value = self._now()
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    def generate(
        self,
        report_type: str,
        *,
        as_of: datetime | str | None = None,
        trigger: str = "manual",
        window_hours: float | None = None,
        market_open_time: str = "09:15",
        persist: bool = True,
    ) -> dict[str, Any]:
        normalized_type = str(report_type or "").strip().lower()
        if normalized_type not in REPORT_TYPES:
            raise ValueError(f"report_type must be one of: {', '.join(REPORT_TYPES)}.")
        now = self._reference_now()
        if as_of is None:
            reference = now
        elif isinstance(as_of, str):
            reference = parse_aware_timestamp(as_of, field_name="as_of")
        elif isinstance(as_of, datetime):
            reference = as_of.replace(tzinfo=UTC) if as_of.tzinfo is None else as_of.astimezone(UTC)
        else:
            raise ValueError("as_of must be an ISO-8601 timestamp with a UTC offset.")
        if reference > now:
            raise ValueError("as_of cannot be later than the report generation time.")
        payload = _build_payload(
            self.journal,
            report_type=normalized_type,
            reference=reference,
            generated_at=now,
            trigger=trigger,
            window_hours=window_hours,
            market_open_time=market_open_time,
        )
        markdown = _markdown_report(payload)
        html_body = _html_report(payload)
        record = {
            "report_id": "nrp_" + secrets.token_hex(12),
            "report_type": normalized_type,
            "session_date": payload["session_date"],
            "generated_at": payload["generated_at"],
            "as_of": payload["as_of"],
            "trigger": payload["trigger"],
            "title": payload["title"],
            "symbols": [item["symbol"] for item in payload.get("symbols") or []],
            "payload": payload,
            "markdown": markdown,
            "html": html_body,
            "created_at": iso_utc(now),
        }
        if persist:
            return self.journal.save_report(record)
        record["persisted"] = False
        return record

    def list_reports(
        self,
        *,
        report_type: str | None = None,
        session_date: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        normalized_type = None
        if report_type is not None and str(report_type).strip():
            normalized_type = str(report_type).strip().lower()
            if normalized_type not in REPORT_TYPES:
                raise ValueError(f"report_type must be one of: {', '.join(REPORT_TYPES)}.")
        normalized_date = None
        if session_date is not None and str(session_date).strip():
            normalized_date = str(session_date).strip()
            try:
                parsed_date = date.fromisoformat(normalized_date)
            except ValueError:
                raise ValueError("session_date must be an ISO date such as 2026-12-29.") from None
            if parsed_date.isoformat() != normalized_date:
                raise ValueError("session_date must be an ISO date such as 2026-12-29.")
        bounded = max(1, min(int(limit), 100))
        reports = self.journal.list_reports(
            report_type=normalized_type,
            session_date=normalized_date,
            limit=bounded,
        )
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "triggers_provider_requests": False,
            "report_types": list(REPORT_TYPES),
            "filters": {
                "report_type": normalized_type,
                "session_date": normalized_date,
                "limit": bounded,
            },
            "count": len(reports),
            "reports": reports,
        }

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        cleaned = clean_label(report_id, max_length=80)
        if not cleaned:
            raise ValueError("report_id is required.")
        report = self.journal.get_report(cleaned)
        if report is None:
            return None
        result = dict(report)
        result["read_only"] = True
        result["triggers_provider_requests"] = False
        return result
