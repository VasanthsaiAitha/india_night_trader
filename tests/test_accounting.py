from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from accounting import estimate_charges, reconcile_cnc, reconcile_mis, record_statement_charges
from live_execution import Journal


class AccountingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Journal(Path(tmp.name) / "journal.sqlite3")
        with self.journal.connect() as db:
            for side, day, price in (("B", "2026-12-08", "17.61"), ("S", "2026-12-09", "17.84")):
                db.execute("""INSERT INTO orders
                    (order_key,tag,symbol,side,limit_price,submitted_at,trade_date,state,broker_state)
                    VALUES (?,?,'DEMO-EQ',?,?,?,?,'COMPLETE','COMPLETE')""",
                    (side, side, side, price, day, day))
                db.execute("INSERT INTO fills (order_key,fill_id,quantity,price,timestamp) VALUES (?,?,1,?,?)",
                           (side, side, price, day))
            self.journal.save(db, "positions_as_of", "2026-12-09T04:08:54Z")
            self.journal.save(db, "positions", [{"symbol": "DEMO-EQ", "net_quantity": -1}])
            self.journal.save(db, "test_holding", {"symbol": "DEMO-EQ", "quantity": 1, "sellable": 1})

    def test_legacy_cnc_migration_preserves_fills_actions_and_foreign_keys(self):
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("INSERT INTO actions VALUES ('B','modify','test','CLOSED','17.61')")
            db.execute("DROP INDEX cnc_side")
            db.execute("DROP INDEX mis_entry_exit")
            db.execute("ALTER TABLE orders DROP COLUMN entry_order_key")
            db.execute("ALTER TABLE orders DROP COLUMN product")
            db.execute("CREATE UNIQUE INDEX old_side ON orders(side)")
        before = self.journal.view()
        self.assertEqual(before["orders"][0]["original_limit_price"], "17.61")
        self.assertEqual(before["orders"][1]["original_limit_price"], "17.84")
        self.assertEqual(before["orders"][0]["events"], [])
        for _ in range(2):
            with self.journal.connect() as db:
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(self.journal.view(), before)

    def test_read_only_view_tolerates_legacy_schema_without_event_columns(self):
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("DROP TABLE order_events")
            db.execute("DROP INDEX mis_entry_exit")
            db.execute("DROP INDEX cnc_side")
            db.execute("ALTER TABLE orders DROP COLUMN original_limit_price")
            db.execute("ALTER TABLE orders DROP COLUMN entry_order_key")
        view = self.journal.view()
        self.assertEqual(view["orders"][0]["original_limit_price"], "17.61")
        self.assertEqual(view["orders"][0]["events"], [])
        self.assertFalse(view["orders"][0]["externally_modified"])

    def test_delivery_offset_preserves_raw_inventory_and_unknown_actual_charges(self):
        view = self.journal.view()
        summary = reconcile_cnc(view)
        self.assertEqual(summary["state"], "DELIVERY_OFFSET")
        self.assertEqual(summary["gross_pnl"], "0.23")
        self.assertEqual(summary["estimated_charges"], "23.64")
        self.assertEqual(summary["estimated_net_pnl"], "-23.41")
        self.assertIsNone(summary["actual_charges"])
        self.assertIsNone(summary["net_pnl"])
        self.assertEqual(view, self.journal.view())

    def test_final_flat_snapshot_requires_both_quantities(self):
        view = self.journal.view()
        view["test_holding"].update(quantity=0, sellable=0)
        self.assertEqual(reconcile_cnc(view)["state"], "REVIEW")
        view["positions"] = []
        self.assertEqual(reconcile_cnc(view)["state"], "FLAT")
        view["positions_as_of"] = None
        self.assertEqual(reconcile_cnc(view)["state"], "REVIEW")

    def test_unmatched_sale_and_different_positions_require_review(self):
        view = self.journal.view()
        view["positions"][0]["net_quantity"] = -2
        self.assertEqual(reconcile_cnc(view)["state"], "REVIEW")
        view["positions"][0]["net_quantity"] = -1
        view["orders"][1]["state"] = "RECONCILE"
        self.assertEqual(reconcile_cnc(view)["matched_quantity"], 0)
        view["orders"][1]["state"] = "COMPLETE"
        view["orders"][1]["symbol"] = "OTHER-EQ"
        self.assertEqual(reconcile_cnc(view)["matched_quantity"], 0)

    def test_statement_import_is_atomic_and_idempotent(self):
        details = dict(buy_fill="B", sell_fill="S", buy_note="0.01", sell_note="0.02",
                       ledger_extra="23.60", ledger_net="-23.40")
        for change in (dict(ledger_net="0"), dict(buy_fill="wrong"), dict(ledger_extra="NaN")):
            with self.assertRaises(ValueError):
                record_statement_charges(self.journal, **(details | change))
            self.assertIsNone(reconcile_cnc(self.journal.view())["actual_charges"])
        record_statement_charges(self.journal, **details)
        record_statement_charges(self.journal, **details)
        with self.assertRaises(ValueError):
            record_statement_charges(self.journal, **(details | dict(ledger_extra="0", ledger_net="0.20")))
        summary = reconcile_cnc(self.journal.view())
        self.assertEqual(summary["actual_charges"], "23.63")
        self.assertEqual(summary["net_pnl"], "-23.40")

    def test_mis_statement_matching_is_scoped_to_day_and_preserves_unknown_costs(self):
        with self.journal.connect() as db:
            db.execute("UPDATE orders SET product='MIS', trade_date='2026-12-09'")
        before = reconcile_mis(self.journal.view())[0]
        self.assertEqual((before["gross_pnl"], before["estimated_charges"],
                          before["estimated_net_pnl"]), ("0.23", "0.01", "0.22"))
        self.assertIsNone(before["actual_charges"])
        self.assertIsNone(before["net_pnl"])
        details = dict(product="MIS", buy_fill="B", sell_fill="S", buy_note="0.01", sell_note="0.02",
                       ledger_extra="0", ledger_net="0.20")
        with self.assertRaises(ValueError):
            record_statement_charges(self.journal, trade_date="2026-12-10", **details)
        record_statement_charges(self.journal, trade_date="2026-12-09", **details)
        self.assertEqual(reconcile_mis(self.journal.view())[0]["net_pnl"], "0.20")

    def test_intraday_and_delivery_leg_rates(self):
        buy = estimate_charges("MIS", "B", 100, 100)
        sell = estimate_charges("MIS", "S", 100, 100)
        self.assertEqual((buy["stamp"], buy["stt"], buy["dp"]), ("0.30", "0.00", "0.00"))
        self.assertEqual((sell["stamp"], sell["stt"], sell["dp"]), ("0.00", "2.50", "0.00"))
        self.assertEqual(sell["exchange"], "0.31")
        self.assertEqual(sell["sebi"], "0.01")
        self.assertTrue(buy["net_proceeds"].startswith("-"))
        self.assertEqual(estimate_charges("CNC", "S", 1000, 100)["dp"], "40.00")
        self.assertEqual(estimate_charges("CNC", "B", 100, 100)["stamp"], "1.50")
        for args in (("NRML", "S", 1), ("MIS", "X", 1), ("CNC", "B", "-1"),
                     ("CNC", "S", "NaN"), ("MIS", "S", 1, True)):
            with self.assertRaises(ValueError):
                estimate_charges(*args)
