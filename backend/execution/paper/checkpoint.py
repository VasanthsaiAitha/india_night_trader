"""Durable checkpoints for a single automated PAPER session directory."""

from collections import Counter
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime
import json
import sqlite3

from backend.core.file_io import canonical
from backend.execution.paper.strategy_bridge import ClosedPaperTrade, OpenPaperPosition


_VERSION = 1
_TOTALS = ("cash_paise", "fees_paid_paise", "realized_pnl_paise",
           "peak_equity_paise", "max_drawdown_paise")
_DAILY = ("daily_entries", "daily_realized_pnl", "daily_reserved_paise", "daily_halted")


class PaperCheckpoint:
    def __init__(self, directory):
        self.path = directory / "strategy-checkpoint.sqlite3"
        self.owner_path = directory / "strategy-owner.sqlite3"

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lease = sqlite3.connect(self.owner_path, timeout=0, check_same_thread=False)
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except BaseException:
            lease.close()
            raise
        return lease

    def read(self):
        try:
            # The controller owns the workspace, so SQLite may roll back a hot journal.
            uri = self.path.resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                row = db.execute("SELECT version, payload FROM checkpoint WHERE id=1").fetchone()
        except sqlite3.OperationalError:
            if not self.path.exists():
                return None
            raise
        if row is None or row[0] != _VERSION:
            raise ValueError("Unsupported or missing PAPER checkpoint.")
        return json.loads(row[1])

    def write(self, payload):
        # A single committed row holds the books and the corresponding visible evidence.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS checkpoint ("
                       "id INTEGER PRIMARY KEY CHECK (id=1), version INTEGER NOT NULL, "
                       "payload TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO checkpoint VALUES (1, ?, ?)",
                       (_VERSION, canonical(payload)))


def _encode_record(record):
    return {key: val.isoformat() if isinstance(val, date) else val
            for key, val in asdict(record).items()}


def _decode_record(cls, record, days, timestamps):
    values = dict(record)
    for key in days:
        values[key] = date.fromisoformat(values[key])
    for key in timestamps:
        if values.get(key) is not None:
            values[key] = datetime.fromisoformat(values[key])
            if values[key].utcoffset() is None:
                raise ValueError("PAPER checkpoint timestamp must have an offset.")
    return cls(**values)


def save_books(session):
    return {
        name: {
            **{key: getattr(book, key) for key in _TOTALS},
            **{key: {day.isoformat(): val for day, val in getattr(book, key).items()}
               for key in _DAILY},
            "positions": [_encode_record(position) for position in book.open_positions.values()],
            "trades": [_encode_record(trade) for trade in book.closed_trades],
            "fills": book.fills,
        }
        for name, book in session.books_view().items()
    }


def restore_books(session, stored):
    books = session.books_view()
    if set(books) != set(stored):
        raise ValueError("PAPER checkpoint portfolios do not match the session.")
    for name, book in books.items():
        state = stored[name]
        totals = {key: state[key] for key in _TOTALS}
        if any(type(value) is not int for value in totals.values()):
            raise ValueError("Invalid PAPER checkpoint amounts.")
        daily = {key: {date.fromisoformat(day): value for day, value in state[key].items()}
                 for key in _DAILY}
        positions = [_decode_record(OpenPaperPosition, row, ("entry_date",), ("entry_timestamp",))
                     for row in state["positions"]]
        trades = [_decode_record(ClosedPaperTrade, row, ("entry_date", "exit_date"), ("entry_at", "exit_at"))
                  for row in state["trades"]]
        fills = state["fills"]
        reservations = Counter()
        entries = Counter()
        realized = Counter()
        halted = set()
        for item in [*positions, *trades]:
            entries[item.entry_date] += 1
        for position in positions:
            reservations[position.entry_date] += position.cost_basis_paise
        for trade in trades:
            realized[trade.exit_date] += trade.net_pnl_paise
            if realized[trade.exit_date] <= -book.max_daily_loss_paise:
                halted.add(trade.exit_date)
        reserved = sum(reservations.values())
        fees = sum(position.entry_fee_paise for position in positions) + sum(
            trade.total_fees_paise for trade in trades
        )
        if (
            totals["cash_paise"] < 0
            or len({position.symbol for position in positions}) != len(positions)
            or Counter(daily["daily_reserved_paise"]) != reservations
            or Counter(daily["daily_entries"]) != entries
            or Counter(daily["daily_realized_pnl"]) != realized
            or {day for day, stopped in daily["daily_halted"].items() if stopped} != halted
            or totals["fees_paid_paise"] != fees
            or totals["realized_pnl_paise"] != sum(realized.values())
            or totals["cash_paise"] != book.starting_capital_paise + totals["realized_pnl_paise"] - reserved
            or len(fills) != 2 * len(trades) + len(positions)
        ):
            raise ValueError("PAPER checkpoint holdings, fills and risk counters do not reconcile.")
        for key, value in {**totals, **daily}.items():
            setattr(book, key, value)
        book.open_positions = {position.symbol: position for position in positions}
        book.closed_trades = trades
        book.last_closed_trade = trades[-1] if trades else None
        book.fills = fills
