"""A durable, supervised one-share Kotak execution test. Separate from PaperEngine."""

import re
import secrets
import sqlite3
from decimal import Decimal, DecimalException

from backend.core.file_io import canonical
from backend.core.market_time import (
    IST, UTC, MIS_BROKER_CUTOFF, MIS_ENTRY_END, MIS_ESCALATE, MIS_EXIT_WARNING,
    NSE_CALENDAR, NSECalendar, current_trading_date, ist_now, stamp, utc_now,
)
from backend.core.order_state import ACTIVE, TERMINAL
from backend.persistence.live_journal import LIVE_DB, Journal
from backend.persistence.live_schema import ORDER_EVENT_KINDS, SCHEMA, ensure_schema
from backend.risk.funding import reconcile_verified_cash, verified_cash
from backend.risk.policy import BrokerEligibility, Mode, Policy, SessionConfig, mis_risk
from backend.brokers.kotak.client import LiveCheckError, amount, trade_summary
from backend.brokers.kotak.quotes import QuoteCheckError, read_rest_depth


TAG_PREFIX = "INT"
EXTERNAL_EXIT_PREFIX = "EXT-MIS-"


class SupervisedExecution:
    def __init__(self, broker, journal, policy, *, mode=Mode.PAPER, armed=False, now=utc_now, product="CNC"):
        if product not in {"CNC", "MIS"}:
            raise LiveCheckError("Unsupported supervised product.")
        self.product = product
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
        if not self.policy.opens <= local.time() < self.policy.closes:
            raise LiveCheckError("Outside the explicitly reviewed regular NSE cash session.")
        if local.date() != self.policy.session_date:
            raise LiveCheckError(
                f"MIS policy session date is {self.policy.session_date.isoformat()}, not today {local.date().isoformat()}. "
                "Set the session date to today's NSE trading date before trading."
            )
        with self.journal.connect() as db:
            identity = self.journal.setting(db, "identity")
            bound = bool(identity and identity[1:3] == [self.policy.symbol, self.policy.token])
            if identity and self.product == "MIS":
                bound = bound or self.journal.setting(db, "mis_tokens", {}).get(self.policy.symbol) == self.policy.token
            if not bound:
                raise LiveCheckError("The test journal is not bound to this instrument.")
            daily = self.journal.setting(db, f"live_budget:{local.date()}", identity[3])
            if self.policy.budget not in {amount(identity[3]), amount(daily)}:
                raise LiveCheckError("The policy budget does not match the journal baseline or daily allocation.")
        return True

    @staticmethod
    def _order_history_evidence(broker, order_id):
        """Fetch normalized broker history only when a change is suspected. Never fatal."""
        if not order_id:
            return None
        history = getattr(broker, "history", None)
        if not callable(history):
            return None
        try:
            rows = history(order_id)
        except Exception:
            return None
        if not isinstance(rows, list):
            return None
        normalized = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            normalized.append({key: row.get(key) for key in (
                "order_id", "status", "limit", "reported_qty", "quantity", "timestamp", "side", "product",
            )})
        return normalized or None

    @staticmethod
    def _record_order_event(db, *, order_key, kind, source, original_price=None, current_price=None,
                            broker_state=None, broker_timestamp=None, reported_qty=None,
                            executed_qty=None, history=None, recorded_at, dedupe_key):
        db.execute("""INSERT OR IGNORE INTO order_events
            (order_key,kind,source,original_price,current_price,broker_state,broker_timestamp,
             reported_qty,executed_qty,history,recorded_at,dedupe_key)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
            order_key, kind, source, original_price, current_price, broker_state, broker_timestamp,
            reported_qty, executed_qty, canonical(history) if history is not None else None,
            recorded_at, dedupe_key,
        ))

    def refresh(self):
        self.require_live_test()
        book = self.broker.order_book()
        trades = self.broker.trades()
        positions = self.broker.positions_by_product()
        holdings = self.broker.holdings(self.policy.token)
        now = stamp(self.now())
        # Collect pending history fetches to perform outside the write
        # transaction. A slow or rate-limited history endpoint must not hold
        # the journal's SQLite write transaction open and block other writes.
        pending_history = []
        with self.journal.connect() as db:
            self.journal.save(db, "positions", positions["CNC"])
            self.journal.save(db, "mis_positions", positions["MIS"])
            self.journal.save(db, "mis_positions_as_of", now)
            self.journal.save(db, "positions_as_of", now)
            self.journal.save(db, "test_holding", {
                "symbol": self.policy.symbol, "quantity": holdings[0], "sellable": holdings[1],
            })
            identity = self.journal.setting(db, "identity")
            tokens = self.journal.setting(db, "mis_tokens", {})
            if identity:
                tokens[identity[1]] = identity[2]
            else:
                tokens[self.policy.symbol] = self.policy.token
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
                                     or broker_order["segment"] != "nse_cm" or broker_order["product"] != local["product"]
                                     or broker_order["token"] != tokens.get(local["symbol"])
                                     or broker_order["type"] not in (
                                         {"L", "M", "MKT"} if local["tag"].startswith(EXTERNAL_EXIT_PREFIX) else {"L"})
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
                previous_state = local["state"]
                previous_limit = local["limit_price"]
                previous_executed = sum(value[0] for value in saved.values())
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
                    broker_timestamp = broker_order["timestamp"]
                    if (broker_order["reported_qty"] != executed or (broker_state == "COMPLETE" and executed != 1)
                            or (broker_state == "REJECTED" and executed)):
                        state = "RECONCILE"
                    elif broker_state in ACTIVE and executed:
                        state = "PARTIAL"
                    else:
                        state = broker_state
                    db.execute("""UPDATE orders SET broker_id=?, state=?, broker_state=?, broker_timestamp=?
                                  WHERE order_key=?""",
                               (broker_id, state, broker_state, broker_timestamp, local["order_key"]))
                    candidates = []
                    if (state == "PARTIAL" and
                            (previous_state != "PARTIAL" or executed != previous_executed)):
                        candidates.append(dict(
                            kind="PARTIAL_FILL", source="kotak_order_and_trade_book",
                            original_price=previous_limit, current_price=broker_order["limit"],
                            broker_state=broker_state, broker_timestamp=broker_timestamp,
                            reported_qty=broker_order["reported_qty"], executed_qty=executed,
                            dedupe_key=(f"{local['order_key']}:PARTIAL_FILL:{executed}:"
                                        f"{broker_state}:{broker_timestamp}"),
                        ))
                    if state == "REJECTED" and previous_state != "REJECTED":
                        candidates.append(dict(
                            kind="EXTERNAL_REJECT", source="kotak_order_book",
                            original_price=previous_limit, current_price=broker_order["limit"],
                            broker_state=broker_state, broker_timestamp=broker_timestamp,
                            reported_qty=broker_order["reported_qty"], executed_qty=executed,
                            dedupe_key=f"{local['order_key']}:EXTERNAL_REJECT:{broker_state}:{broker_timestamp}",
                        ))
                    if state == "CANCELLED" and previous_state != "CANCELLED":
                        local_cancel = db.execute(
                            "SELECT 1 FROM actions WHERE order_key=? AND action='cancel'",
                            (local["order_key"],)).fetchone()
                        if not local_cancel:
                            candidates.append(dict(
                                kind="EXTERNAL_CANCEL", source="kotak_order_book",
                                original_price=previous_limit, current_price=broker_order["limit"],
                                broker_state=broker_state, broker_timestamp=broker_timestamp,
                                reported_qty=broker_order["reported_qty"], executed_qty=executed,
                                dedupe_key=(f"{local['order_key']}:EXTERNAL_CANCEL:"
                                            f"{broker_state}:{broker_timestamp}"),
                            ))
                    broker_limit = None
                    if broker_order["limit"] is not None:
                        try:
                            parsed_limit = amount(broker_order["limit"])
                            if parsed_limit > 0:
                                broker_limit = parsed_limit
                        except LiveCheckError:
                            broker_limit = None
                    if broker_limit is not None:
                        pending = db.execute(
                            """SELECT requested_price FROM actions WHERE order_key=? AND action='modify'
                               AND status IN ('SUBMITTING','PENDING','UNKNOWN')""",
                            (local["order_key"],)).fetchone()
                        if pending and pending[0] and amount(pending[0]) == broker_limit:
                            db.execute("UPDATE orders SET limit_price=? WHERE order_key=?",
                                       (pending[0], local["order_key"]))
                            db.execute(
                                "UPDATE actions SET status='CONFIRMED' WHERE order_key=? AND action='modify'",
                                (local["order_key"],))
                            candidates.append(dict(
                                kind="LOCAL_MODIFY_CONFIRMED", source="broker_order_confirmation",
                                original_price=previous_limit, current_price=pending[0],
                                broker_state=broker_state, broker_timestamp=broker_timestamp,
                                reported_qty=broker_order["reported_qty"], executed_qty=executed,
                                dedupe_key=(f"{local['order_key']}:LOCAL_MODIFY_CONFIRMED:"
                                            f"{pending[0]}:{broker_state}:{broker_timestamp}"),
                            ))
                        elif amount(previous_limit) != broker_limit:
                            current_limit = str(broker_limit)
                            db.execute("UPDATE orders SET limit_price=? WHERE order_key=?",
                                       (current_limit, local["order_key"]))
                            candidates.append(dict(
                                kind="EXTERNAL_MODIFY", source="kotak_order_book",
                                original_price=previous_limit, current_price=current_limit,
                                broker_state=broker_state, broker_timestamp=broker_timestamp,
                                reported_qty=broker_order["reported_qty"], executed_qty=executed,
                                dedupe_key=(f"{local['order_key']}:EXTERNAL_MODIFY:"
                                            f"{previous_limit}:{current_limit}:"
                                            f"{broker_state}:{broker_timestamp}"),
                            ))
                    if state in TERMINAL:
                        db.execute("""UPDATE actions SET status='CLOSED' WHERE order_key=?
                                      AND status IN ('PENDING','UNKNOWN','SUBMITTING')""", (local["order_key"],))
                    if candidates:
                        # Defer history fetch outside the write transaction to
                        # avoid blocking journal writes on a slow broker endpoint.
                        pending_history.append((local["order_key"], broker_id, candidates))
                elif local["state"] not in TERMINAL and local["state"] != "SUBMITTING":
                    db.execute("UPDATE orders SET state='UNKNOWN' WHERE order_key=?", (local["order_key"],))
        # Fetch history outside the write transaction so a slow broker endpoint
        # does not block journal writes (including stop requests).
        for order_key, broker_id, candidates in pending_history:
            history = self._order_history_evidence(self.broker, broker_id)
            with self.journal.connect() as db:
                for candidate in candidates:
                    self._record_order_event(db, order_key=order_key, history=history,
                                             recorded_at=now, **candidate)
        return book, positions[self.product], holdings

    def funds(self):
        self.require_live_test()
        with self.journal.connect() as db:
            self.journal.save(db, "funds_failed", True)
        funds = self.broker.funds()
        with self.journal.connect() as db:
            self.journal.save(db, "funds_failed", False)
            self.journal.save(db, "funds", funds)
            self.journal.save(db, "funds_as_of", stamp(self.now()))
        return funds

    def price(self, side, limit):
        if self.product == "MIS" and side == "S":
            # A profitable covered exit can exceed the original entry allocation.
            price = amount(limit)
            if not self.policy.lower <= price <= self.policy.upper or price % self.policy.tick:
                raise LiveCheckError("MIS exit price must be within the reviewed band and on tick.")
            return price.quantize(Decimal("0.01"))
        return self.policy.price(limit)

    def margin(self, side, limit):
        self.require_live_test()
        if side not in {"B", "S"}:
            raise LiveCheckError("A margin preview requires B or S.")
        return self.broker.margin(self.policy.token, side, self.price(side, limit), product=self.product)

    def mis_preflight(self, side, price):
        """Authenticated, order-specific MIS margin and RMS preflight.

        Performs a fresh Kotak RMS margin check for the exact proposed order
        (instrument, side, price, product=MIS) and validates the result:
          * RMS must pass (stat=ok, stCode=200, rmsVldtd=ok, insufFund=0),
          * available margin cash (avlCash) must cover order margin plus charge reserve,
          * full purchase value plus estimated charges must fit the trading budget.

        The RMS pass is preflight evidence that the broker accepted the margin
        calculation for this order at this moment. It is NOT guaranteed order
        acceptance: the broker may still reject at placement time due to market
        conditions, risk limits, or session state.

        This replaces the former daily manual MIS eligibility/cutoff confirmation.
        Eligibility is established per-order through the broker's own RMS check.
        """
        self.require_live_test()
        if self.product != "MIS":
            raise LiveCheckError("MIS preflight is only available for MIS product.")
        if side not in {"B", "S"}:
            raise LiveCheckError("MIS preflight requires B or S.")
        price = self.price(side, price)
        # Read raw RMS evidence directly so we can report the exact rejection reason
        # instead of the generic "Kotak did not validate the margin check."
        evidence = self.broker.margin_evidence(self.policy.token, side, price, product="MIS")
        if not evidence["rms_passed"]:
            raise LiveCheckError(
                f"Kotak RMS margin check rejected: stat={evidence.get('stat')}, "
                f"stCode={evidence.get('stCode')}, rmsVldtd={evidence.get('rmsVldtd')}, "
                f"insufFund={evidence.get('insufFund')}."
            )
        margin_cash = amount(evidence["avlCash"])
        order_margin = amount(evidence["ordMrgn"])
        margin_with_reserve = order_margin + self.policy.fee_reserve

        if side == "B":
            from backend.accounting.charges import estimate_charges
            legs = ("B", "S")
            estimated = sum(amount(estimate_charges(self.product, leg, price)["total"]) for leg in legs)
            if estimated > self.policy.fee_reserve:
                raise LiveCheckError("Increase the reserve to cover estimated transaction charges.")
            if margin_with_reserve > self.policy.budget:
                raise LiveCheckError("MIS margin plus the charge reserve exceeds the trading budget.")
            required = max(price, order_margin) + self.policy.fee_reserve
            if required > self.policy.budget:
                raise LiveCheckError("Full purchase value or required margin plus charge reserve exceeds the trading budget.")

        if margin_cash < margin_with_reserve:
            raise LiveCheckError(
                f"Kotak MIS margin cash (avlCash) INR {margin_cash:.2f} is below "
                f"order margin plus charge reserve INR {margin_with_reserve:.2f}."
            )
        return {
            "available_cash": evidence["avlCash"],
            "order_margin": evidence["ordMrgn"],
            "margin_with_reserve": str(margin_with_reserve),
            "price": str(price),
            "product": "MIS",
            "side": side,
            "rms_passed": True,
        }

    def funding_check(self, side, price):
        price = self.price(side, price)
        margin = self.margin(side, price)
        margin_cash = amount(margin["available_cash"])
        order_margin = amount(margin["order_margin"])
        margin_with_reserve = order_margin + self.policy.fee_reserve
        if side == "B":
            from backend.accounting.charges import estimate_charges
            legs = ("B", "S") if self.product == "MIS" else ("B",)
            estimated = sum(amount(estimate_charges(self.product, leg, price)["total"]) for leg in legs)
            if estimated > self.policy.fee_reserve:
                raise LiveCheckError("Increase the reserve to cover estimated transaction charges.")
        if self.product == "MIS" and side == "B" and margin_with_reserve > self.policy.budget:
            raise LiveCheckError("MIS margin plus the charge reserve exceeds the trading budget.")
        if margin_cash < margin_with_reserve:
            raise LiveCheckError(
                f"Kotak {self.product} margin cash (avlCash) INR {margin_cash:.2f} is below "
                f"order margin plus charge reserve INR {margin_with_reserve:.2f}."
            )
        if side == "B":
            funds = self.funds()
            cash = amount(funds["cash"])
            net = amount(funds["net"])
            # Load operator-verified Neo withdrawable balance for collateral-as-cash check.
            withdrawable_balance = None
            try:
                with self.journal.connect(read_only=True) as db:
                    evidence = self.journal.setting(db, f"cash_evidence:{self.now().astimezone(IST).date().isoformat()}")
                    if evidence:
                        withdrawable_balance = evidence.get("withdrawable")
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                withdrawable_balance = None
            cash_available, cash_source = reconcile_verified_cash(
                funds, margin_cash, withdrawable_balance=withdrawable_balance,
                journal=self.journal, now=self.now,
            )
            required = max(price, order_margin) + self.policy.fee_reserve
            if required > self.policy.budget:
                raise LiveCheckError("Full purchase value or required margin plus charge reserve exceeds the test budget.")
            if cash_available < required:
                # cash_basis is only needed for the diagnostic message on a shortfall.
                _, cash_basis, _ = verified_cash(
                    funds, margin_cash, withdrawable_balance=withdrawable_balance
                )
                collateral = funds.get("collateral")
                collateral_value = funds.get("collateral_value")
                collateral_display = f"INR {amount(collateral):.2f}" if collateral is not None else "Unavailable"
                collateral_value_display = f"INR {amount(collateral_value):.2f}" if collateral_value is not None else "Unavailable"
                raise LiveCheckError(
                    "Limits verifies less cash than the full cost of this one-share order. "
                    "Neo withdrawable cash requires separate reconciliation.\n"
                    f"Reported cash (NotionalCash): INR {cash:.2f}\n"
                    f"Cash balance (CollateralValue): {collateral_value_display}\n"
                    f"Pledged-share collateral (Collateral): {collateral_display}\n"
                    f"Cash before availability caps: INR {cash_basis:.2f}\n"
                    f"Effective cash source: {cash_source}\n"
                    f"Available margin/cash (Net): INR {net:.2f}\n"
                    f"{self.product} margin preview cash (avlCash): INR {margin_cash:.2f}\n"
                    f"Required order margin (ordMrgn): INR {order_margin:.2f}\n"
                    f"Required cash including charge reserve: INR {required:.2f}\n"
                    f"Verified cash shortfall: INR {required - cash_available:.2f}"
                )
            return {**margin, "verified_cash": str(cash_available),
                    "verified_cash_source": cash_source}
        return margin

    @staticmethod
    def _confirm(confirm, message, challenge=None):
        phrase = challenge if challenge is not None else f"AUTHORIZE {secrets.token_hex(3).upper()}"
        if not re.fullmatch(r"AUTHORIZE [A-Z0-9]{6,64}", phrase):
            raise LiveCheckError("Invalid authorization challenge.")
        if confirm(f"{message}\nType {phrase} to proceed: ").strip() != phrase:
            raise LiveCheckError("Manual authorization was not provided.")

    def _inventory_check(self, side, positions, holdings, *, modify=False):
        relevant = [row for row in positions if row["token"] == self.policy.token or row["symbol"] == self.policy.symbol]
        if any(row["symbol"] != self.policy.symbol or row["token"] != self.policy.token or row["net_quantity"] < 0 for row in relevant):
            raise LiveCheckError("The broker positions for the test instrument could not be reconciled.")
        if self.product == "CNC" and side == "B":
            view = self.journal.view()
            if mis_risk(view, self.now())["level"] != "clear":
                raise LiveCheckError("Resolve outstanding MIS exposure before a delivery entry.")
        if self.product == "MIS":
            if len(relevant) > 1 or sum(row["net_quantity"] for row in relevant) != (1 if side == "S" else 0):
                raise LiveCheckError("MIS requires a flat entry or exactly one matching long share for exit.")
            if side == "B":
                view = self.journal.view()
                if mis_risk(view, self.now())["level"] == "urgent":
                    raise LiveCheckError("Reconcile outstanding MIS exposure before a new entry.")
                if holdings[0] or any(row["net_quantity"] for row in positions) or any(
                        row["net_quantity"] for row in view["positions"] if row["token"] == self.policy.token):
                    raise LiveCheckError("Resolve existing inventory before the MIS test.")
            return
        held, sellable = holdings
        if side == "B" and not modify and (held or any(row["net_quantity"] != 0 for row in relevant)):
            raise LiveCheckError("Use a test instrument with no existing holdings or net position.")
        if side == "S" and (held != 1 or sellable != 1):
            raise LiveCheckError("Kotak has not confirmed exactly one settled share is sellable.")
        if side == "S" and not self.policy.sell_settlement_confirmed:
            raise LiveCheckError("Confirm delivery settlement in Kotak Neo before selling.")

    def _entry_window(self, side):
        today = self.now().astimezone(IST).date()
        if self.product == "MIS" and self.now().astimezone(IST).time() >= min(
                self.policy.mis_broker_cutoff, MIS_BROKER_CUTOFF):
            raise LiveCheckError("MIS broker cutoff reached. Check orders and resolve exposure directly in Kotak.")
        if self.product == "MIS" and side == "B":
            # Session date must match today's trading date; MIS eligibility is validated
            # order-specifically via authenticated RMS margin preflight (see mis_preflight),
            # not as a daily blanket confirmation.
            if self.policy.session_date != today:
                raise LiveCheckError(
                    f"MIS policy session date is {self.policy.session_date.isoformat()}, not today {today.isoformat()}. "
                    "Set the session date to today's NSE trading date before trading."
                )
            if (self.now().astimezone(IST).time() >= MIS_ENTRY_END
                    or self.policy.closes <= MIS_ESCALATE):
                raise LiveCheckError("MIS entry cutoff or insufficient supervised exit window.")

    def fresh_quote(self):
        try:
            updated, bid, ask = read_rest_depth(self.broker, self.policy.token)
        except QuoteCheckError as exc:
            raise LiveCheckError(f"Kotak quote depth unavailable: {exc}") from None
        except (KeyError, TypeError, ValueError, OverflowError, OSError, DecimalException) as exc:
            raise LiveCheckError(f"Kotak quote payload is incomplete or invalid ({type(exc).__name__}).") from None
        age = (self.now() - updated).total_seconds()
        if not 0 <= age <= 60:
            raise LiveCheckError(
                f"Kotak quote is stale ({max(0, age):.0f}s old). Get a fresh quote during market hours."
            )
        if updated.astimezone(IST).date() != self.policy.session_date:
            raise LiveCheckError(
                f"Kotak quote belongs to {updated.astimezone(IST).date().isoformat()}, not the reviewed "
                f"session date {self.policy.session_date.isoformat()}."
            )
        return {"bid": str(bid[0]), "ask": str(ask[0]), "quote_time": updated.astimezone(IST).isoformat()}

    def _placement_checks(self, side, price, *, modify_id=None, require_quote=False):
        self._entry_window(side)
        book, positions, holdings = self.refresh()
        if any((row["symbol"] == self.policy.symbol or row["token"] == self.policy.token)
               and row["order_id"] != modify_id and row["status"] not in TERMINAL for row in book):
            raise LiveCheckError("Resolve the broker's open or unknown orders for this instrument first.")
        self.broker.verify_instrument(self.policy.symbol, self.policy.token, self.policy.tick)
        self._inventory_check(side, positions, holdings, modify=modify_id is not None)
        if self.product == "MIS":
            # Authenticated, order-specific MIS margin/RMS preflight for the exact proposed order.
            # This replaces the former daily manual eligibility confirmation.
            self.mis_preflight(side, price)
        details = self.funding_check(side, price)
        if side == "S":
            with self.journal.connect() as db:
                self._check_prior_buy(db, self.now().astimezone(IST).date().isoformat())
        if require_quote or side == "S" or self.product == "MIS":
            details.update(self.fresh_quote())
        return details

    def _check_prior_buy(self, db, day):
        buys = db.execute("""SELECT o.order_key, o.trade_date, SUM(f.quantity) AS qty FROM orders o JOIN fills f
                            ON f.order_key=o.order_key WHERE o.side='B' AND o.state IN ('COMPLETE','CANCELLED')
                            AND o.product=? AND o.symbol=? AND (o.product='CNC' OR o.trade_date=?)
                            AND (o.product='CNC' OR NOT EXISTS (
                                SELECT 1 FROM orders s WHERE s.entry_order_key=o.order_key
                                AND s.state IN ('COMPLETE','CANCELLED')
                                AND (SELECT COALESCE(SUM(quantity),0) FROM fills WHERE order_key=s.order_key)=1))
                            GROUP BY o.order_key""", (self.product, self.policy.symbol, day)).fetchall()
        if len(buys) != 1 or buys[0]["qty"] != 1:
            raise LiveCheckError("A verified matching one-share buy is required.")
        buy = buys[0]
        if self.product == "CNC" and buy["trade_date"] >= day:
            raise LiveCheckError("A verified test buy from an earlier India trading date is required.")
        return buy["order_key"]

    def _new_intent_check(self, db, side, day, price):
        self._entry_window(side)
        if self.journal.setting(db, "halted", False):
            raise LiveCheckError("Emergency stop is active.")
        if self.product == "CNC" and db.execute("SELECT 1 FROM orders WHERE side=? AND product='CNC'",
                                               (side,)).fetchone():
            raise LiveCheckError("This test already has an intent for that side. Reconcile it; never resubmit.")
        if db.execute("SELECT 1 FROM orders WHERE state NOT IN ('COMPLETE','CANCELLED','REJECTED')").fetchone():
            raise LiveCheckError("An earlier order must be reconciled first.")
        if side == "B":
            capital = self.journal.capital(db, day, self.policy.budget, self.policy.fee_reserve,
                                           mis_daily_limit=self.policy.mis_daily_entry_limit)
            # Reusable capital already reflects open reservations, deployed lots and
            # realized P&L. Cumulative daily spending is displayed separately and
            # never double-counted against closed positions.
            if price + self.policy.fee_reserve > capital["reusable_capital"]:
                raise LiveCheckError("Order exceeds the remaining daily capital allocation.")
            # Enforce the cumulative daily spending cap separately. A completed
            # trade releases reusable capital but must not enable a second buy
            # when the two buys and their reserves together exceed the daily
            # allocation. All reserves committed for the day are included
            # (both open and completed) so that prior entries' reserves are
            # counted even after they are released from the open-order total.
            cumulative_after = (capital["cumulative_daily_spending"]
                                + capital["cumulative_reserve"]
                                + price + self.policy.fee_reserve)
            if cumulative_after > capital["allocated"]:
                raise LiveCheckError(
                    "Cumulative daily spending plus this order and its reserve exceeds the daily allocation."
                )
            if self.product == "MIS" and capital["deployed"]:
                raise LiveCheckError("Resolve earlier deployed capital before another MIS test.")
            if self.product == "MIS":
                entries = capital["mis_entries_today"]
                if entries >= self.policy.mis_daily_entry_limit:
                    raise LiveCheckError("The MIS daily entry limit has been reached.")
                return entries
        else:
            entry = self._check_prior_buy(db, day)
            if self.product == "MIS":
                if db.execute("SELECT 1 FROM orders WHERE entry_order_key=?", (entry,)).fetchone():
                    raise LiveCheckError("This MIS entry already has an exit intent. Reconcile it before acting.")
                return entry

    def preview(self, action, limit=None, order_id=None):
        if action not in {"buy", "sell", "modify", "cancel"}:
            raise LiveCheckError("Unknown order action.")
        self.preflight(mutation=True)
        amend = action in {"modify", "cancel"}
        if amend:
            if not order_id:
                raise LiveCheckError("Select a broker order.")
            self.refresh()
            with self.journal.connect() as db:
                row = db.execute("SELECT * FROM orders WHERE broker_id=? AND product=?",
                                 (order_id, self.product)).fetchone()
                if row is None or row["symbol"] != self.policy.symbol or row["state"] not in ACTIVE:
                    raise LiveCheckError("A matching active broker order is required.")
                if db.execute("SELECT 1 FROM actions WHERE order_key=? AND action=?",
                              (row["order_key"], action)).fetchone():
                    raise LiveCheckError("Reconcile this previously requested action.")
                if action == "modify" and (row["state"] == "PARTIAL" or self.journal.setting(db, "halted", False)):
                    raise LiveCheckError("A fill or emergency stop blocks modification.")
                side = row["side"]
        else:
            if order_id:
                raise LiveCheckError("A new order cannot include an existing order ID.")
            side = "B" if action == "buy" else "S"
        price = self.price(side, limit) if action != "cancel" else None
        result = {"product": self.product, "action": action, "symbol": self.policy.symbol, "side": side,
                  "quantity": 1, "order_id": order_id, "limit": str(price) if price is not None else None,
                  "budget": str(self.policy.budget), "fee_reserve": str(self.policy.fee_reserve),
                  "bid": None, "ask": None, "quote_time": None, "available_cash": None, "order_margin": None}
        if price is not None:
            result.update(self._placement_checks(side, price, modify_id=order_id, require_quote=True))
            with self.journal.connect() as db:
                day = self.now().astimezone(IST).date().isoformat()
                if not amend:
                    intent_binding = self._new_intent_check(db, side, day, price)
                    if intent_binding is not None:
                        result["intent_binding"] = intent_binding
                elif side == "B":
                    capital = self.journal.capital(db, day, self.policy.budget, self.policy.fee_reserve,
                                                   exclude_order=row["order_key"])
                    if price + self.policy.fee_reserve > capital["remaining"]:
                        raise LiveCheckError("Modification exceeds the remaining daily capital allocation.")
        return result

    def place(self, side, limit, confirm, *, challenge=None, expected_binding=None):
        if side not in {"B", "S"}:
            raise LiveCheckError("Only one-share cash buys and covered sells are supported.")
        reviewed_mis_order = self.product == "MIS" and challenge is not None
        if not reviewed_mis_order:
            self.preflight(mutation=True)
        price = self.price(side, limit)
        with self.journal.connect() as db:
            if self.journal.setting(db, "halted", False):
                raise LiveCheckError("Emergency stop is active.")
        preview = self._placement_checks(side, price)
        # Dashboard MIS orders already have a separate preview. Recheck broker state
        # once at confirmation, with the mandatory IP check closest to placement.
        if reviewed_mis_order:
            self.preflight(mutation=True)
            self.fresh_quote()
        quote = (f"; bid INR {preview['bid']}, ask INR {preview['ask']}, quote {preview['quote_time']}"
                 if "bid" in preview else "")
        self._confirm(confirm, f"REAL NSE {self.product} LIMIT {'BUY' if side == 'B' else 'SELL'} 1 "
                      f"{self.policy.symbol} at INR {price}; budget INR {self.policy.budget}; "
                      f"charge reserve INR {self.policy.fee_reserve}{quote}", challenge)
        if not reviewed_mis_order:
            self.preflight(mutation=True)
            self._placement_checks(side, price, require_quote=challenge is not None)
            self.preflight(mutation=True)
        tag = TAG_PREFIX + secrets.token_hex(6).upper()
        now = self.now()
        with self.journal.connect() as db:
            day = now.astimezone(IST).date().isoformat()
            binding = self._new_intent_check(db, side, day, price)
            if expected_binding is not None and binding != expected_binding:
                raise LiveCheckError("The MIS journal changed. Preview the exact action again.")
            entry = binding if self.product == "MIS" and side == "S" else None
            db.execute("""INSERT INTO orders (order_key,tag,symbol,side,limit_price,original_limit_price,
                          submitted_at,trade_date,state,product,entry_order_key)
                          VALUES (?,?,?,?,?,?,?,?,'SUBMITTING',?,?)""",
                       (tag, tag, self.policy.symbol, side, str(price), str(price),
                        stamp(now), day, self.product, entry))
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
            response = self.broker.place(self.policy.symbol, side, price, tag, product=self.product)
        except Exception:
            response = None
        broker_id = str(response.get("nOrdNo", "")) if isinstance(response, dict) else ""
        accepted = (isinstance(response, dict) and str(response.get("stat", "")).lower() == "ok"
                    and re.fullmatch(r"[0-9]{1,30}", broker_id))
        with self.journal.connect() as db:
            # Keep any broker evidence that a concurrent refresh obtained.
            db.execute("""UPDATE orders SET broker_id=?, state=? WHERE order_key=? AND state='SUBMITTING'""",
                       (broker_id if accepted else None, "RECEIVED" if accepted else "UNKNOWN", tag))
        # A trade action changes cash; invalidate today's cash reconciliation so the next
        # funding check recomputes verified cash against fresh broker data.
        try:
            with self.journal.connect() as db:
                self.journal.invalidate_cash_reconciliation(
                    db, now.astimezone(IST).date().isoformat()
                )
        except (OSError, sqlite3.Error):
            pass
        if not accepted:
            raise LiveCheckError("Placement is unverified. Reconcile by saved tag; do not retry the order.")
        return broker_id

    def amend(self, order_id, action, confirm, limit=None, *, challenge=None,
              reviewed_state=None, reviewed_limit=None, reviewed_timestamp=None):
        if action not in {"modify", "cancel"} or not re.fullmatch(r"[0-9]{1,30}", order_id):
            raise LiveCheckError("Choose a known test order and a modify or cancel action.")
        self.preflight(mutation=True)
        with self.journal.connect() as db:
            target = db.execute("SELECT side FROM orders WHERE broker_id=? AND product=? AND symbol=?",
                                (order_id, self.product, self.policy.symbol)).fetchone()
        if not target:
            raise LiveCheckError("Only a reconciled pending test order can be modified or cancelled.")
        price = self.price(target["side"], limit) if action == "modify" else None
        details = f"REAL {action.upper()} of Kotak order {order_id}" + (f" at INR {price}" if price else "")
        self._confirm(confirm, details, challenge)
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
            # Verify the exact reviewed state after refresh to detect external
            # changes between the confirm-check and this point.
            if reviewed_state is not None and str(row["state"]) != str(reviewed_state):
                raise LiveCheckError("The order state changed after review. Reconcile before acting.")
            if reviewed_limit is not None and str(row["limit_price"]) != str(reviewed_limit):
                raise LiveCheckError("The order limit changed after review. Review the action again.")
            if (reviewed_timestamp is not None
                    and row["broker_timestamp"] is not None
                    and str(row["broker_timestamp"]) != str(reviewed_timestamp)):
                raise LiveCheckError("The order was modified at the broker after review. Review the action again.")
            key, side = row["order_key"], row["side"]
        if price is not None:
            self._placement_checks(side, price, modify_id=order_id, require_quote=challenge is not None)
        self.preflight(mutation=True)
        with self.journal.connect() as db:
            # Final pre-submit check: re-read the order and verify all reviewed
            # fields immediately before reserving the amendment for submission.
            fresh = db.execute("SELECT state, limit_price, broker_timestamp FROM orders WHERE order_key=?", (key,)).fetchone()
            if (fresh["state"] not in ACTIVE or
                    (action == "modify" and (fresh["state"] == "PARTIAL" or self.journal.setting(db, "halted", False)))):
                raise LiveCheckError("The order changed or emergency stop is active.")
            if reviewed_state is not None and str(fresh["state"]) != str(reviewed_state):
                raise LiveCheckError("The order state changed after review. Reconcile before acting.")
            if reviewed_limit is not None and str(fresh["limit_price"]) != str(reviewed_limit):
                raise LiveCheckError("The order limit changed after review. Review the action again.")
            if (reviewed_timestamp is not None
                    and fresh["broker_timestamp"] is not None
                    and str(fresh["broker_timestamp"]) != str(reviewed_timestamp)):
                raise LiveCheckError("The order was modified at the broker after review. Review the action again.")
            if db.execute("SELECT 1 FROM actions WHERE order_key=? AND action=?", (key, action)).fetchone():
                raise LiveCheckError("This action was already submitted. Reconcile before any manual recovery.")
            if db.execute("SELECT 1 FROM actions WHERE order_key=? AND status='SUBMITTING'", (key,)).fetchone():
                raise LiveCheckError("Another order action is still being submitted.")
            if action == "modify":
                self._entry_window(side)
            if action == "modify" and side == "B":
                day = self.now().astimezone(IST).date().isoformat()
                capital = self.journal.capital(db, day, self.policy.budget, self.policy.fee_reserve, exclude_order=key)
                if price + self.policy.fee_reserve > capital["remaining"]:
                    raise LiveCheckError("Modification exceeds the remaining daily capital allocation.")
                # Apply the cumulative daily spending cap to amendments too.
                # The amended order is excluded from capital(), so count it once
                # in the cumulative total alongside all other day's commitments.
                cumulative_after = (capital["cumulative_daily_spending"]
                                    + capital["cumulative_reserve"]
                                    + price + self.policy.fee_reserve)
                if cumulative_after > capital["allocated"]:
                    raise LiveCheckError(
                        "Cumulative daily spending plus this modification and its reserve exceeds the daily allocation."
                    )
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
        # An order action changes cash; invalidate today's cash reconciliation so the next
        # funding check recomputes verified cash against fresh broker data.
        try:
            day = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect() as db:
                self.journal.invalidate_cash_reconciliation(db, day)
        except (OSError, sqlite3.Error):
            pass
        if not acknowledged:
            raise LiveCheckError("Order action is unverified. Check the broker before taking further action.")
