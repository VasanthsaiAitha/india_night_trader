"""SQLite schema and migrations for the supervised journal."""




SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
    order_key TEXT PRIMARY KEY, tag TEXT UNIQUE NOT NULL,
    symbol TEXT NOT NULL, side TEXT NOT NULL, limit_price TEXT NOT NULL,
    original_limit_price TEXT,
    submitted_at TEXT NOT NULL, trade_date TEXT NOT NULL,
    broker_id TEXT UNIQUE, state TEXT NOT NULL, broker_state TEXT, broker_timestamp TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    product TEXT NOT NULL DEFAULT 'CNC' CHECK(product IN ('CNC','MIS')),
    entry_order_key TEXT REFERENCES orders(order_key)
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
CREATE TABLE IF NOT EXISTS order_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_key TEXT NOT NULL REFERENCES orders(order_key),
    kind TEXT NOT NULL, source TEXT NOT NULL,
    original_price TEXT, current_price TEXT,
    broker_state TEXT, broker_timestamp TEXT,
    reported_qty INTEGER, executed_qty INTEGER,
    history TEXT, recorded_at TEXT NOT NULL, dedupe_key TEXT UNIQUE NOT NULL
);
"""

ORDER_EVENT_KINDS = ("EXTERNAL_MODIFY", "EXTERNAL_CANCEL", "EXTERNAL_REJECT",
                     "PARTIAL_FILL", "LOCAL_MODIFY_CONFIRMED")


def _table_exists(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def ensure_schema(db):
    # Keep DDL and copying in one transaction, including the existing child tables.
    columns = _columns(db, "orders")
    legacy = bool(columns and "product" not in columns)
    if legacy:
        # Rename every legacy table, including any pre-existing event table, so
        # foreign keys in the old tables never point at the freshly built tables.
        for table in ("orders", "fills", "actions", "order_events"):
            if _table_exists(db, table):
                db.execute(f"ALTER TABLE {table} RENAME TO legacy_{table}")
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)
    if legacy:
        source = _columns(db, "legacy_orders")
        def order_col(name, default="NULL"):
            return name if name in source else default
        original = ("COALESCE(original_limit_price, limit_price)"
                    if "original_limit_price" in source else "limit_price")
        db.execute(f"""INSERT INTO orders
            (order_key,tag,symbol,side,limit_price,original_limit_price,submitted_at,trade_date,
             broker_id,state,broker_state,broker_timestamp,cancel_requested,product,entry_order_key)
            SELECT {order_col('order_key')}, {order_col('tag')}, {order_col('symbol')},
                   {order_col('side')}, {order_col('limit_price')}, {original},
                   {order_col('submitted_at')}, {order_col('trade_date')},
                   {order_col('broker_id')}, {order_col('state')}, {order_col('broker_state')},
                   {order_col('broker_timestamp')}, {order_col('cancel_requested', '0')},
                   {order_col('product', "'CNC'")}, {order_col('entry_order_key')}
            FROM legacy_orders""")
        if _table_exists(db, "legacy_fills"):
            source = _columns(db, "legacy_fills")
            def fill_col(name, default="NULL"):
                return name if name in source else default
            db.execute(f"""INSERT INTO fills (order_key,fill_id,quantity,price,timestamp,charges)
                SELECT {fill_col('order_key')}, {fill_col('fill_id')}, {fill_col('quantity')},
                       {fill_col('price')}, {fill_col('timestamp')}, {fill_col('charges')}
                FROM legacy_fills""")
        if _table_exists(db, "legacy_actions"):
            source = _columns(db, "legacy_actions")
            def action_col(name, default="NULL"):
                return name if name in source else default
            db.execute(f"""INSERT INTO actions (order_key,action,at,status,requested_price)
                SELECT {action_col('order_key')}, {action_col('action')}, {action_col('at')},
                       {action_col('status')}, {action_col('requested_price')}
                FROM legacy_actions""")
        if _table_exists(db, "legacy_order_events"):
            source = _columns(db, "legacy_order_events")
            def event_col(name, default="NULL"):
                return name if name in source else default
            db.execute(f"""INSERT OR IGNORE INTO order_events
                (order_key,kind,source,original_price,current_price,broker_state,broker_timestamp,
                 reported_qty,executed_qty,history,recorded_at,dedupe_key)
                SELECT {event_col('order_key')}, {event_col('kind')}, {event_col('source')},
                       {event_col('original_price')}, {event_col('current_price')},
                       {event_col('broker_state')}, {event_col('broker_timestamp')},
                       {event_col('reported_qty')}, {event_col('executed_qty')},
                       {event_col('history')}, {event_col('recorded_at')}, {event_col('dedupe_key')}
                FROM legacy_order_events""")
        for table in ("order_events", "actions", "fills"):
            if _table_exists(db, f"legacy_{table}"):
                db.execute(f"DROP TABLE legacy_{table}")
        db.execute("DROP TABLE legacy_orders")
    columns = _columns(db, "orders")
    added_entry = "entry_order_key" not in columns
    if added_entry:
        db.execute("ALTER TABLE orders ADD COLUMN entry_order_key TEXT REFERENCES orders(order_key)")
    if "original_limit_price" not in columns:
        db.execute("ALTER TABLE orders ADD COLUMN original_limit_price TEXT")
    db.execute("UPDATE orders SET original_limit_price=limit_price WHERE original_limit_price IS NULL OR original_limit_price=''")
    if added_entry or legacy:
        # The old index allowed at most one buy and sell per day. Link one matching
        # same-day MIS buy only when the legacy intent is unambiguous.
        db.execute("""UPDATE orders AS sell SET entry_order_key=(
            SELECT CASE WHEN COUNT(*)=1 THEN MIN(buy.order_key) ELSE NULL END
            FROM orders AS buy WHERE buy.product='MIS' AND buy.side='B'
            AND buy.trade_date=sell.trade_date AND buy.symbol=sell.symbol)
            WHERE sell.product='MIS' AND sell.side='S' AND sell.entry_order_key IS NULL""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS cnc_side ON orders(side) WHERE product='CNC'")
    db.execute("DROP INDEX IF EXISTS mis_day_side")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS mis_entry_exit ON orders(entry_order_key)
                  WHERE entry_order_key IS NOT NULL""")
    db.execute("CREATE INDEX IF NOT EXISTS order_events_order_time ON order_events(order_key, recorded_at)")
