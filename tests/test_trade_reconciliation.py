import unittest

from scripts.utilities.audit_paper_session import reconcile_cash


class TradeReconciliationTests(unittest.TestCase):
    def test_fees_post_once_and_reentry_follows_exit(self):
        buy = dict(symbol="FIXTURE", qty=2, price=1000, fee=1, side="BUY")
        sell = dict(buy, price=1050, fee=2, side="SELL")
        self.assertEqual(reconcile_cash(4000, [buy, sell, buy, sell], 1), 4194)
        for ledger in ([buy, buy, sell, sell], [sell], [buy], [buy, dict(sell, qty=1)],
                       [dict(buy, qty=0)], [buy, dict(sell, side="unknown")]):
            with self.subTest(ledger=ledger), self.assertRaises(ValueError):
                reconcile_cash(4000, ledger, 1)
