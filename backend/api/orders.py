"""Single-use dashboard authorization bound to one reviewed broker action."""

import hmac
import os
import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from backend.accounting.charges import estimate_charges
from backend.brokers.kotak.client import LiveCheckError, amount
from backend.core.market_time import IST, NSE_CALENDAR
from backend.risk.policy import Mode, Policy
from backend.execution.live.engine import SupervisedExecution


def writes_enabled():
    return os.environ.get("NIGHT_TRADER_ENABLE_LIVE_TEST") == "YES"


def mis_session_policy(policy, now):
    day = now.astimezone(IST).date()
    if day.year != 2026 or not NSE_CALENDAR.is_trading_day(day):
        raise LiveCheckError("No verified regular NSE cash session for today's IST date.")
    return replace(policy, session_date=day)


@dataclass(frozen=True)
class Review:
    identifier: str
    challenge: str
    expires: datetime
    policy: Policy
    product: str
    action: str
    limit: str | None
    order_id: str | None
    intent_binding: int | str | None = None
    # Bind the review to the broker order's state at preview time. If any
    # reviewed field changes between preview and confirmation (e.g. a Kotak-side
    # limit modification), the approval is rejected.
    reviewed_limit: str | None = None
    reviewed_status: str | None = None
    reviewed_timestamp: str | None = None


def execution(service, product, symbol=None):
    if not writes_enabled():
        raise LiveCheckError("Dashboard broker writes are disabled on this server.")
    policy = service._policy()
    if service._session is None or service._session.policy != policy:
        raise LiveCheckError("Sign in with the current instrument policy before reviewing an order.")
    gateway = service._session.connect(prompt=False)
    if symbol and symbol != policy.symbol:
        if product != "MIS" or not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9&_-]{1,30}-EQ", symbol):
            raise LiveCheckError("Choose a reviewed MIS equity.")
        path = service.policy_path.parent / "mis" / (symbol + ".json")
        if not path.is_file():
            raise LiveCheckError("A separate reviewed MIS policy is required for this symbol.")
        selected = Policy.from_file(path)
        selected.validate()
        if (selected.symbol != symbol or selected.static_ip != policy.static_ip
                or selected.budget != policy.budget or selected.token == policy.token
                or not selected.instrument_confirmed):
            raise LiveCheckError("MIS instrument policy conflicts with the account policy.")
        gateway.verify_instrument(symbol, selected.token, selected.tick)
        with service.journal.connect() as db:
            identity = service.journal.setting(db, "identity")
            if not identity or identity[1:3] != [policy.symbol, policy.token]:
                raise LiveCheckError("Account journal mismatch.")
            tokens = service.journal.setting(db, "mis_tokens", {})
            if any((s == symbol) != (t == selected.token) for s,t in tokens.items()):
                raise LiveCheckError("Conflicting historical instrument mapping.")
            tokens[symbol] = selected.token
            service.journal.save(db, "mis_tokens", tokens)
        policy = replace(selected, mis_daily_entry_limit=policy.mis_daily_entry_limit)
    now = service.now()
    if product == "MIS":
        policy = mis_session_policy(policy, now)
    day = now.astimezone(IST).date().isoformat()
    with service.journal.connect(read_only=True) as db:
        allocation = service.journal.setting(db, f"live_budget:{day}", str(policy.budget))
    return SupervisedExecution(gateway, service.journal, replace(policy, budget=amount(allocation)),
                               mode=Mode.LIVE_TEST, armed=True, now=service.now, product=product)


def preview(service, payload):
    with service._lock:
        service.review = None
        product, action = payload.get("product"), payload.get("action")
        if product not in ("CNC", "MIS") or action not in ("buy", "sell", "modify", "cancel"):
            raise LiveCheckError("Select CNC or MIS and a supported manual action.")
        limit, order_id = payload.get("limit"), payload.get("order_id")
        if set(payload) - {"product", "action", "limit", "order_id", "symbol"}:
            raise LiveCheckError("Unexpected order fields.")
        if action != "cancel":
            if not isinstance(limit, str) or not re.fullmatch(r"[0-9]{1,9}(?:[.][0-9]{1,2})?", limit):
                raise LiveCheckError("Enter a limit price in rupees with up to two decimal places.")
        elif limit is not None:
            raise LiveCheckError("A cancellation has no new limit.")
        if action in ("modify", "cancel"):
            if not isinstance(order_id, str) or not re.fullmatch(r"[0-9]{1,30}", order_id):
                raise LiveCheckError("Choose a journal order.")
        elif order_id is not None:
            raise LiveCheckError("Unexpected order ID.")
        engine = execution(service, product, payload.get("symbol"))
        if action != "cancel":
            service._session.require_reconciled_session()
        details = engine.preview(action, limit=limit, order_id=order_id)
        side = details["side"]
        reviewed_limit = reviewed_status = reviewed_timestamp = None
        if order_id:
            rows = service.journal.view()["mis_orders" if product == "MIS" else "orders"]
            current = next(row for row in rows if row["broker_id"] == order_id)
            details["existing_limit"] = current["limit_price"]
            # Bind the review to the broker order's current state so an external
            # modification between preview and confirmation is detected.
            reviewed_limit = current["limit_price"]
            reviewed_status = current["state"]
            reviewed_timestamp = current.get("broker_timestamp")
        if limit is not None:
            fees = estimate_charges(product, side, amount(limit))
            details.update({f"estimated_{key}": fees[key] for key in ("brokerage", "dp", "gst", "stt", "exchange", "sebi", "stamp")})
            details.update(estimated_charges=fees["total"], estimated_cash_flow=fees["net_proceeds"],
                           fee_assumptions=fees["assumptions"])
            if side == "B":
                details["estimated_total_cost"] = str(-amount(fees["net_proceeds"]))
        review = Review(secrets.token_urlsafe(24), "AUTHORIZE " + secrets.token_hex(4).upper(),
                        service.now() + timedelta(seconds=45), engine.policy, product, action, limit, order_id,
                        details.pop("intent_binding", None),
                        reviewed_limit=reviewed_limit, reviewed_status=reviewed_status,
                        reviewed_timestamp=reviewed_timestamp)
        summary = f"REAL {action.upper()} · NSE {product} · {side} 1 {engine.policy.symbol}"
        if order_id:
            summary += f" · order {order_id}"
        if limit:
            summary += f" · limit INR {limit}"
        service.review = review
        return {"preview_id": review.identifier, "challenge": review.challenge,
                "expires_at": review.expires.isoformat(), "summary": summary,
                "details": {k: str(v) for k, v in details.items() if v is not None}}


def confirm(service, payload):
    with service._lock:
        review, service.review = service.review, None
        supplied = payload.get("confirmation")
        if (review is None or set(payload) != {"preview_id", "confirmation"}
                or payload.get("preview_id") != review.identifier or service.now() >= review.expires
                or not isinstance(supplied, str) or not supplied.isascii()
                or not hmac.compare_digest(supplied, review.challenge)):
            raise LiveCheckError("Confirmation expired or did not match. Review the exact action again.")
        engine = execution(service, review.product, review.policy.symbol)
        if engine.policy != review.policy:
            raise LiveCheckError("Policy or budget changed. Review the action again.")
        if review.action != "cancel":
            service._session.require_reconciled_session()

        def authorization(_prompt):
            if service.now() >= review.expires:
                raise LiveCheckError("Review expired during broker checks. Preview again.")
            return supplied

        if review.action in ("buy", "sell"):
            order_id = engine.place("B" if review.action == "buy" else "S", review.limit,
                                    authorization, challenge=review.challenge, expected_binding=review.intent_binding)
        else:
            # For modify/cancel, refresh broker state first so we can detect
            # external changes between preview and confirmation.
            engine.refresh()
            with service.journal.connect() as db:
                row = db.execute("SELECT limit_price, state, broker_timestamp FROM orders WHERE broker_id=?",
                                 (review.order_id,)).fetchone()
            if row is None:
                raise LiveCheckError("The order is no longer in the journal. Reconcile before acting.")
            if review.reviewed_limit is not None and str(row["limit_price"]) != str(review.reviewed_limit):
                raise LiveCheckError("The order limit changed after review. Review the action again.")
            if review.reviewed_status is not None and str(row["state"]) != str(review.reviewed_status):
                raise LiveCheckError("The order state changed after review. Reconcile before acting.")
            if (review.reviewed_timestamp is not None
                    and row["broker_timestamp"] is not None
                    and str(row["broker_timestamp"]) != str(review.reviewed_timestamp)):
                raise LiveCheckError("The order was modified at the broker after review. Review the action again.")
            order_id = review.order_id
            engine.amend(order_id, review.action, authorization, limit=review.limit,
                         challenge=review.challenge, reviewed_state=review.reviewed_status,
                         reviewed_limit=review.reviewed_limit,
                         reviewed_timestamp=review.reviewed_timestamp)
        message = f"Broker acknowledged {review.action} for order {order_id}."
        try:
            engine.refresh()
            service._session.mark_reconciled()
        except Exception:
            return {"message": message + " Sync failed. Check Kotak and refresh before any further action."}
        return {"message": message + " Check the order status and confirmed fills below."}
