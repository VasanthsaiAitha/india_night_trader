#!/usr/bin/env python3
"""India Night Trader: an offline/paper-only execution simulator.

No brokerage SDK, network client, credential handling, or live-order mode exists.
Prices are supplied as timestamped snapshots, never invented by the engine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
UTC = timezone.utc
ROOT = Path(__file__).resolve().parent


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A timestamp must be an ISO-8601 string with a UTC offset")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timestamps require a UTC offset, e.g. +05:30")
    return result.astimezone(UTC)


def paise(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid rupee amount") from exc
    if not result.is_finite() or result < 0 or result > Decimal("1000000000"):
        raise ValueError("Amounts must be finite, nonnegative, and at most INR 1 billion")
    return int((result * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def clock(value):
    if not isinstance(value, str) or len(value) != 5:
        raise ValueError("Session times must be HH:MM")
    parsed = datetime.strptime(value, "%H:%M").time()
    return parsed


def validate_config(config):
    if config.get("mode") != "paper":
        raise ValueError("Only paper mode is implemented. No live-order mode exists.")
    if config.get("currency") != "INR":
        raise ValueError("This simulator uses INR")
    if config.get("data_label") not in ("synthetic", "external"):
        raise ValueError("data_label must explicitly be synthetic or external")
    for key in ("starting_cash_inr", "max_position_inr", "risk_per_entry_inr", "daily_loss_inr"):
        if paise(config[key]) <= 0:
            raise ValueError(f"{key} must be positive")
    for key in ("max_entries_per_day", "max_quote_age_seconds", "max_spread_bps"):
        positive_int(config[key], key)
    for key in ("fee_bps", "slippage_bps"):
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
            raise ValueError(f"{key} must be an integer between 0 and 1000")
    paise(config["fixed_fee_inr"])
    strategy_only = isinstance(config.get("strategy"), dict) and config["strategy"].get("enabled") is True
    rules = config.get("rules")
    if not isinstance(rules, dict) or len(rules) > 100 or (not rules and not strategy_only):
        raise ValueError("Define between 1 and 100 watchlist rules")
    for symbol, rule in rules.items():
        if not isinstance(symbol, str) or not symbol or len(symbol) > 40:
            raise ValueError("Invalid symbol")
        stop, entry, target = (paise(rule[k]) for k in ("stop", "buy_limit", "target"))
        if not 0 < stop < entry < target:
            raise ValueError(f"{symbol}: require 0 < stop < buy_limit < target")
    if not config.get("sessions"):
        raise ValueError("An explicit session-date allowlist is required")
    for day, session in config["sessions"].items():
        datetime.strptime(day, "%Y-%m-%d")
        times = [clock(session[k]) for k in ("open", "entries_until", "exit_after", "close")]
        if not times[0] < times[1] < times[2] < times[3]:
            raise ValueError(f"{day}: session times must be strictly increasing")
    return config


class PaperEngine:
    def __init__(self, config, db_path):
        self.config = validate_config(config)
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path, timeout=5)
        try:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS snapshots (id TEXT PRIMARY KEY, digest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
                    symbol TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS fills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, symbol TEXT NOT NULL,
                    side TEXT NOT NULL, qty INTEGER NOT NULL, price INTEGER NOT NULL,
                    fee INTEGER NOT NULL, pnl INTEGER NOT NULL, reason TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS equity (at TEXT PRIMARY KEY, value INTEGER NOT NULL);
            """)
            fingerprint = hashlib.sha256(canonical(config).encode()).hexdigest()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                row = self.db.execute("SELECT body FROM state WHERE id=1").fetchone()
                if row:
                    if json.loads(row[0])["config_hash"] != fingerprint:
                        raise ValueError("Configuration changed. Use a new output directory for a new experiment.")
                else:
                    state = {"config_hash": fingerprint, "cash": paise(config["starting_cash_inr"]),
                             "realized": 0, "fees": 0, "positions": {}, "quotes": {},
                             "daily": {}, "last_at": None, "last_health": "No data processed"}
                    self.db.execute("INSERT INTO state VALUES (1, ?)", (canonical(state),))
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()

    def state(self):
        return json.loads(self.db.execute("SELECT body FROM state WHERE id=1").fetchone()[0])

    def event(self, now, kind, detail, symbol=""):
        self.db.execute("INSERT INTO events(at,kind,symbol,detail) VALUES(?,?,?,?)",
                        (now.isoformat(), kind, symbol, detail))

    def record_problem(self, message, now=None):
        now = now or datetime.now(UTC)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state = self.state()
            state["last_health"] = message
            self.event(now, "BLOCK", message)
            self.db.execute("UPDATE state SET body=? WHERE id=1", (canonical(state),))

    def record_disconnect(self, at, now):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state = self.state()
            marker = max(timestamp(state["feed_down_at"]), at) if state.get("feed_down_at") else at
            marker = marker.isoformat()
            if state.get("feed_down_at") == marker:
                return
            state["feed_down_at"] = marker
            state["last_health"] = f"Feed disconnected at {marker}. Positions await valid quotes."
            self.event(now, "BLOCK", state["last_health"])
            self.db.execute("UPDATE state SET body=? WHERE id=1", (canonical(state),))

    def fee(self, notional):
        return (notional * self.config["fee_bps"] + 9999) // 10000 + paise(self.config["fixed_fee_inr"])

    def buy_price(self, ask):
        return (ask * (10000 + self.config["slippage_bps"]) + 9999) // 10000

    def sell_price(self, bid):
        return max(1, bid * (10000 - self.config["slippage_bps"]) // 10000)

    def equity(self, state):
        # Estimated liquidation value, including illustrative fees and slippage.
        value = state["cash"]
        for symbol, position in state["positions"].items():
            quote = state["quotes"].get(symbol)
            if quote:
                notional = self.sell_price(quote["bid"]) * position["qty"]
                value += notional - self.fee(notional)
            else:
                value += position["cost"]
        return value

    def validate_snapshot(self, snapshot, now):
        identifier = snapshot.get("id")
        if not isinstance(identifier, str) or not identifier or len(identifier) > 200:
            raise ValueError("Every snapshot requires a nonempty id of at most 200 characters")
        observed = timestamp(snapshot["observed_at"])
        age = (now - observed).total_seconds()
        if age < -2 or age > self.config["max_quote_age_seconds"]:
            raise ValueError("Snapshot is stale or dated in the future")
        raw_quotes = snapshot["quotes"]
        if not isinstance(raw_quotes, list):
            raise ValueError("quotes must be a list")
        quotes = {}
        for quote in raw_quotes:
            symbol = quote["symbol"]
            if symbol not in self.config["rules"]:
                continue
            if symbol in quotes:
                raise ValueError("Duplicate symbol within a snapshot")
            bid, ask = paise(quote["bid"]), paise(quote["ask"])
            if not 0 < bid <= ask:
                raise ValueError(f"{symbol}: invalid bid/ask")
            quote_at = timestamp(quote["timestamp"])
            received_at = timestamp(quote["received_at"]) if "received_at" in quote else None
            if received_at is not None and received_at > observed:
                raise ValueError(f"{symbol}: receipt timestamp is ahead of snapshot")
            if quote_at > observed + timedelta(seconds=2):
                raise ValueError(f"{symbol}: quote timestamp is ahead of snapshot")
            quote_age = (now - quote_at).total_seconds()
            if quote_age < -2 or quote_age > self.config["max_quote_age_seconds"]:
                raise ValueError(f"{symbol}: stale or future quote")
            sizes = []
            for key in ("bid_size", "ask_size"):
                size = quote[key]
                if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                    raise ValueError(f"{symbol}: {key} must be a nonnegative integer")
                sizes.append(size)
            quotes[symbol] = {"bid": bid, "ask": ask, "bid_size": sizes[0],
                              "ask_size": sizes[1], "timestamp": quote_at.isoformat()}
            if received_at is not None:
                quotes[symbol]["received_at"] = received_at.isoformat()
        if set(quotes) != set(self.config["rules"]):
            raise ValueError("Incomplete watchlist snapshot; no fills simulated")
        return observed, quotes

    def process(self, snapshot, now=None, pause_entries=False, *, entry_symbols=None):
        now = now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("Engine clock must be timezone-aware")
        now = now.astimezone(UTC)
        try:
            if not isinstance(snapshot, dict):
                raise ValueError("Expected a feed object")
            feed_status = snapshot.get("feed_status", "ready")
            if feed_status == "disconnected":
                self.record_disconnect(timestamp(snapshot["observed_at"]), now)
                return "blocked"
            if feed_status != "ready":
                raise ValueError("Unknown feed status")
            observed, quotes = self.validate_snapshot(snapshot, now)
            digest = hashlib.sha256(canonical(snapshot).encode()).hexdigest()
        except (KeyError, ValueError, TypeError) as exc:
            self.record_problem(f"Invalid feed: {exc}", now)
            return "blocked"
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute("SELECT digest FROM snapshots WHERE id=?", (snapshot["id"],)).fetchone()
            if existing:
                if existing[0] != digest:
                    self.event(now, "BLOCK", "Snapshot id was reused with different content")
                    return "blocked"
                return "duplicate"
            state = self.state()
            if state.get("feed_down_at"):
                disconnected_at = timestamp(state["feed_down_at"])
                if snapshot.get("feed_status") != "ready" or observed <= disconnected_at or any(
                    timestamp(quote["timestamp"]) <= disconnected_at
                    or quote.get("received_at") is None
                    or timestamp(quote["received_at"]) <= disconnected_at
                    for quote in quotes.values()
                ):
                    self.event(now, "BLOCK", "Waiting for fresh quotes after disconnect")
                    return "blocked"
            if state["last_at"] and observed <= timestamp(state["last_at"]):
                self.event(now, "BLOCK", "Out-of-order snapshot")
                return "blocked"
            for symbol, quote in quotes.items():
                old = state["quotes"].get(symbol)
                if old and timestamp(quote["timestamp"]) <= timestamp(old["timestamp"]):
                    self.event(now, "BLOCK", "Repeated or out-of-order quote timestamp", symbol)
                    return "blocked"
            local = now.astimezone(IST)
            day = local.date().isoformat()
            session = self.config["sessions"].get(day)
            if not session or not clock(session["open"]) <= local.time() < clock(session["close"]):
                self.event(now, "BLOCK", "Outside the explicitly configured paper session")
                return "blocked"
            if observed.astimezone(IST).date().isoformat() != day:
                self.event(now, "BLOCK", "Snapshot belongs to another Indian trading date")
                return "blocked"
            state["quotes"] = quotes
            if state["daily"].get("date") != day:
                state["daily"] = {"date": day, "baseline": self.equity(state), "entries": 0,
                                  "entered_symbols": [], "reserved_risk": 0, "halted": False}
            daily = state["daily"]

            def check_loss():
                if self.equity(state) - daily["baseline"] <= -paise(self.config["daily_loss_inr"]):
                    if not daily["halted"]:
                        self.event(now, "HALT", "Daily loss threshold reached; new entries disabled for this date")
                    daily["halted"] = True

            check_loss()
            for symbol in list(state["positions"]):
                position, quote = state["positions"][symbol], quotes[symbol]
                sell_price = self.sell_price(quote["bid"])
                reason = ""
                if position["day"] != day:
                    reason = "Unresolved position from previous paper session"
                elif daily["halted"]:
                    reason = "Daily loss exit"
                elif quote["bid"] <= position["stop"]:
                    reason = "Stop triggered; fill at available simulated price"
                elif local.time() >= clock(session["exit_after"]):
                    reason = "Scheduled paper-session exit"
                elif sell_price >= position["target"]:
                    reason = "Target reached"
                quantity = min(position["qty"], quote["bid_size"])
                if reason and quantity:
                    self.sell(state, now, symbol, quantity, sell_price, reason)
                elif reason:
                    self.event(now, "BLOCK", "Exit pending: no displayed bid quantity", symbol)
            check_loss()
            if not pause_entries and not daily["halted"] and local.time() < clock(session["entries_until"]):
                for symbol, rule in self.config["rules"].items():
                    if entry_symbols is not None and symbol not in entry_symbols:
                        continue
                    if symbol in state["positions"] or symbol in daily["entered_symbols"]:
                        continue
                    if daily["entries"] >= self.config["max_entries_per_day"]:
                        break
                    quote = quotes[symbol]
                    spread_bps = (quote["ask"] - quote["bid"]) * 10000 / quote["bid"]
                    if spread_bps > self.config["max_spread_bps"]:
                        self.event(now, "BLOCK", "Spread above the configured entry limit", symbol)
                        continue
                    fill_price = self.buy_price(quote["ask"])
                    stop, target = paise(rule["stop"]), paise(rule["target"])
                    if not stop < fill_price <= paise(rule["buy_limit"]):
                        continue
                    available_risk = min(paise(self.config["risk_per_entry_inr"]),
                                         paise(self.config["daily_loss_inr"]) - daily["reserved_risk"])
                    stop_fill = self.sell_price(stop)

                    def projected_loss(qty):
                        return qty * (fill_price - stop_fill) + self.fee(qty * fill_price) + self.fee(qty * stop_fill)

                    maximum = min(quote["ask_size"], paise(self.config["max_position_inr"]) // fill_price,
                                  state["cash"] // fill_price)
                    low, high = 0, maximum
                    while low < high:
                        mid = (low + high + 1) // 2
                        cost = mid * fill_price + self.fee(mid * fill_price)
                        if cost <= state["cash"] and projected_loss(mid) <= available_risk:
                            low = mid
                        else:
                            high = mid - 1
                    quantity = low
                    if not quantity:
                        self.event(now, "BLOCK", "Insufficient cash, simulated liquidity, or risk budget", symbol)
                        continue
                    fee = self.fee(quantity * fill_price)
                    cost = quantity * fill_price + fee
                    state["cash"] -= cost
                    state["fees"] += fee
                    state["positions"][symbol] = {"qty": quantity, "cost": cost, "stop": stop,
                                                   "target": target, "day": day}
                    daily["entries"] += 1
                    daily["entered_symbols"].append(symbol)
                    daily["reserved_risk"] += projected_loss(quantity)
                    self.fill(now, symbol, "BUY", quantity, fill_price, fee, 0, "Configured buy limit; simulated fill")
                    check_loss()
                    if daily["halted"]:
                        break
            elif pause_entries:
                self.event(now, "PAUSE", "New entries paused; exit rules still evaluated")
            state["last_at"] = observed.isoformat()
            state["last_health"] = "Valid complete snapshot processed"
            if state.pop("feed_down_at", None):
                state["last_health"] = f"Feed recovered at {now.isoformat()}"
                self.event(now, "FEED", state["last_health"])
            self.db.execute("INSERT INTO snapshots VALUES(?,?)", (snapshot["id"], digest))
            self.db.execute("INSERT OR REPLACE INTO equity VALUES(?,?)", (now.isoformat(), self.equity(state)))
            self.db.execute("UPDATE state SET body=? WHERE id=1", (canonical(state),))
            return "processed"

    def fill(self, now, symbol, side, qty, price, fee, pnl, reason):
        self.db.execute("INSERT INTO fills(at,symbol,side,qty,price,fee,pnl,reason) VALUES(?,?,?,?,?,?,?,?)",
                        (now.isoformat(), symbol, side, qty, price, fee, pnl, reason))
        self.event(now, "FILL", f"{side} {qty} at INR {price / 100:.2f}. {reason}", symbol)

    def sell(self, state, now, symbol, qty, price, reason):
        position = state["positions"][symbol]
        allocated_cost = position["cost"] * qty // position["qty"]
        fee = self.fee(qty * price)
        proceeds = qty * price - fee
        pnl = proceeds - allocated_cost
        state["cash"] += proceeds
        state["realized"] += pnl
        state["fees"] += fee
        position["qty"] -= qty
        position["cost"] -= allocated_cost
        if not position["qty"]:
            del state["positions"][symbol]
        self.fill(now, symbol, "SELL", qty, price, fee, pnl, reason)

    def set_watch_outcome(self, now, *, poll_seconds, reached_close=False, running=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state = self.state()
            if running:
                status, detail = "running", "Waiting for or processing paper quotes."
            elif not state["last_at"]:
                status, detail = "incomplete", "No valid watchlist snapshot was accepted."
            elif not reached_close:
                status, detail = "incomplete", "The watcher stopped before the configured close."
            else:
                local = now.astimezone(IST)
                date = local.date().isoformat()
                close = datetime.combine(local.date(), clock(self.config["sessions"][date]["close"]), IST)
                latest = min(timestamp(quote["timestamp"]) for quote in state["quotes"].values())
                allowance = self.config["max_quote_age_seconds"] + poll_seconds
                if (close - latest).total_seconds() > allowance:
                    status, detail = "incomplete", "Fresh quotes stopped before the configured close."
                else:
                    status, detail = "complete", "Reached the configured close with recent watchlist quotes."
            state["session_outcome"] = {"status": status, "detail": detail}
            self.db.execute("UPDATE state SET body=? WHERE id=1", (canonical(state),))

    def report_data(self):
        state = self.state()
        def rows(table, fields):
            return [dict(zip(fields, row)) for row in self.db.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY rowid")]
        return {"mode": "PAPER ONLY", "data_label": self.config["data_label"], "state": state,
                "starting_cash": paise(self.config["starting_cash_inr"]), "equity": self.equity(state),
                "config": self.config,
                "fills": rows("fills", ["at", "symbol", "side", "qty", "price", "fee", "pnl", "reason"]),
                "events": rows("events", ["at", "kind", "symbol", "detail"]),
                "curve": rows("equity", ["at", "value"])}

    def report(self, output):
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        data = self.report_data()
        atomic_write(output / "report.json", json.dumps(data, indent=2, allow_nan=False))
        template = (ROOT / "report_template.html").read_text(encoding="utf-8")
        payload = canonical(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        atomic_write(output / "report.html", template.replace("__REPORT_DATA__", payload))
        return data


def retry_windows_file_access(operation):
    # A Windows file handle may briefly deny access or replacement.
    retry_delays = (0.01, 0.02, 0.04, 0.08, 0.16, 0.25)
    for attempt in range(len(retry_delays) + 1):
        try:
            return operation()
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == len(retry_delays):
                raise
            time.sleep(retry_delays[attempt])


def atomic_write(path, contents):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
        retry_windows_file_access(lambda: temporary.replace(path))
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                # Preserve the publication error if the temporary file is also locked.
                pass


def main(argv=None, *, stop_event=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["replay", "watch", "report"])
    parser.add_argument("--config", type=Path, default=ROOT / "config.example.json")
    parser.add_argument("--input", type=Path, help="JSONL for replay; atomically replaced JSON snapshot for watch")
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--poll-seconds", type=int, default=5)
    parser.add_argument("--duration-seconds", type=int, default=36000)
    parser.add_argument("--pause-file", type=Path, default=ROOT / "PAUSE_ENTRIES")
    args = parser.parse_args(argv)
    if not 1 <= args.poll_seconds <= 60 or args.duration_seconds < 1:
        parser.error("Poll interval must be 1–60 seconds; duration must be positive")
    if args.command in ("replay", "watch") and args.input is None:
        parser.error("--input is required; no market feed is bundled")
    config = json.loads(args.config.read_text(encoding="utf-8"))
    engine = PaperEngine(config, args.output / "state.sqlite3")
    reached_close = False
    try:
        if args.command == "replay":
            with args.input.open(encoding="utf-8") as stream:
                for number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    snapshot = json.loads(line)
                    engine.process(snapshot, timestamp(snapshot["observed_at"]), args.pause_file.exists())
        elif args.command == "watch":
            print("PAPER ONLY. Waiting for externally supplied snapshots; no broker connection.", flush=True)
            engine.set_watch_outcome(datetime.now(UTC), poll_seconds=args.poll_seconds, running=True)
            deadline = time.monotonic() + args.duration_seconds
            while time.monotonic() < deadline and (stop_event is None or not stop_event.is_set()):
                now = datetime.now(UTC)
                day = now.astimezone(IST).date().isoformat()
                session = config["sessions"].get(day)
                if session is None:
                    engine.record_problem("No explicit session configured for today's Indian date", now)
                    break
                local_clock = now.astimezone(IST).time()
                if local_clock >= clock(session["close"]):
                    reached_close = True
                    break
                if local_clock >= clock(session["open"]):
                    try:
                        snapshot = json.loads(args.input.read_text(encoding="utf-8"))
                        engine.process(snapshot, now, args.pause_file.exists())
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        engine.record_problem(f"Feed unavailable: {type(exc).__name__}", now)
                    try:
                        engine.report(args.output)
                    except OSError as exc:
                        print(f"Paper state saved, but report refresh failed: {exc}", file=sys.stderr, flush=True)
                delay = min(args.poll_seconds, max(0, deadline - time.monotonic()))
                if stop_event is None:
                    time.sleep(delay)
                else:
                    stop_event.wait(delay)
    except KeyboardInterrupt:
        print("Stopped by user. Any remaining paper positions will stay visible in the report.")
    finally:
        try:
            if args.command == "watch":
                engine.set_watch_outcome(
                    now if reached_close else datetime.now(UTC), poll_seconds=args.poll_seconds,
                    reached_close=reached_close,
                )
            report = engine.report(args.output)
        finally:
            engine.close()
    print(f"Paper report: {(args.output / 'report.html').resolve()}")
    print(f"Simulated fills: {len(report['fills'])}; open positions: {len(report['state']['positions'])}")
    outcome = report["state"].get("session_outcome")
    if outcome:
        print(f"Session {outcome['status']}: {outcome['detail']}")
    print("All results are simulated. No real orders were submitted.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        sys.exit(1)
