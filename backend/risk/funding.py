"""Verified cash and daily evidence reconciliation."""

import sqlite3
from decimal import Decimal

from backend.core.market_time import IST, stamp, utc_now
from backend.brokers.kotak.client import LiveCheckError, amount


def verified_cash(funds, *availability, withdrawable_balance=None):
    """Verify independent cash evidence and cap it by fresh broker limits."""
    cash = amount(funds["cash"])
    net = amount(funds["net"])
    collateral_raw = funds.get("collateral")
    collateral = amount(collateral_raw) if collateral_raw is not None else None
    if collateral is not None and collateral < 0:
        raise LiveCheckError("Kotak returned negative pledged collateral.")
    cap = net if collateral is None else min(net, net - collateral)
    pay_in, pay_out, margin_used = (funds.get(key) for key in ("pay_in", "pay_out", "margin_used"))
    complete_adjustments = all(value is not None for value in (pay_in, pay_out, margin_used))
    basis, source = cash, "notional_cash"
    if complete_adjustments and amount(pay_in) > 0:
        basis = max(cash, amount(pay_in) + min(cash, 0))
        source = "pay_in"
    basis -= amount(pay_out or "0") + amount(margin_used or "0")

    balance = funds.get("collateral_value")
    if (cash == 0 and collateral is not None and complete_adjustments
            and balance is not None and amount(balance) > 0 and withdrawable_balance is not None):
        gross = amount(balance)
        adjusted = gross + amount(pay_in) - amount(pay_out) - amount(margin_used)
        observed = amount(withdrawable_balance)
        # Independently corroborate the cash component and the broker's formula.
        # The adjusted value is already net of used margin and withdrawals.
        if observed in {gross, adjusted} and adjusted == net - collateral:
            basis = adjusted
            source = "collateral_verified"

    return basis, max(Decimal(0), min(basis, cap, *availability)), source


def _norm(value):
    if value is None:
        return None
    try:
        return amount(value)
    except LiveCheckError:
        return value


def _funds_snapshot(funds, avl_cash):
    """Normalized broker Limits values used to decide whether a cached reconciliation is still valid."""
    return {
        "funding_rule": 2,
        "cash": funds.get("cash"),
        "collateral_value": funds.get("collateral_value"),
        "net": funds.get("net"),
        "collateral": funds.get("collateral"),
        "pay_in": funds.get("pay_in"),
        "pay_out": funds.get("pay_out"),
        "margin_used": funds.get("margin_used"),
        "avlCash": str(avl_cash) if avl_cash is not None else None,
    }


def _snapshot_still_valid(record, funds, avl_cash, withdrawable_balance):
    if record is None or record.get("invalidated"):
        return False
    snap = record.get("funds_snapshot") or {}
    current = _funds_snapshot(funds, avl_cash)
    for key in current:
        if _norm(snap.get(key)) != _norm(current[key]):
            return False
    return _norm(snap.get("withdrawable_balance")) == _norm(withdrawable_balance)


def reconcile_verified_cash(funds, *availability, withdrawable_balance=None, journal=None, now=None):
    """Return (cash_available: Decimal, source: str), persisted and revalidated against fresh broker data.

    The verified-cash result is reconciled per India trading day. A cached result is reused only
    when the fresh broker funds snapshot matches the persisted snapshot and nothing has
    invalidated it (no trade, deposit, withdrawal or collateral change). Otherwise it is
    recomputed from fresh broker data and persisted. Verified cash never substitutes for Net.
    """
    if now is None:
        now = utc_now()
    if callable(now):
        now = now()
    day = now.astimezone(IST).date().isoformat()
    avl_cash = amount(availability[0]) if availability else None

    record = None
    if journal is not None:
        try:
            with journal.connect(read_only=True) as db:
                record = journal.load_cash_reconciliation(db, day)
        except (OSError, sqlite3.Error):
            record = None

    if _snapshot_still_valid(record, funds, avl_cash, withdrawable_balance):
        return amount(record["verified_cash"]), record["source"]

    verified_args = ([avl_cash] if avl_cash is not None else [])
    cash_basis, cash_available, source = verified_cash(
        funds, *verified_args, withdrawable_balance=withdrawable_balance
    )
    if journal is not None:
        try:
            with journal.connect() as db:
                journal.save_cash_reconciliation(db, day, {
                    "verified_cash": str(cash_available),
                    "source": source,
                    "funds_snapshot": _funds_snapshot(funds, avl_cash),
                    "withdrawable_balance": withdrawable_balance,
                    "avlCash": str(avl_cash) if avl_cash is not None else None,
                    "recorded_at": stamp(now),
                    "invalidated": False,
                })
        except (OSError, sqlite3.Error):
            pass
    return cash_available, source
