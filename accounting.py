"""NSE cash estimates and reconciliation of the supervised CNC journal."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

PAISE = Decimal("0.01")


def money(value):
    return str(value.quantize(PAISE, rounding=ROUND_HALF_UP))


def number(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Expected a finite INR amount.") from exc
    if not amount.is_finite() or abs(amount) > 10**12:
        raise ValueError("Expected a finite INR amount.")
    return amount


def estimate_charges(product, side, price, quantity=1):
    """One regular NSE cash execution. Rates and assumptions are in docs/architecture/accounting.md."""
    if product not in ("CNC", "MIS") or side not in ("B", "S"):
        raise ValueError("Use CNC or MIS and B or S.")
    price = number(price)
    if type(quantity) is not int or not 1 <= quantity <= 10**7 or price <= 0:
        raise ValueError("Expected positive price and whole share quantity.")
    turnover = price * quantity
    delivery = product == "CNC"
    sell = side == "S"
    dp = max(Decimal(20), turnover * Decimal("0.0004")) if delivery and sell else Decimal(0)
    exchange = turnover * Decimal("0.0000307")
    sebi = turnover * Decimal("0.000001")
    gst = (dp + exchange + sebi) * Decimal("0.18")
    stt = turnover * Decimal("0.001") if delivery else turnover * Decimal("0.00025") if sell else Decimal(0)
    stamp = Decimal(0) if sell else turnover * Decimal("0.00015" if delivery else "0.00003")
    fees = dict(brokerage=Decimal(0), dp=dp, exchange=exchange, sebi=sebi, gst=gst, stt=stt, stamp=stamp)
    total = sum(fees.values())
    return {
        **{key: money(value) for key, value in fees.items()},
        "total": money(total),
        "net_proceeds": money((turnover if sell else -turnover) - total),
        "assumptions": ("Estimated Trade Free API brokerage ₹0. Delivery sells assume a ₹20 minimum DP fee. "
                        "Includes GST and statutory levies. Daily rounding, separate depository fees, "
                        "account tariffs and broker square-off fees can change actual charges."),
    }


def _pair(orders, product="CNC"):
    if len(orders) != 2 or {o["side"] for o in orders} != {"B", "S"}:
        return None
    buy, sell = sorted(orders, key=lambda o: o["side"])
    valid_dates = (buy["trade_date"] == sell["trade_date"] if product == "MIS"
                   else buy["trade_date"] < sell["trade_date"])
    if buy["symbol"] != sell["symbol"] or not valid_dates:
        return None
    for order in (buy, sell):
        if (order["state"] != "COMPLETE" or order.get("broker_state") != "COMPLETE"
                or len(order["fills"]) != 1 or order["fills"][0]["quantity"] != 1
                or not order["fills"][0]["fill_id"] or number(order["fills"][0]["price"]) <= 0):
            return None
    return buy, sell


def reconcile_cnc(view):
    """Classify the last broker snapshot without clearing raw quantities or authorizing an order."""
    orders = [o for o in view.get("orders", []) if o.get("product", "CNC") == "CNC"]
    result = dict(state="OPEN", message="Awaiting a matched delivery buy and sell.",
                  matched_quantity=0, gross_pnl=None, actual_charges=None, net_pnl=None,
                  estimated_charges=None, estimated_net_pnl=None)
    pair = _pair(orders)
    if not pair:
        if any(o["side"] == "S" for o in orders):
            result.update(state="REVIEW", message="Check the sell status and matching delivery fills.")
        return result
    buy, sell = pair
    fills = [order["fills"][0] for order in pair]
    gross = number(fills[1]["price"]) - number(fills[0]["price"])
    estimate = sum(number(estimate_charges("CNC", order["side"], order["fills"][0]["price"])["total"])
                   for order in pair)
    result.update(matched_quantity=1, gross_pnl=money(gross), estimated_charges=money(estimate),
                  estimated_net_pnl=money(gross - estimate), state="REVIEW",
                  message="The fills match. Check the latest broker holdings and positions for discrepancies.")
    if all(fill.get("charges") is not None for fill in fills):
        charges = sum(number(fill["charges"]) for fill in fills)
        result.update(actual_charges=money(charges), net_pnl=money(gross - charges))
    holding = view.get("test_holding") or {}
    if (holding.get("symbol") != buy["symbol"] or not view.get("positions_as_of")
            or not isinstance(view.get("positions"), list)):
        return result
    positions = [p["net_quantity"] for p in view["positions"]
                 if p["symbol"] == buy["symbol"] and p.get("product", "CNC") == "CNC"]
    if holding.get("quantity") == holding.get("sellable") == 0 and all(q == 0 for q in positions):
        result.update(state="FLAT", message="The last broker sync showed zero holdings and zero CNC position.")
    elif holding.get("quantity") == 1 and positions == [-1]:
        result.update(state="DELIVERY_OFFSET",
                      message="The completed delivery sale accounts for the −1 CNC row against one holding. "
                              "The matched trades leave zero shares. Await a later sync for settlement. "
                              "Keep the broker quantities visible and avoid another exit.")
    return result


def _mis_pairs(orders):
    for day in sorted({row["trade_date"] for row in orders}, reverse=True):
        daily = [row for row in orders if row["trade_date"] == day]
        entries = {row.get("order_key"): row for row in daily if row["side"] == "B"}
        for sell in (row for row in daily if row["side"] == "S"):
            entry = sell.get("entry_order_key")
            if entry is None:
                # Read-only views of old databases may predate the migration.
                pair = _pair(daily, "MIS")
            else:
                pair = _pair([entries[entry], sell], "MIS") if entry in entries else None
            if pair:
                yield day, pair


def reconcile_mis(view):
    results = []
    orders = view.get("mis_orders", [])
    for day, pair in _mis_pairs(orders):
        buy, sell = [order["fills"][0] for order in pair]
        gross = number(sell["price"]) - number(buy["price"])
        estimate = sum(number(estimate_charges("MIS", order["side"], order["fills"][0]["price"])["total"])
                       for order in pair)
        charges = None
        if all(fill.get("charges") is not None for fill in (buy, sell)):
            charges = number(buy["charges"]) + number(sell["charges"])
        results.append({"trade_date": day, "symbol": pair[0]["symbol"], "gross_pnl": money(gross),
                        "estimated_charges": money(estimate),
                        "estimated_net_pnl": money(gross - estimate),
                        "actual_charges": money(charges) if charges is not None else None,
                        "net_pnl": money(gross - charges) if charges is not None else None})
    return results


def record_statement_charges(journal, *, buy_fill, sell_fill, buy_note, sell_note, ledger_extra, ledger_net,
                             product="CNC", trade_date=None):
    """Record operator-checked, trade-attributable amounts only when both statements balance."""
    if product not in ("CNC", "MIS") or (product == "MIS" and not trade_date):
        raise ValueError("Select a product and the MIS trade date when applicable.")
    amounts = [number(value) for value in (buy_note, sell_note, ledger_extra, ledger_net)]
    if any(value != Decimal(money(value)) for value in amounts) or min(amounts[:3]) < 0:
        raise ValueError("Use nonnegative charges and a signed ledger net, all to the paisa.")
    buy_fee, sell_fee, extra, net = amounts
    with journal.connect() as db:
        orders = [dict(row) for row in db.execute("SELECT * FROM orders")]
        for order in orders:
            order["fills"] = [dict(row) for row in db.execute(
                "SELECT * FROM fills WHERE order_key=?", (order["order_key"],))]
        selected = [o for o in orders if o.get("product", "CNC") == product
                    and (product == "CNC" or o["trade_date"] == trade_date)]
        if product == "MIS":
            pair = next((pair for _, pair in _mis_pairs(selected)
                         if [o["fills"][0]["fill_id"] for o in pair] == [buy_fill, sell_fill]), None)
        else:
            pair = _pair(selected)
        if not pair or [o["fills"][0]["fill_id"] for o in pair] != [buy_fill, sell_fill]:
            raise ValueError("Match both completed fills to their contract notes first.")
        gross = number(pair[1]["fills"][0]["price"]) - number(pair[0]["fills"][0]["price"])
        if gross - buy_fee - sell_fee - extra != net:
            raise ValueError("Ledger net disagrees with gross proceeds less the supplied charges.")
        evidence = dict(buy_fill=buy_fill, sell_fill=sell_fill, buy_note=money(buy_fee),
                        sell_note=money(sell_fee), ledger_extra=money(extra), ledger_net=money(net))
        key = ("cnc_statement_reconciliation" if product == "CNC"
               else f"mis_statement_reconciliation:{pair[0]['order_key']}")
        prior = journal.setting(db, key)
        if prior is None and product == "MIS":
            legacy = journal.setting(db, f"mis_statement_reconciliation:{trade_date}")
            if legacy and legacy["amounts"]["buy_fill"] == buy_fill:
                prior = legacy
        if prior and prior["amounts"] != evidence:
            raise ValueError("Existing statement reconciliation differs. Review the records.")
        for order, fee in zip(pair, (buy_fee, sell_fee + extra)):
            fill = order["fills"][0]
            if fill["charges"] is not None and number(fill["charges"]) != fee:
                raise ValueError("Existing fill charges differ. Review the records.")
            db.execute("UPDATE fills SET charges=? WHERE order_key=? AND fill_id=?",
                       (money(fee), order["order_key"], fill["fill_id"]))
        if not prior:
            journal.save(db, key, {
                "recorded_at": datetime.now(timezone.utc).isoformat(), "amounts": evidence,
                "source": "operator matched contract notes and cash ledger",
            })


if __name__ == "__main__":
    from live_execution import Journal

    parser = argparse.ArgumentParser(description="Reconcile the supervised CNC pair against local statements.")
    for field in ("buy-fill", "sell-fill", "buy-note", "sell-note", "ledger-extra", "ledger-net"):
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    try:
        record_statement_charges(Journal(), **vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    print("Recorded the reconciled CNC charges.")
