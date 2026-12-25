import margin_preview, threading
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from backend.brokers.kotak.client import KotakGateway
from backend.core.market_time import IST

sdk = Mock()
sdk.search_scrip.return_value = [dict(pTrdSymbol="TEST-EQ", pExchSeg="nse_cm", pGroup="EQ",
    pSymbol=123, pISIN="INE123A01015", lLotSize=1, lPrecision=2, dTickSize=1)]
now = datetime(2026, 12, 11, 10, tzinfo=IST)
sdk.quotes.return_value = [dict(exchange_token="123", exchange="nse_cm", lstup_time=int(now.timestamp()),
    depth={"buy": [dict(price="39.99", quantity=2)], "sell": [dict(price="40.00", quantity=1)]})]
rms = dict(avlCash="150.05", ordMrgn="8.20", insufFund="0.000000", rmsVldtd="OK",
           stat="Ok", stCode=200, private="credential-must-not-leak")
sdk.margin_required.return_value = {"data": rms}
gateway = KotakGateway(sdk)
engine = Mock(broker=gateway)
engine.policy = SimpleNamespace(fee_reserve=Decimal("1"))
engine.funds.return_value = dict(cash="0", collateral="150.05", net="150.05",
                                 pay_in="0", pay_out="0", margin_used="0")
service = SimpleNamespace(_lock=threading.Lock(), now=lambda: now, _policy=lambda: None,
                          _execution=lambda policy: engine)
try:
    result = margin_preview.preview(service, {"symbol": "TEST-EQ", "budget": "100"})
    print("OK result keys:", sorted(result.keys()))
    print("rms_passed:", result.get("rms_passed"), "avlCash:", result.get("avlCash"),
          "ordMrgn:", result.get("ordMrgn"), "private_leaked:", "private" in result)
except Exception:
    import traceback; traceback.print_exc()
