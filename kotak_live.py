"""Normalized read and write calls for the pinned Kotak Neo SDK."""

import re
from decimal import Decimal, InvalidOperation
from ipaddress import IPv4Address, ip_address


class LiveCheckError(Exception):
    """Credential-free operator message."""


def amount(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise LiveCheckError("Kotak returned an invalid monetary value.") from exc
    if not result.is_finite():
        raise LiveCheckError("Kotak returned an invalid monetary value.")
    return result


def quantity(value):
    number = amount(value)
    if number < 0 or number != number.to_integral_value():
        raise LiveCheckError("Kotak returned an invalid share quantity.")
    return int(number)


def rows(response, name, *, holdings=False, allow_empty=False):
    if not isinstance(response, dict) or any(key in response for key in ("error", "Error", "Error Message")):
        raise LiveCheckError(f"{name} could not be verified.")
    status = str(response.get("stat", "")).lower()
    if (allow_empty and str(response.get("stCode")) == "5203"
            and response.get("errMsg") == "No Data" and response.get("data") in (None, [])):
        return []
    if (status != "ok" and (not holdings or status)) or str(response.get("stCode", 200)) != "200":
        raise LiveCheckError(f"{name} could not be verified.")
    data = response.get("data")
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise LiveCheckError(f"{name} returned an unexpected response.")
    return data


def order_state(value):
    value = str(value or "").strip().lower().replace("_", " ")
    if value in {"complete", "completed", "filled", "fully filled"}:
        return "COMPLETE"
    if value in {"canceled", "cancelled"}:
        return "CANCELLED"
    if value == "rejected":
        return "REJECTED"
    if value in {"partially filled", "partial fill", "partial", "partially executed"}:
        return "PARTIAL"
    if value in {"open", "pending", "open pending", "validation pending", "modify pending",
                 "cancel pending", "put order req received", "modify req received", "cancel req received"}:
        return "PENDING"
    return "UNKNOWN"


def order_summary(row):
    return {
        "order_id": str(row.get("nOrdNo", "")), "tag": str(row.get("GuiOrdId", "")),
        "symbol": str(row.get("trdSym", "")), "segment": str(row.get("exSeg", "")),
        "product": str(row.get("prod", "")), "side": str(row.get("trnsTp", "")),
        "token": str(row.get("tok", "")), "type": str(row.get("prcTp", "")),
        "quantity": quantity(row.get("qty") or 0),
        "status": order_state(row.get("ordSt") or row.get("stat")),
        "reported_qty": quantity(row.get("fldQty", 0)),
        "limit": str(amount(row["prc"])) if row.get("prc") not in (None, "") else None,
        "timestamp": str(row.get("ordDtTm") or row.get("flDtTm") or row.get("exchTmstp") or row.get("hsUpTm") or ""),
    }


def trade_summary(row):
    return {
        "order_id": str(row.get("nOrdNo", "")), "fill_id": str(row.get("flId", "")),
        "symbol": str(row.get("trdSym", "")), "side": str(row.get("trnsTp", "")),
        "quantity": quantity(row.get("fldQty")), "price": str(amount(row.get("avgPrc"))),
        "timestamp": str(row.get("exTm") or row.get("hsUpTm") or ""),
        # The documented trade-book schema does not carry all-in actual charges.
        "charges": None,
    }


class KotakGateway:
    def __init__(self, client, *, request=None):
        self.client = client
        self._request = request or self._direct_request

    def _direct_request(self, method, *args, **kwargs):
        return getattr(self.client, method)(*args, **kwargs)

    def quotes(self, **kwargs):
        return self._request("quotes", **kwargs)

    def cash_tokens(self, symbols):
        tokens = {}
        for name in symbols:
            symbol = name if name.endswith("-EQ") else f"{name}-EQ"
            rows = self._request("search_scrip", exchange_segment="nse_cm",
                                 symbol=re.escape(symbol.removesuffix("-EQ")))
            if not isinstance(rows, list):
                raise LiveCheckError("Kotak NSE instrument lookup failed.")
            matches = [str(row.get("pSymbol")) for row in rows if isinstance(row, dict)
                       and row.get("pTrdSymbol") == symbol and row.get("pExchSeg") == "nse_cm"
                       and row.get("pGroup") == "EQ"]
            if len(matches) != 1 or not re.fullmatch(r"[1-9][0-9]*", matches[0]) or matches[0] in tokens:
                raise LiveCheckError("Use unique, listed NSE cash EQ symbols for the paper watchlist.")
            tokens[matches[0]] = name
        return tokens

    def public_ip(self):
        response = self._request("whatsmyip")
        if (not isinstance(response, dict) or response.get("status") != "success"
                or str(response.get("stCode")) != "1000"):
            raise LiveCheckError("Kotak could not verify the outbound IPv4.")
        try:
            observed = ip_address(response["data"][0]["ip"])
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise LiveCheckError("Kotak could not verify the outbound IPv4.") from exc
        if not isinstance(observed, IPv4Address):
            raise LiveCheckError("Kotak observed IPv6. This order test requires a whitelisted IPv4 session.")
        return str(observed)

    def verify_instrument(self, symbol, token, tick):
        data = self._request("search_scrip", exchange_segment="nse_cm", symbol=re.escape(symbol.removesuffix("-EQ")))
        if not isinstance(data, list):
            raise LiveCheckError("Kotak NSE instrument mapping could not be verified.")
        matches = [row for row in data if isinstance(row, dict) and row.get("pTrdSymbol") == symbol
                   and str(row.get("pSymbol")) == token and row.get("pExchSeg") == "nse_cm"
                   and row.get("pGroup") == "EQ" and re.fullmatch(r"INE[A-Z0-9]{9}", str(row.get("pISIN")))]
        if len(matches) != 1:
            raise LiveCheckError("Kotak did not verify the exact NSE cash EQ symbol and token.")
        instrument = matches[0]
        if (quantity(instrument.get("lLotSize")) != 1 or quantity(instrument.get("lPrecision")) != 2
                or amount(instrument.get("dTickSize")) / 100 != tick):
            raise LiveCheckError("The instrument lot or tick differs from the reviewed one-share policy.")

    def funds(self):
        response = self._request("limits")
        if (not isinstance(response, dict) or str(response.get("stat")).lower() != "ok"
                or str(response.get("stCode")) != "200"):
            raise LiveCheckError("Available funds could not be verified.")
        # Net can include collateral. Never use it as an available cash substitute.
        cash = amount(response.get("NotionalCash"))
        net = amount(response.get("Net"))
        collateral = response.get("CollateralValue")
        funds = {"cash": str(cash), "net": str(net),
                 "collateral": str(amount(collateral)) if collateral not in (None, "") else None}
        for key, field in (("pay_in", "RmsPayInAmt"), ("pay_out", "RmsPayOutAmt"), ("margin_used", "MarginUsed")):
            value = response.get(field)
            normalized = amount(value) if value not in (None, "") else None
            if normalized is not None and normalized < 0:
                raise LiveCheckError(f"Kotak returned a negative {field}; cash funding could not be verified.")
            funds[key] = str(normalized) if normalized is not None else None
        return funds

    def margin(self, token, side, price):
        response = self._request(
            "margin_required",
            exchange_segment="nse_cm", product="CNC", order_type="L", quantity="1",
            instrument_token=token, transaction_type=side, price=str(price),
        )
        data = response.get("data") if isinstance(response, dict) else None
        if (not isinstance(data, dict) or str(data.get("stat")).lower() != "ok"
                or str(data.get("stCode")) != "200" or str(data.get("rmsVldtd")).lower() != "ok"
                or amount(data.get("insufFund")) != 0):
            raise LiveCheckError("Kotak did not validate the margin check.")
        available = amount(data.get("avlCash"))
        required = amount(data.get("ordMrgn"))
        if required < 0:
            raise LiveCheckError("Kotak returned a negative required order margin.")
        return {"available_cash": str(available), "order_margin": str(required)}

    def order_book(self):
        return [order_summary(row) for row in rows(self._request("order_report"), "Order book", allow_empty=True)]

    def status(self, order_id):
        return [order_summary(row) for row in rows(self._request("order_report", order_id=order_id), "Order status")]

    def history(self, order_id):
        response = self._request("order_history", order_id=order_id)
        payload = response.get("data") if isinstance(response, dict) else None
        return [order_summary(row) for row in rows(payload, "Order history")]

    def trades(self):
        return rows(self._request("trade_report"), "Trade book", allow_empty=True)

    def positions(self):
        raw = rows(self._request("positions"), "Positions", allow_empty=True)
        positions = []
        for row in raw:
            if row.get("exSeg") != "nse_cm" or row.get("prod") != "CNC":
                continue
            buys = quantity(row.get("cfBuyQty")) + quantity(row.get("flBuyQty"))
            sells = quantity(row.get("cfSellQty")) + quantity(row.get("flSellQty"))
            positions.append({"symbol": str(row.get("trdSym", "")), "token": str(row.get("tok", "")),
                              "net_quantity": buys - sells, "timestamp": str(row.get("hsUpTm") or "")})
        return positions

    def holdings(self, token):
        data = rows(self._request("holdings"), "Holdings", holdings=True)
        matches = [row for row in data if row.get("exchangeSegment") == "nse_cm"
                   and str(row.get("exchangeIdentifier")) == token and not row.get("isAlternateScrip", False)]
        if len(matches) > 1:
            raise LiveCheckError("Broker returned conflicting holdings.")
        if not matches:
            return 0, 0
        total, sellable = quantity(matches[0].get("quantity")), quantity(matches[0].get("sellableQuantity"))
        if sellable > total:
            raise LiveCheckError("Broker returned conflicting holdings.")
        return total, sellable

    def place(self, symbol, side, price, tag):
        return self._request(
            "place_order",
            exchange_segment="nse_cm", product="CNC", price=str(price), order_type="L",
            quantity="1", validity="DAY", trading_symbol=symbol, transaction_type=side,
            amo="NO", disclosed_quantity="0", trigger_price="0", tag=tag,
        )

    def modify(self, order_id, price):
        return self._request("modify_order", order_id=order_id, price=str(price), order_type="L", quantity="1",
                             validity="DAY", trigger_price="0", disclosed_quantity="0", amo="NO")

    def cancel(self, order_id):
        return self._request("cancel_order", order_id=order_id, amo="NO", isVerify=False)
