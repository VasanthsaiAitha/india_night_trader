"""A durable, supervised one-share Kotak execution test. Separate from PaperEngine."""

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from ipaddress import IPv4Address
from pathlib import Path

from kotak_live import LiveCheckError, amount, trade_summary
from night_trader import IST, ROOT, UTC, canonical

LIVE_DB = ROOT / "output" / "live-test" / "journal.sqlite3"
ACTIVE = {"PENDING", "PARTIAL"}
TERMINAL = {"COMPLETE", "REJECTED", "CANCELLED"}
TAG_PREFIX = "INT"
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
    order_key TEXT PRIMARY KEY, tag TEXT UNIQUE NOT NULL,
    symbol TEXT NOT NULL, side TEXT UNIQUE NOT NULL, limit_price TEXT NOT NULL,
    submitted_at TEXT NOT NULL, trade_date TEXT NOT NULL,
    broker_id TEXT UNIQUE, state TEXT NOT NULL, broker_state TEXT, broker_timestamp TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS fills (
    order_key TEXT NOT NULL REFERENCES orders, fill_id TEXT NOT NULL,
    quantity INTEGER NOT NULL, price TEXT NOT NULL, timestamp TEXT NOT NULL, charges TEXT,
    PRIMARY KEY(order_key, fill_id)
);
CREATE TABLE IF NOT EXISTS actions (
    order_key TEXT NOT NULL REFERENCES orders, action TEXT NOT NULL, at TEXT NOT NULL,
    status TEXT NOT NULL, requested_price TEXT, PRIMARY KEY(order_key, action)
);
"""


class Mode(str, Enum):
    PAPER = "PAPER"
    LIVE_TEST = "LIVE_TEST"
    LIVE_AUTO = "LIVE_AUTO"


@dataclass(frozen=True)
class Policy:
    symbol: str
    token: str
    budget: Decimal
    fee_reserve: Decimal
    tick: Decimal
    lower: Decimal
    upper: Decimal
    static_ip: str
    session_date: date
    opens: time
    closes: time
    account_confirmed: bool
    ip_whitelisted: bool
    sandbox_reviewed: bool
    instrument_confirmed: bool
    sell_settlement_confirmed: bool = False

    @classmethod
    def from_file(cls, path):
        data = json.loads(path.read_bytes())
        return cls(
            symbol=data["symbol"], token=data["instrument_token"],
            budget=amount(data.get("budget_inr", "200")),
            fee_reserve=amount(data["fee_reserve_inr"]), tick=amount(data["tick_size_inr"]),
            lower=amount(data["lower_circuit_inr"]), upper=amount(data["upper_circuit_inr"]),
            static_ip=str(IPv4Address(data["whitelisted_ipv4"])), session_date=date.fromisoformat(data["session_date"]),
            opens=time.fromisoformat(data["open_ist"]), closes=time.fromisoformat(data["close_ist"]),
            account_confirmed=data.get("account_eligibility_confirmed") is True,
            ip_whitelisted=data.get("static_ip_whitelist_confirmed") is True,
            sandbox_reviewed=data.get("sandbox_reviewed") is True,
            instrument_confirmed=data.get("instrument_and_session_verified") is True,
            sell_settlement_confirmed=data.get("sell_settlement_confirmed") is True,
        )

    def validate(self):
        if (not re.fullmatch(r"[A-Z0-9&._-]{1,30}-EQ", self.symbol) or
                not re.fullmatch(r"[1-9][0-9]{0,11}", self.token)):
            raise LiveCheckError("An exact NSE cash EQ symbol and instrument token are required.")
        if not (0 < self.lower < self.upper and 0 < self.tick <= self.upper
                and Decimal("0.01") <= self.tick and self.tick == self.tick.quantize(Decimal("0.01"))
                and 0 < self.fee_reserve < self.budget):
            raise LiveCheckError("Invalid verified price bounds, tick, or test budget.")
        ip = IPv4Address(self.static_ip)
        if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_private or ip.is_link_local:
            raise LiveCheckError("Enter the public static IPv4 whitelisted at Kotak.")
        if (self.opens.tzinfo is not None or self.closes.tzinfo is not None
                or not time(9, 15) <= self.opens < self.closes <= time(15, 15)
                or self.session_date.weekday() >= 5):
            raise LiveCheckError("Use an explicitly reviewed regular NSE cash session in India time.")

    def price(self, price):
        price = amount(price)
        if (price <= 0 or price < self.lower or price > self.upper or price > self.budget or price % self.tick
                or price != price.quantize(Decimal("0.01"))):
            raise LiveCheckError("Limit price must be within the reviewed band and on the approved tick.")
        if price + self.fee_reserve > self.budget:
            raise LiveCheckError("Limit price plus the charge reserve exceeds the test budget.")
        return price.quantize(Decimal("0.01"))


def stamp(now):
    return now.astimezone(UTC).isoformat()


def utc_now():
    return datetime.now(UTC)


def verified_cash(funds, *availability):
    cash = amount(funds["cash"])
    pay_in, pay_out, margin_used = (funds.get(key) for key in ("pay_in", "pay_out", "margin_used"))
    cash_basis = cash
    if pay_in is not None and pay_out is not None and margin_used is not None:
        cash_basis = max(cash, amount(pay_in) + min(cash, 0))
    cash_basis -= amount(pay_out or "0") + amount(margin_used or "0")
    return cash_basis, max(Decimal(0), min(cash_basis, amount(funds["net"]), *availability))


class Journal:
    def __init__(self, path=LIVE_DB):
        self.path = path
        self.session_lock_path = path.with_name("kotak-session-lock.sqlite3")

    @contextmanager
    def connect(self, *, read_only=False):
        if read_only:
            connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
        with closing(connection) as db, db:
            db.row_factory = sqlite3.Row
            if not read_only:
                db.execute("PRAGMA foreign_keys=ON")
                db.executescript(SCHEMA)
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("BEGIN")
            yield db

    @staticmethod
    def setting(db, key, default=None):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def save(db, key, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, canonical(value)))

    def bind(self, account, policy):
        digest = hashlib.sha256(account.strip().upper().encode()).hexdigest()
        identity = [digest, policy.symbol, policy.token, str(policy.budget.normalize())]
        with self.connect() as db:
            old = self.setting(db, "identity")
            if old is not None and old != identity:
                raise LiveCheckError("This journal belongs to a different account, instrument, or baseline budget.")
            if old is None:
                self.save(db, "identity", identity)

    @classmethod
    def capital(cls, db, day, default, reserve, *, exclude_order=None):
        allocated = amount(cls.setting(db, f"live_budget:{day}", str(default)))
        reserved = Decimal(0)
        deployed = Decimal(0)
        for row in db.execute("SELECT * FROM orders ORDER BY submitted_at"):
            if row["order_key"] == exclude_order:
                continue
            fills = db.execute("SELECT quantity, price FROM fills WHERE order_key=?", (row["order_key"],)).fetchall()
            if row["side"] == "B":
                deployed += sum(amount(fill["price"]) * fill["quantity"] for fill in fills)
                if row["state"] not in TERMINAL:
                    reserved += reserve
                    if not fills:
                        pending = db.execute(
                            "SELECT requested_price FROM actions WHERE order_key=? AND action='modify' "
                            "AND status IN ('SUBMITTING','PENDING','UNKNOWN')", (row["order_key"],),
                        ).fetchone()
                        reserved += max(amount(row["limit_price"]), amount(pending[0]) if pending else Decimal(0))
            elif row["state"] in {"COMPLETE", "CANCELLED"} and sum(fill["quantity"] for fill in fills) == 1:
                deployed = Decimal(0)
        return {"allocated": allocated, "reserved": reserved, "deployed": deployed,
                "remaining": max(Decimal(0), allocated - reserved - deployed)}

    def halt(self):
        with self.connect() as db:
            self.save(db, "halted", True)

    def request_cancel(self, order_id):
        with self.connect() as db:
            row = db.execute("SELECT state FROM orders WHERE broker_id=?", (order_id,)).fetchone()
            if row is None or row["state"] not in ACTIVE:
                raise LiveCheckError("Cancellation requires a reconciled open test order.")
            db.execute("UPDATE orders SET cancel_requested=1 WHERE broker_id=?", (order_id,))

    def view(self):
        if not self.path.is_file():
            return {"mode": "PAPER", "halted": False, "orders": [], "positions": [], "positions_as_of": None}
        with self.connect(read_only=True) as db:
            orders = []
            for row in db.execute("SELECT * FROM orders ORDER BY submitted_at"):
                item = dict(row)
                item["fills"] = [dict(f) for f in db.execute(
                    "SELECT fill_id, quantity, price, timestamp, charges FROM fills WHERE order_key=? ORDER BY timestamp",
                    (item["order_key"],),
                )]
                item["executed_quantity"] = sum(fill["quantity"] for fill in item["fills"])
                item["actions"] = [dict(a) for a in db.execute(
                    "SELECT action, at, status, requested_price FROM actions WHERE order_key=? ORDER BY at",
                    (item["order_key"],),
                )]
                orders.append(item)
            return {
                "mode": "LIVE_TEST" if self.setting(db, "identity") else "PAPER",
                "halted": self.setting(db, "halted", False), "orders": orders,
                "positions": self.setting(db, "positions", []),
                "positions_as_of": self.setting(db, "positions_as_of"),
                "test_holding": self.setting(db, "test_holding"),
                "funds": self.setting(db, "funds"),
                "funds_as_of": self.setting(db, "funds_as_of"),
                "session": self.setting(db, "kotak_session"),
            }


class SupervisedExecution:
    def __init__(self, broker, journal, policy, *, mode=Mode.PAPER, armed=False, now=utc_now):
        self.broker, self.journal, self.policy = broker, journal, policy
        self.mode, self.armed, self.now = Mode(mode), armed, now

    def require_live_test(self):
        if self.mode != Mode.LIVE_TEST:
            raise LiveCheckError("Broker operations require explicit LIVE_TEST mode. LIVE_AUTO is disabled.")

    def preflight(self, *, mutation=False):
        self.require_live_test()
        self.policy.validate()
        ip_matches = self.broker.public_ip() == self.policy.static_ip
        if not mutation:
            return ip_matches
        local = self.now().astimezone(IST)
        if not self.armed or not (self.policy.account_confirmed and self.policy.ip_whitelisted
                                  and self.policy.sandbox_reviewed and self.policy.instrument_confirmed):
            raise LiveCheckError("Manual LIVE_TEST arming and all policy reviews are required.")
        if not ip_matches:
            raise LiveCheckError("Kotak's observed IPv4 does not match the reviewed whitelist.")
        if local.date() != self.policy.session_date or not self.policy.opens <= local.time() < self.policy.closes:
            raise LiveCheckError("Outside the explicitly reviewed regular NSE cash session.")
        with self.journal.connect() as db:
            identity = self.journal.setting(db, "identity")
            if not identity or identity[1:3] != [self.policy.symbol, self.policy.token]:
                raise LiveCheckError("The test journal is not bound to this instrument.")
            daily = self.journal.setting(db, f"live_budget:{local.date()}", identity[3])
            if self.policy.budget not in {amount(identity[3]), amount(daily)}:
                raise LiveCheckError("The policy budget does not match the journal baseline or daily allocation.")
        return True

    def refresh(self):
        self.require_live_test()
        book = self.broker.order_book()
        trades = self.broker.trades()
        positions = self.broker.positions()
        holdings = self.broker.holdings(self.policy.token)
        now = stamp(self.now())
        with self.journal.connect() as db:
            self.journal.save(db, "positions", positions)
            self.journal.save(db, "positions_as_of", now)
            self.journal.save(db, "test_holding", {
                "symbol": self.policy.symbol, "quantity": holdings[0], "sellable": holdings[1],
            })
            for local in db.execute("SELECT * FROM orders").fetchall():
                # The full book may contain unrelated account activity. Match only our own tag or known ID.
                matches = [row for row in book if
                           (local["broker_id"] and row["order_id"] == local["broker_id"])
                           or row["tag"].casefold() == local["tag"].casefold()]
                if len(matches) > 1:
                    db.execute("UPDATE orders SET state='RECONCILE' WHERE order_key=?", (local["order_key"],))
                    continue
                broker_order = matches[0] if matches else None
                if broker_order and (not re.fullmatch(r"[0-9]{1,30}", broker_order["order_id"])
                                     or broker_order["symbol"] != local["symbol"]
                                     or broker_order["side"] != local["side"]
                                     or broker_order["segment"] != "nse_cm" or broker_order["product"] != "CNC"
                                     or broker_order["token"] != self.policy.token or broker_order["type"] != "L"
                                     or broker_order["quantity"] != 1
                                     or (local["broker_id"] and broker_order["order_id"] != local["broker_id"])):
                    db.execute("UPDATE orders SET state='RECONCILE' WHERE order_key=?", (local["order_key"],))
                    continue
                broker_id = broker_order["order_id"] if broker_order else local["broker_id"]
                if broker_id:
                    matching_fills = [trade_summary(row) for row in trades if str(row.get("nOrdNo")) == broker_id]
                else:
                    matching_fills = []
                saved = {row["fill_id"]: (row["quantity"], row["price"]) for row in db.execute(
                    "SELECT fill_id, quantity, price FROM fills WHERE order_key=?", (local["order_key"],)
                )}
                known = dict(saved)
                conflict = False
                for fill in matching_fills:
                    shape = (fill["quantity"], fill["price"])
                    if (not fill["fill_id"] or fill["symbol"] != local["symbol"] or fill["side"] != local["side"]
                            or shape[0] <= 0 or amount(shape[1]) <= 0
                            or (fill["fill_id"] in known and
                                (known[fill["fill_id"]][0] != shape[0]
                                 or amount(known[fill["fill_id"]][1]) != amount(shape[1])))):
                        conflict = True
                        break
                    known[fill["fill_id"]] = shape
                executed = sum(value[0] for value in known.values())
                if conflict or executed > 1:
                    db.execute("UPDATE orders SET state='RECONCILE' WHERE order_key=?", (local["order_key"],))
                    continue
                for fill in matching_fills:
                    db.execute("INSERT OR IGNORE INTO fills VALUES (?,?,?,?,?,?)", (
                        local["order_key"], fill["fill_id"], fill["quantity"], fill["price"], fill["timestamp"], None,
                    ))
                if broker_order:
                    broker_state = broker_order["status"]
                    if (broker_order["reported_qty"] != executed or (broker_state == "COMPLETE" and executed != 1)
                            or (broker_state == "REJECTED" and executed)):
                        state = "RECONCILE"
                    elif broker_state in ACTIVE and executed:
                        state = "PARTIAL"
                    else:
                        state = broker_state
                    db.execute("""UPDATE orders SET broker_id=?, state=?, broker_state=?, broker_timestamp=?
                                  WHERE order_key=?""",
                               (broker_id, state, broker_state, broker_order["timestamp"], local["order_key"]))
                    if state in TERMINAL:
                        db.execute("""UPDATE actions SET status='CLOSED' WHERE order_key=?
                                      AND status IN ('PENDING','UNKNOWN','SUBMITTING')""", (local["order_key"],))
                    elif state in ACTIVE and broker_order["limit"] is not None:
                        for action in db.execute("""SELECT requested_price FROM actions WHERE order_key=? AND action='modify'
                                                    AND status IN ('PENDING','UNKNOWN','SUBMITTING')""",
                                                 (local["order_key"],)):
                            if amount(broker_order["limit"]) == amount(action[0]):
                                db.execute("UPDATE orders SET limit_price=? WHERE order_key=?",
                                           (action[0], local["order_key"]))
                                db.execute("UPDATE actions SET status='CONFIRMED' WHERE order_key=? AND action='modify'",
                                           (local["order_key"],))
                elif local["state"] not in TERMINAL and local["state"] != "SUBMITTING":
                    db.execute("UPDATE orders SET state='UNKNOWN' WHERE order_key=?", (local["order_key"],))
        return book, positions, holdings

    def funds(self):
        self.require_live_test()
        funds = self.broker.funds()
        with self.journal.connect() as db:
            self.journal.save(db, "funds", funds)
            self.journal.save(db, "funds_as_of", stamp(self.now()))
        return funds

    def margin(self, side, limit):
        self.require_live_test()
        if side not in {"B", "S"}:
            raise LiveCheckError("A margin preview requires B or S.")
        return self.broker.margin(self.policy.token, side, self.policy.price(limit))

    def funding_check(self, side, price):
        price = self.policy.price(price)
        margin = self.margin(side, price)
        margin_cash = amount(margin["available_cash"])
        order_margin = amount(margin["order_margin"])
        margin_with_reserve = order_margin + self.policy.fee_reserve
        if margin_cash < margin_with_reserve:
            raise LiveCheckError(
                f"Kotak CNC margin cash (avlCash) INR {margin_cash:.2f} is below "
                f"order margin plus charge reserve INR {margin_with_reserve:.2f}."
            )
        if side == "B":
            funds = self.funds()
            cash = amount(funds["cash"])
            net = amount(funds["net"])
            cash_basis, cash_available = verified_cash(funds, margin_cash)
            required = max(price, order_margin) + self.policy.fee_reserve
            if cash_available < required:
                collateral = funds["collateral"]
                collateral_display = f"INR {amount(collateral):.2f}" if collateral is not None else "Unavailable"
                raise LiveCheckError(
                    "Verified cash is insufficient for a fully funded one-share limit order.\n"
                    f"Reported cash (NotionalCash): INR {cash:.2f}\n"
                    f"Cash before availability caps: INR {cash_basis:.2f}\n"
                    f"Collateral value (CollateralValue): {collateral_display}\n"
                    f"Available margin/cash (Net): INR {net:.2f}\n"
                    f"CNC margin preview cash (avlCash): INR {margin_cash:.2f}\n"
                    f"Required order margin (ordMrgn): INR {order_margin:.2f}\n"
                    f"Required cash including charge reserve: INR {required:.2f}\n"
                    f"Verified cash shortfall: INR {required - cash_available:.2f}"
                )
            return {**margin, "verified_cash": str(cash_available)}
        return margin

    @staticmethod
    def _confirm(confirm, message):
        phrase = f"AUTHORIZE {secrets.token_hex(3).upper()}"
        if confirm(f"{message}\nType {phrase} to proceed: ").strip() != phrase:
            raise LiveCheckError("Manual authorization was not provided.")

    def _inventory_check(self, side, positions, holdings, *, modify=False):
        relevant = [row for row in positions if row["token"] == self.policy.token or row["symbol"] == self.policy.symbol]
        if any(row["symbol"] != self.policy.symbol or row["token"] != self.policy.token or row["net_quantity"] < 0 for row in relevant):
            raise LiveCheckError("The broker positions for the test instrument could not be reconciled.")
        held, sellable = holdings
        if side == "B" and not modify and (held or any(row["net_quantity"] != 0 for row in relevant)):
            raise LiveCheckError("Use a test instrument with no existing holdings or net position.")
        if side == "S" and (held != 1 or sellable != 1):
            raise LiveCheckError("Kotak has not confirmed exactly one settled share is sellable.")
        if side == "S" and not self.policy.sell_settlement_confirmed:
            raise LiveCheckError("Confirm delivery settlement in Kotak Neo before selling.")

    def place(self, side, limit, confirm):
        if side not in {"B", "S"}:
            raise LiveCheckError("Only one-share cash buys and covered sells are supported.")
        self.preflight(mutation=True)
        price = self.policy.price(limit)
        with self.journal.connect() as db:
            if self.journal.setting(db, "halted", False):
                raise LiveCheckError("Emergency stop is active.")
        self._confirm(confirm, f"REAL NSE CNC LIMIT {'BUY' if side == 'B' else 'SELL'} 1 "
                      f"{self.policy.symbol} at INR {price}; budget INR {self.policy.budget}")
        self.preflight(mutation=True)
        book, positions, holdings = self.refresh()
        if any(row["symbol"] == self.policy.symbol and row["status"] not in TERMINAL for row in book):
            raise LiveCheckError("Resolve the broker's open or unknown orders for this instrument first.")
        self.broker.verify_instrument(self.policy.symbol, self.policy.token, self.policy.tick)
        self._inventory_check(side, positions, holdings)
        self.funding_check(side, price)
        self.preflight(mutation=True)
        tag = TAG_PREFIX + secrets.token_hex(6).upper()
        now = self.now()
        with self.journal.connect() as db:
            if self.journal.setting(db, "halted", False):
                raise LiveCheckError("Emergency stop is active.")
            if db.execute("SELECT 1 FROM orders WHERE side=?", (side,)).fetchone():
                raise LiveCheckError("This test already has an intent for that side. Reconcile it; never resubmit.")
            if db.execute("SELECT 1 FROM orders WHERE state NOT IN ('COMPLETE','CANCELLED','REJECTED')").fetchone():
                raise LiveCheckError("An earlier order must be reconciled first.")
            day = now.astimezone(IST).date().isoformat()
            if side == "B":
                capital = self.journal.capital(db, day, self.policy.budget, self.policy.fee_reserve)
                if price + self.policy.fee_reserve > capital["remaining"]:
                    raise LiveCheckError("Order exceeds the remaining daily capital allocation.")
            if side == "S":
                buy = db.execute("""SELECT o.trade_date, SUM(f.quantity) AS qty FROM orders o JOIN fills f
                                    ON f.order_key=o.order_key WHERE o.side='B' AND o.state IN ('COMPLETE','CANCELLED')
                                    GROUP BY o.order_key""").fetchone()
                if buy is None or buy["qty"] != 1 or buy["trade_date"] >= day:
                    raise LiveCheckError("A verified test buy from an earlier India trading date is required.")
            db.execute("""INSERT INTO orders (order_key,tag,symbol,side,limit_price,submitted_at,trade_date,state)
                          VALUES (?,?,?,?,?,?,?,'SUBMITTING')""",
                       (tag, tag, self.policy.symbol, side, str(price), stamp(now), day))
        # SUBMITTING is committed before the network call. A crash or timeout must never reissue this intent.
        with self.journal.connect() as db:
            if self.journal.setting(db, "halted", False):
                db.execute("UPDATE orders SET state='REJECTED' WHERE order_key=?", (tag,))
                blocked = True
            else:
                blocked = False
        if blocked:
            raise LiveCheckError("Emergency stop prevented the reserved order from being sent.")
        try:
            response = self.broker.place(self.policy.symbol, side, price, tag)
        except Exception:
            response = None
        broker_id = str(response.get("nOrdNo", "")) if isinstance(response, dict) else ""
        accepted = (isinstance(response, dict) and str(response.get("stat", "")).lower() == "ok"
                    and re.fullmatch(r"[0-9]{1,30}", broker_id))
        with self.journal.connect() as db:
            # Keep any broker evidence that a concurrent refresh obtained.
            db.execute("""UPDATE orders SET broker_id=?, state=? WHERE order_key=? AND state='SUBMITTING'""",
                       (broker_id if accepted else None, "RECEIVED" if accepted else "UNKNOWN", tag))
        if not accepted:
            raise LiveCheckError("Placement is unverified. Reconcile by saved tag; do not retry the order.")
        return broker_id

    def amend(self, order_id, action, confirm, limit=None):
        if action not in {"modify", "cancel"} or not re.fullmatch(r"[0-9]{1,30}", order_id):
            raise LiveCheckError("Choose a known test order and a modify or cancel action.")
        self.preflight(mutation=True)
        price = self.policy.price(limit) if action == "modify" else None
        details = f"REAL {action.upper()} of Kotak order {order_id}" + (f" at INR {price}" if price else "")
        self._confirm(confirm, details)
        self.preflight(mutation=True)
        _, positions, holdings = self.refresh()
        with self.journal.connect() as db:
            row = db.execute("SELECT * FROM orders WHERE broker_id=?", (order_id,)).fetchone()
            if row is None or row["state"] not in ACTIVE:
                raise LiveCheckError("Only a reconciled pending test order can be modified or cancelled.")
            if db.execute("SELECT 1 FROM actions WHERE order_key=? AND action=?", (row["order_key"], action)).fetchone():
                raise LiveCheckError("This action was already submitted. Reconcile before any manual recovery.")
            if action == "modify" and (row["state"] == "PARTIAL" or self.journal.setting(db, "halted", False)):
                raise LiveCheckError("A fill or emergency stop blocks modification. Reconcile any outstanding order.")
            key, side = row["order_key"], row["side"]
        if price is not None:
            self.broker.verify_instrument(self.policy.symbol, self.policy.token, self.policy.tick)
            self._inventory_check(side, positions, holdings, modify=True)
            self.funding_check(side, price)
        self.preflight(mutation=True)
        with self.journal.connect() as db:
            fresh = db.execute("SELECT state FROM orders WHERE order_key=?", (key,)).fetchone()
            if (fresh["state"] not in ACTIVE or
                    (action == "modify" and (fresh["state"] == "PARTIAL" or self.journal.setting(db, "halted", False)))):
                raise LiveCheckError("The order changed or emergency stop is active.")
            if db.execute("SELECT 1 FROM actions WHERE order_key=? AND action=?", (key, action)).fetchone():
                raise LiveCheckError("This action was already submitted. Reconcile before any manual recovery.")
            if db.execute("SELECT 1 FROM actions WHERE order_key=? AND status='SUBMITTING'", (key,)).fetchone():
                raise LiveCheckError("Another order action is still being submitted.")
            if action == "modify" and side == "B":
                day = self.now().astimezone(IST).date().isoformat()
                capital = self.journal.capital(db, day, self.policy.budget, self.policy.fee_reserve, exclude_order=key)
                if price + self.policy.fee_reserve > capital["remaining"]:
                    raise LiveCheckError("Modification exceeds the remaining daily capital allocation.")
            db.execute("INSERT INTO actions VALUES (?,?,?,'SUBMITTING',?)",
                       (key, action, stamp(self.now()), str(price) if price is not None else None))
        try:
            response = self.broker.cancel(order_id) if action == "cancel" else self.broker.modify(order_id, price)
        except Exception:
            response = None
        acknowledged = isinstance(response, dict) and str(response.get("stat", "")).lower() == "ok"
        with self.journal.connect() as db:
            db.execute("UPDATE actions SET status=? WHERE order_key=? AND action=? AND status='SUBMITTING'",
                       ("PENDING" if acknowledged else "UNKNOWN", key, action))
        if not acknowledged:
            raise LiveCheckError("Order action is unverified. Check the broker before taking further action.")
