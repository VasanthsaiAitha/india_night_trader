"""Import a directly executed, broker-verified covered MIS exit."""

import re
from datetime import datetime

from backend.brokers.kotak.client import LiveCheckError, amount, trade_summary
from backend.core.market_time import IST, stamp
from backend.core.order_state import TERMINAL
from backend.execution.live.engine import EXTERNAL_EXIT_PREFIX


def broker_time(value):
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %I:%M:%S %p"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise LiveCheckError("Kotak fill timestamp could not be verified.") from None
    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed.astimezone(IST)


def reconcile_exit(engine):
    day = engine.now().astimezone(IST).date()
    symbol, token = engine.policy.symbol, engine.policy.token
    engine.broker.verify_instrument(symbol, token, engine.policy.tick)
    book, positions, _ = engine.refresh()
    if positions:
        # refresh returns the selected product's rows.
        if any(row["net_quantity"] for row in positions):
            raise LiveCheckError("External recovery requires flat MIS broker inventory.")
    trades = engine.broker.trades()
    by_symbol = [row for row in book if row["segment"] == "nse_cm" and row["product"] == "MIS"
                 and (row["symbol"] == symbol or row["token"] == token)]
    if any(row["status"] not in TERMINAL for row in by_symbol):
        raise LiveCheckError("Resolve open or unknown broker orders before importing an exit.")
    with engine.journal.connect() as db:
        if any(row["net_quantity"] for row in engine.journal.setting(db, "mis_positions", [])):
            raise LiveCheckError("External recovery requires flat MIS broker inventory.")
        if db.execute("SELECT 1 FROM orders WHERE state NOT IN ('COMPLETE','REJECTED','CANCELLED')").fetchone():
            raise LiveCheckError("Resolve outstanding journal orders before importing an exit.")
        entry = engine._check_prior_buy(db, day.isoformat())
        buy = db.execute("SELECT * FROM orders WHERE order_key=?", (entry,)).fetchone()
        buy_fill = db.execute("SELECT * FROM fills WHERE order_key=?", (entry,)).fetchall()
        if (len(buy_fill) != 1 or buy["state"] != "COMPLETE" or buy["broker_state"] != "COMPLETE"
                or not buy["broker_id"]):
            raise LiveCheckError("A completed broker-confirmed buy is required.")
        buy_time = broker_time(buy_fill[0]["timestamp"])
        if buy_time.date() != day:
            raise LiveCheckError("The entry fill must be from today's IST session.")
        known = {row[0] for row in db.execute("SELECT broker_id FROM orders WHERE broker_id IS NOT NULL")}
        candidates = [row for row in by_symbol if row["order_id"] not in known and row["reported_qty"] > 0]
        if len(candidates) != 1:
            raise LiveCheckError("Expected exactly one unmatched executed MIS broker order for the instrument.")
        sell = candidates[0]
        if (sell["symbol"] != symbol or sell["token"] != token or sell["side"] != "S"
                or sell["type"] not in {"L", "MKT", "M"} or sell["status"] != "COMPLETE"
                or sell["quantity"] != 1 or sell["reported_qty"] != 1
                or not re.fullmatch(r"[0-9]{1,30}", sell["order_id"])):
            raise LiveCheckError("The external order is not a completed matching one-share MIS sell.")
        fills = [trade_summary(row) for row in trades if str(row.get("nOrdNo")) == sell["order_id"]]
        if len(fills) != 1:
            raise LiveCheckError("Expected one matching broker trade for the external sell.")
        fill = fills[0]
        sold_at = broker_time(fill["timestamp"])
        if (fill["symbol"] != symbol or fill["side"] != "S" or fill["quantity"] != 1
                or not re.fullmatch(r"[0-9]{1,30}", fill["fill_id"]) or amount(fill["price"]) <= 0
                or sold_at.date() != day or not buy_time <= sold_at <= engine.now().astimezone(IST)
                or db.execute("SELECT 1 FROM fills WHERE fill_id=?", (fill["fill_id"],)).fetchone()):
            raise LiveCheckError("The external sell fill does not match the verified entry and session.")
        key = EXTERNAL_EXIT_PREFIX + sell["order_id"]
        limit = sell["limit"] if sell["limit"] and amount(sell["limit"]) > 0 else fill["price"]
        db.execute("""INSERT INTO orders
                   (order_key,tag,symbol,side,limit_price,original_limit_price,submitted_at,trade_date,
                   broker_id,state,broker_state,broker_timestamp,product,entry_order_key)
                   VALUES (?,?,?,'S',?,?,?,?,?, 'COMPLETE','COMPLETE',?,'MIS',?)""",
                   (key, key, symbol, limit, limit, stamp(sold_at), day.isoformat(), sell["order_id"],
                    sell["timestamp"], entry))
        db.execute("INSERT INTO fills (order_key,fill_id,quantity,price,timestamp) VALUES (?,?,1,?,?)",
                   (key, fill["fill_id"], fill["price"], fill["timestamp"]))
        engine.journal.invalidate_cash_reconciliation(db, day.isoformat())
    return dict(order_id=sell["order_id"], trade_id=fill["fill_id"], quantity=1, price=fill["price"],
                executed_at=sold_at.isoformat())
