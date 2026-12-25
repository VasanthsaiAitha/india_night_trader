"""Read and write the supervised SQLite journal."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal

from backend.core.file_io import canonical
from backend.core.market_time import stamp, utc_now
from backend.core.order_state import ACTIVE, TERMINAL
from backend.core.paths import ROOT
from backend.persistence.live_schema import ensure_schema
from backend.brokers.kotak.client import LiveCheckError, amount


LIVE_DB = ROOT / "output" / "live-test" / "journal.sqlite3"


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
                db.execute("BEGIN IMMEDIATE")
                ensure_schema(db)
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

    def save_cash_reconciliation(self, db, day, record):
        """Persist the day's verified-cash reconciliation (display/cache only; execution recomputes from fresh broker data)."""
        record = dict(record, day=day)
        self.save(db, f"cash_reconciliation:{day}", record)

    def load_cash_reconciliation(self, db, day):
        return self.setting(db, f"cash_reconciliation:{day}")

    def invalidate_cash_reconciliation(self, db, day):
        record = self.load_cash_reconciliation(db, day)
        if record is not None:
            record["invalidated"] = True
            record["invalidated_at"] = stamp(utc_now())
            self.save(db, f"cash_reconciliation:{day}", record)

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
    def capital(cls, db, day, default, reserve, *, exclude_order=None, mis_daily_limit=None):
        """Return reusable capital, deployed cost and realized P&L for the day.

        Deployed cost is computed per open buy fill (FIFO, respecting MIS
        entry_order_key links), never by zeroing an entire product when one sell
        completes. Realized P&L for the requested India date is added to
        reusable capital (actual charges when recorded, otherwise gross) while
        estimated and actual charges stay separately reported.
        """
        from backend.accounting.charges import estimate_charges

        allocated = amount(cls.setting(db, f"live_budget:{day}", str(default)))
        reserved = Decimal(0)
        realized_gross = Decimal(0)
        estimated_charges = Decimal(0)
        actual_charges = Decimal(0)
        actual_complete = True
        has_realized = False
        daily_spending = Decimal(0)
        mis_entries_today = 0
        orders = []
        for row in db.execute("SELECT * FROM orders ORDER BY submitted_at, rowid"):
            item = dict(row)
            item["product"] = item.get("product") or "CNC"
            item["fills"] = [dict(fill) for fill in db.execute(
                "SELECT fill_id, quantity, price, timestamp, charges FROM fills "
                "WHERE order_key=? ORDER BY timestamp, fill_id", (item["order_key"],))]
            orders.append(item)
        cumulative_reserve = Decimal(0)
        for item in orders:
            if (item["order_key"] != exclude_order and item["side"] == "B"
                    and item["trade_date"] == day):
                if item["product"] == "MIS":
                    mis_entries_today += 1
                daily_spending += sum(amount(fill["price"]) * fill["quantity"]
                                      for fill in item["fills"])
                # Count the reserve committed for every buy order on the day,
                # including completed ones whose reserves have been released
                # from the open-order reserved total. The cumulative spending
                # cap must reflect the full day's commitment, not just open
                # intents.
                cumulative_reserve += reserve

        lots = []
        for item in orders:
            if item["order_key"] == exclude_order:
                continue
            product, side = item["product"], item["side"]
            fills = item["fills"]
            if side == "B":
                for fill in fills:
                    quantity = int(fill["quantity"])
                    if quantity > 0:
                        lots.append({
                            "order_key": item["order_key"], "product": product,
                            "symbol": item["symbol"], "quantity": quantity, "remaining": quantity,
                            "price": amount(fill["price"]), "charges": fill.get("charges"),
                            "state": item["state"], "broker_state": item.get("broker_state"),
                        })
                if item["state"] not in TERMINAL:
                    reserved += reserve
                    if not fills:
                        pending = db.execute(
                            "SELECT requested_price FROM actions WHERE order_key=? AND action='modify' "
                            "AND status IN ('SUBMITTING','PENDING','UNKNOWN')", (item["order_key"],),
                        ).fetchone()
                        reserved += max(amount(item["limit_price"]),
                                        amount(pending[0]) if pending and pending[0] else Decimal(0))
            elif side == "S" and item["state"] in {"COMPLETE", "CANCELLED"}:
                for fill in fills:
                    sell_qty = int(fill["quantity"])
                    if sell_qty <= 0:
                        continue
                    original_sell_qty = sell_qty
                    sell_price = amount(fill["price"])
                    candidates = [lot for lot in lots if lot["remaining"] > 0
                                  and lot["product"] == product and lot["symbol"] == item["symbol"]]
                    if product == "MIS" and item.get("entry_order_key"):
                        linked_all = [lot for lot in lots
                                      if lot["order_key"] == item["entry_order_key"]]
                        if linked_all:
                            candidates = [lot for lot in linked_all if lot["remaining"] > 0
                                          and lot["product"] == product
                                          and lot["symbol"] == item["symbol"]]
                    for lot in candidates:
                        if sell_qty <= 0:
                            break
                        matched = min(lot["remaining"], sell_qty)
                        lot["remaining"] -= matched
                        sell_qty -= matched
                        buy_complete = (lot["state"] == "COMPLETE"
                                        and lot.get("broker_state") in (None, "", "COMPLETE"))
                        sell_complete = (item["state"] == "COMPLETE"
                                         and item.get("broker_state") in (None, "", "COMPLETE"))
                        if matched > 0 and buy_complete and sell_complete and item["trade_date"] == day:
                            has_realized = True
                            realized_gross += (sell_price - lot["price"]) * matched
                            estimated_charges += (
                                amount(estimate_charges(product, "B", str(lot["price"]), matched)["total"])
                                + amount(estimate_charges(product, "S", str(sell_price), matched)["total"])
                            )
                            if lot.get("charges") is not None and fill.get("charges") is not None:
                                # Prorate documented charges when a fill spans lots or a partial quantity.
                                actual_charges += (
                                    amount(lot["charges"]) * Decimal(matched) / Decimal(lot["quantity"])
                                    + amount(fill["charges"]) * Decimal(matched) / Decimal(original_sell_qty)
                                )
                            else:
                                actual_complete = False

        deployed = {"CNC": Decimal(0), "MIS": Decimal(0)}
        for lot in lots:
            deployed[lot["product"]] += lot["price"] * lot["remaining"]
        deployed_total = deployed["CNC"] + deployed["MIS"]
        actual_value = actual_charges if has_realized and actual_complete else None
        net_pnl = realized_gross - actual_charges if actual_value is not None else None
        realized_for_capital = net_pnl if net_pnl is not None else realized_gross
        remaining = max(Decimal(0), allocated - reserved - deployed_total + realized_for_capital)
        result = {
            "allocated": allocated, "reserved": reserved, "deployed": deployed_total,
            "deployed_cnc": deployed["CNC"], "deployed_mis": deployed["MIS"],
            "remaining": remaining, "reusable_capital": remaining,
            "realized_pnl": realized_for_capital, "gross_realized_pnl": realized_gross,
            "estimated_charges": estimated_charges,
            "estimated_net_pnl": realized_gross - estimated_charges,
            "actual_charges": actual_value, "net_pnl": net_pnl,
            "cumulative_daily_spending": daily_spending,
            "cumulative_reserve": cumulative_reserve,
            "mis_entries_today": mis_entries_today,
        }
        if mis_daily_limit is not None:
            result["mis_daily_limit"] = mis_daily_limit
        return result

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
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            has_events = "order_events" in tables
            orders = []
            for row in db.execute("SELECT * FROM orders ORDER BY submitted_at"):
                item = dict(row)
                item.setdefault("product", "CNC")
                item["product"] = item["product"] or "CNC"
                item.setdefault("entry_order_key", None)
                item["original_limit_price"] = item.get("original_limit_price") or item["limit_price"]
                item["fills"] = [dict(f) for f in db.execute(
                    "SELECT fill_id, quantity, price, timestamp, charges FROM fills WHERE order_key=? ORDER BY timestamp",
                    (item["order_key"],),
                )]
                item["executed_quantity"] = sum(fill["quantity"] for fill in item["fills"])
                item["actions"] = [dict(a) for a in db.execute(
                    "SELECT action, at, status, requested_price FROM actions WHERE order_key=? ORDER BY at",
                    (item["order_key"],),
                )]
                events = []
                if has_events:
                    for event_row in db.execute(
                            "SELECT * FROM order_events WHERE order_key=? ORDER BY recorded_at, event_id",
                            (item["order_key"],)):
                        event = dict(event_row)
                        if isinstance(event.get("history"), str):
                            try:
                                event["history"] = json.loads(event["history"])
                            except ValueError:
                                pass
                        events.append(event)
                item["events"] = events
                item["order_events"] = events
                item["externally_modified"] = any(
                    event.get("kind") in {"EXTERNAL_MODIFY", "EXTERNAL_CANCEL", "EXTERNAL_REJECT"}
                    for event in events)
                orders.append(item)
            return {
                "mode": "LIVE_TEST" if self.setting(db, "identity") else "PAPER",
                "halted": self.setting(db, "halted", False), "orders": [o for o in orders if o["product"] == "CNC"],
                "mis_orders": [o for o in orders if o["product"] == "MIS"],
                "mis_positions": self.setting(db, "mis_positions", []),
                "mis_positions_as_of": self.setting(db, "mis_positions_as_of"),
                "positions": self.setting(db, "positions", []),
                "positions_as_of": self.setting(db, "positions_as_of"),
                "test_holding": self.setting(db, "test_holding"),
                "funds": self.setting(db, "funds"),
                "funds_failed": self.setting(db, "funds_failed"),
                "funds_as_of": self.setting(db, "funds_as_of"),
                "session": self.setting(db, "kotak_session"),
            }
