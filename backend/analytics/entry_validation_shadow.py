"""Prospective evidence and trade-removal analytics for baseline PAPER entries."""

from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from itertools import combinations

from backend.core.market_time import IST

PRIMARY_SCAN_AGE_SECONDS = 60
SCAN_AGES = (30, PRIMARY_SCAN_AGE_SECONDS, 120, 180)
COOLDOWNS = (5, 15, 30)
SCOPES = ("strategy", "portfolio")
EXIT_TYPES = ("any_exit", "stop_exit")
PRICE_RULES = (
    "stop_at_or_above_bid", "stop_at_or_above_ask", "stop_at_or_above_fill",
    "target_reached_at_bid", "invalid_geometry",
)
RULES = (
    *(f"scan_age_over_{seconds}s" for seconds in SCAN_AGES),
    *PRICE_RULES,
    *(f"{scope}_{kind}_within_{minutes}m"
      for scope in SCOPES for kind in EXIT_TYPES for minutes in COOLDOWNS),
    *(f"{scope}_one_stop_per_day" for scope in SCOPES),
)
PRIMARY_COMBINATION = (
    f"scan_age_over_{PRIMARY_SCAN_AGE_SECONDS}s", *PRICE_RULES,
)


def _time(value):
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except ValueError:
        return None


def _stamp(value):
    stamp = _time(value)
    return stamp.isoformat() if stamp is not None else None


def _age(now, value):
    stamp = _time(value)
    return (now - stamp).total_seconds() if stamp is not None else None


def _entry_key(book, strategy, symbol, at):
    return "|".join((book, strategy, symbol, _stamp(at) or ""))


def _entry_costs(position, ask, bid, slippage, fees):
    fill, qty = position.entry_price_paise, position.quantity
    stop, target = position.stop_paise, position.target_paise
    costs = {
        "spread_paise_per_share": ask - bid if ask is not None and bid is not None else None,
        "entry_slippage_paise_per_share": fill - ask if ask is not None else None,
    }
    if not stop or not target:
        return costs

    def exit_fill(price):
        return slippage(price, "SELL")

    def net(price):
        return (price - fill) * qty - position.entry_fee_paise - fees(position.symbol, "SELL", price, qty)

    stop_fill, target_fill = exit_fill(stop), exit_fill(target)
    loss, reward = -net(stop_fill), net(target_fill)
    # Search quote prices in whole paise. The result includes adverse exit
    # slippage and the same rounded MIS charges used by the baseline.
    low, high = fill - 1, fill
    while net(exit_fill(high)) < 0:
        low, high = high, fill + 2 * (high - fill) + 1
    while high - low > 1:
        mid = (high + low) // 2
        if net(exit_fill(mid)) >= 0:
            high = mid
        else:
            low = mid
    return {
        **costs,
        "expected_gross_reward_paise": (target_fill - fill) * qty,
        "expected_net_reward_paise": reward,
        "planned_loss_paise": loss,
        "reward_to_risk": reward / loss if loss > 0 else None,
        "target_exit_slippage_paise_per_share": target - target_fill,
        "stop_exit_slippage_paise_per_share": stop - stop_fill,
        "break_even_bid_paise": high,
    }


class EntryValidationShadow:
    def __init__(self, entries=None):
        self.entries = dict(entries or {})
        self._last_exits = {}

    def _note_exit(self, symbol, strategy, at, reason):
        if at is None:
            return
        day = at.astimezone(IST).date()
        for scope in (strategy, None):
            for kind in EXIT_TYPES if reason == "stop" else ("any_exit",):
                key = (day, symbol, scope, kind)
                self._last_exits[key] = max(at, self._last_exits.get(key, at))

    def restore_exits(self, books):
        for engine in books.values():
            for trade in engine.closed_trades:
                self._note_exit(trade.symbol, trade.strategy, _time(trade.exit_at), trade.exit_reason)

    def consume(self, fills, books, quotes, scan, *, max_quote_age_seconds, quote_source):
        """Observe baseline fills in the order in which the session returned them."""
        if not fills:
            return
        candidates = {row["symbol"]: row for row in scan.get("candidates", [])}
        # Result fills are the appended suffix of each book. The ordinal also
        # distinguishes separate entries when a replay clock repeats a timestamp.
        counts = Counter(fill.get("portfolio", "shared") for fill in fills)
        offsets = {book: len(books[book].fills) - count for book, count in counts.items()}
        for fill in fills:
            symbol, strategy = fill["symbol"], fill["strategy"]
            at = _time(fill["at"])
            book = fill.get("portfolio", "shared")
            ordinal = offsets[book]
            offsets[book] += 1
            if fill["side"] == "SELL":
                self._note_exit(symbol, strategy, at, fill["exit_reason"])
                continue
            key = f"{_entry_key(book, strategy, symbol, at)}|{ordinal}"
            if key in self.entries:
                continue
            engine = books[book]
            position = engine.open_positions[symbol]
            provenance = candidates.get(symbol, {}).get("provenance") or {}
            self.entries[key] = self.evaluate(
                position, book, at, quotes.get(symbol, {}),
                scan_at=scan.get("shadow_observed_at"),
                candle_at=provenance.get("source_candle_closed_at"),
                max_quote_age_seconds=max_quote_age_seconds, quote_source=quote_source,
                slippage=engine._apply_slippage, fees=engine._estimate_fees,
            )
            self.entries[key]["entry_id"] = key

    def evaluate(self, position, book, at, quote, *, scan_at, candle_at,
                 max_quote_age_seconds, quote_source, slippage, fees):
        scan_age = _age(at, scan_at)
        candle_age = _age(at, candle_at)
        quote_at = quote.get("timestamp")
        quote_age = _age(at, quote_at)
        bid, ask = quote.get("bid_paise"), quote.get("ask_paise")
        missing = []
        if scan_age is None or scan_age < 0:
            missing.append("scan_observation_time")
        if candle_age is None or candle_age < 0:
            missing.append("source_candle_close_time")
        if quote_age is None:
            missing.append("quote_timestamp")
        elif not 0 <= quote_age <= max_quote_age_seconds:
            missing.append("quote_not_current")
        usable = not {"quote_timestamp", "quote_not_current"}.intersection(missing)
        if not usable or type(bid) is not int or bid <= 0:
            bid = None
            missing.append("executable_bid")
        if not usable or type(ask) is not int or ask <= 0:
            ask = None
            missing.append("executable_ask")
        if bid is not None and ask is not None and bid > ask:
            bid = ask = None
            missing.extend(("crossed_quote", "executable_bid", "executable_ask"))

        fill, stop, target = position.entry_price_paise, position.stop_paise, position.target_paise
        rules = {f"scan_age_over_{seconds}s": scan_age > seconds if scan_age is not None
                 and scan_age >= 0 else None for seconds in SCAN_AGES}
        rules.update({
            "stop_at_or_above_bid": stop >= bid if stop is not None and bid is not None else None,
            "stop_at_or_above_ask": stop >= ask if stop is not None and ask is not None else None,
            "stop_at_or_above_fill": stop >= fill if stop is not None else None,
            "target_reached_at_bid": bid >= target if target is not None and bid is not None else None,
            "invalid_geometry": stop is None or target is None or not 0 < stop < fill < target,
        })
        if stop is None or target is None:
            missing.append("stop_or_target")
        exit_ages = {}
        day = at.astimezone(IST).date()
        for scope_name, scope in zip(SCOPES, (position.strategy, None), strict=True):
            for kind in EXIT_TYPES:
                elapsed = _age(at, self._last_exits.get((day, position.symbol, scope, kind)))
                exit_ages[f"{scope_name}_{kind}"] = elapsed
                for minutes in COOLDOWNS:
                    rules[f"{scope_name}_{kind}_within_{minutes}m"] = (
                        elapsed is not None and 0 <= elapsed < minutes * 60
                    )
            elapsed = exit_ages[f"{scope_name}_stop_exit"]
            rules[f"{scope_name}_one_stop_per_day"] = elapsed is not None and elapsed >= 0
        return {
            "symbol": position.symbol, "strategy": position.strategy, "book": book,
            "entry_evaluated_at": _stamp(at), "scan_observed_at": _stamp(scan_at),
            "source_candle_closed_at": _stamp(candle_at), "quote_at": _stamp(quote_at),
            "scan_age_seconds": scan_age, "candle_age_seconds": candle_age,
            "quote_age_seconds": quote_age, "quote_source": quote_source,
            "bid_paise": bid, "ask_paise": ask, "modeled_fill_paise": fill,
            "stop_paise": stop, "target_paise": target, "quantity": position.quantity,
            "prior_exit_ages_seconds": exit_ages, "rules": rules, "missing_evidence": missing,
            "costs": _entry_costs(position, ask, bid, slippage, fees),
        }

    def snapshot(self, books):
        closed = {}
        uncaptured = []
        for book, engine in books.items():
            captured = defaultdict(deque)
            for ordinal, fill in enumerate(engine.fills):
                if fill["side"] == "BUY":
                    base = _entry_key(book, fill["strategy"], fill["symbol"], fill["at"])
                    captured[base].append(f"{base}|{ordinal}")
            for trade in engine.closed_trades:
                base = _entry_key(book, trade.strategy, trade.symbol, trade.entry_at)
                key = captured[base].popleft() if captured[base] else None
                if key in self.entries:
                    closed[key] = trade.net_pnl_paise
                else:
                    uncaptured.append(trade.net_pnl_paise)
        entries = [
            dict(entry, net_pnl_paise=closed[key]) if key in closed else
            dict(entry, net_pnl_paise=None)
            for key, entry in self.entries.items()
        ]
        return {
            "version": 1,
            "entries": entries,
            "uncaptured_closed_pnl_paise": uncaptured,
        }


def _metrics(pnls):
    wins = [pnl for pnl in pnls if pnl > 0]
    losses = -sum(pnl for pnl in pnls if pnl < 0)
    return {
        "net_pnl_paise": sum(pnls), "sample_size": len(pnls),
        "profit_factor": sum(wins) / losses if losses else None,
        "expectancy_paise": sum(pnls) / len(pnls) if pnls else None,
        "win_rate": len(wins) / len(pnls) if pnls else None,
    }


def summarize(entries, uncaptured):
    closed = [row for row in entries if row["net_pnl_paise"] is not None]
    baseline = _metrics([*uncaptured, *(row["net_pnl_paise"] for row in closed)])
    missing = Counter(item for row in entries for item in row["missing_evidence"])
    overlaps = Counter(
        pair for row in entries
        for pair in combinations((rule for rule in RULES if row["rules"].get(rule) is True), 2)
    )

    def comparison(rules):
        flagged = [row for row in entries if any(row["rules"].get(rule) is True for rule in rules)]
        removed = {row["entry_id"] for row in flagged}
        avoided = [row["net_pnl_paise"] for row in flagged if row["net_pnl_paise"] is not None]
        return {
            "rules": rules, "trades_flagged": len(flagged),
            "missing_rule_evidence": len(uncaptured) + sum(
                all(row["rules"].get(rule) is not True for rule in rules)
                and any(row["rules"].get(rule) is None for rule in rules) for row in entries
            ),
            "losing_trades_avoided": sum(pnl < 0 for pnl in avoided),
            "profitable_trades_missed": sum(pnl > 0 for pnl in avoided),
            **_metrics([*uncaptured, *(row["net_pnl_paise"] for row in closed
                                      if row["entry_id"] not in removed)]),
        }

    return {
        "baseline": baseline, "observed_entries": len(entries),
        "open_observed_entries": len(entries) - len(closed),
        "uncaptured_closed_trades": len(uncaptured), "missing_evidence": dict(missing),
        "overlaps": [{"rules": pair, "count": count} for pair, count in overlaps.most_common()],
        "independent": [comparison((rule,)) for rule in RULES],
        "combinations": [comparison(PRIMARY_COMBINATION)],
    }


def compare_sessions(sessions, selected_session_id):
    grouped = defaultdict(lambda: ([], []))
    selected_entries = []
    for session in sessions:
        session_id, day = session["session_id"], session["session_date"]
        snapshot = session["snapshot"]
        entries, uncaptured = grouped[day]
        rows = [
            dict(row, entry_id=f"{session_id}|{row['entry_id']}", session_id=session_id)
            for row in snapshot["entries"]
        ]
        entries.extend(rows)
        uncaptured.extend(snapshot["uncaptured_closed_pnl_paise"])
        if session_id == selected_session_id:
            selected_entries = rows
    return {
        "analysis": "trade_removal",
        "primary_scan_age_seconds": PRIMARY_SCAN_AGE_SECONDS,
        "entries": selected_entries,
        "daily": {day: summarize(*grouped[day]) for day in sorted(grouped)},
        "cumulative": summarize(
            [row for entries, _ in grouped.values() for row in entries],
            [pnl for _, uncaptured in grouped.values() for pnl in uncaptured],
        ),
    }
