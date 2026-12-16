import unittest
from unittest.mock import Mock
from datetime import datetime, timezone
from discovery import Discovery, IST, master, evaluate


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.stock = dict(symbol="ABC-EQ", tick=1)
        self.q = dict(display_symbol="ABC-EQ", exchange="nse_cm", lstup_time=int(self.now.timestamp()),
                      last_volume=50000, ltp=150, ohlc=dict(low=149, high=151),
                      depth=dict(buy=[dict(price="149.99", quantity=100)], sell=[dict(price="150", quantity=100)]))

    def test_budgets(self):
        for budget in [100,200,1000,10000]:
            result = evaluate(self.stock,self.q,self.now,budget,500)
            self.assertEqual(isinstance(result,dict),budget>150)
        self.assertIsInstance(evaluate(self.stock,self.q,self.now,1000,150),str)

    def test_bad_data(self):
        for q in [None, {}, dict(self.q,last_volume=0),dict(self.q,depth={}),
                  dict(self.q,lstup_time=0),dict(self.q,lstup_time=self.now.timestamp()+60)]:
            self.assertIsInstance(evaluate(self.stock,q,self.now,200,500),str)

    def test_incomplete_master(self):
        for text in ["", "pSymbol,pGroup", "pSymbol,pGroup,pExchSeg,pTrdSymbol,pISIN,dTickSize,lLotSize,pDesc\n1,EQ"]:
            with self.assertRaises(ValueError):
                master(text)

    def test_outage(self):
        d = Discovery()
        d.day = datetime.now(IST).date().isoformat()
        d.data = dict(rows=1,instruments={"1":self.stock})
        d._request = Mock(return_value=[dict(self.q,exchange_token="1")])
        self.assertEqual(len(d.scan(200,500)["candidates"]),1)
        d.next_batch = 0
        d._request.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            d.scan(200,500)
        self.assertFalse(d.samples)
