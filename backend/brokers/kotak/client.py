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

    def cash_instrument(self, symbol):
        """Resolve one fully identified, one-share NSE equity before quoting it."""
        data = self._request("search_scrip", exchange_segment="nse_cm",
                             symbol=re.escape(symbol.removesuffix("-EQ")))
        if not isinstance(data, list):
            raise LiveCheckError("Kotak NSE instrument mapping could not be verified.")
        matches = [row for row in data if isinstance(row, dict) and row.get("pTrdSymbol") == symbol
                   and row.get("pExchSeg") == "nse_cm" and row.get("pGroup") == "EQ"
                   and re.fullmatch(r"INE[A-Z0-9]{9}", str(row.get("pISIN")))]
        if len(matches) != 1:
            raise LiveCheckError("Kotak did not verify the exact NSE cash EQ symbol.")
        instrument = matches[0]
        token = str(instrument.get("pSymbol"))
        tick = amount(instrument.get("dTickSize")) / 100
        if (not re.fullmatch(r"[1-9][0-9]{0,11}", token) or tick < Decimal("0.01")
                or quantity(instrument.get("lLotSize")) != 1
                or quantity(instrument.get("lPrecision")) != 2
                or tick % Decimal("0.01")):
            raise LiveCheckError("Kotak returned an unsupported NSE lot, token, precision or tick.")
        return token, tick

    def verify_instrument(self, symbol, token, tick):
        broker_token, broker_tick = self.cash_instrument(symbol)
        if broker_token != token:
            raise LiveCheckError("Kotak did not verify the exact NSE cash EQ symbol and token.")
        if broker_tick != tick:
            raise LiveCheckError("The instrument lot or tick differs from the reviewed one-share policy.")

    def funds(self):
        response = self._request("limits")
        if (not isinstance(response, dict) or str(response.get("stat")).lower() != "ok"
                or str(response.get("stCode")) != "200"):
            raise LiveCheckError("Available funds could not be verified.")
        # Kotak Limits API field interpretation (OpenAlgo production evidence):
        #   CollateralValue - cash balance (NOT pledged collateral, despite the name)
        #   Collateral - pledged-shares margin (NEVER cash)
        #   Net - available margin including collateral
        #   NotionalCash - reported cash balance
        #   RmsPayInAmt / RmsPayOutAmt - same-day deposits/withdrawals
        #   MarginUsed - margin currently in use
        #
        # Production-verified formula (OpenAlgo):
        #   Net = CollateralValue + RmsPayInAmt - RmsPayOutAmt + Collateral - MarginUsed
        #   available_cash = Net - Collateral = CollateralValue + RmsPayInAmt - RmsPayOutAmt - MarginUsed
        #
        # Collateral (pledged shares) is never counted as cash. Do not assume a
        # missing Collateral field means zero - it means the field was not reported.
        notional_cash = amount(response.get("NotionalCash"))
        net = amount(response.get("Net"))
        collateral_value_raw = response.get("CollateralValue")
        collateral_raw = response.get("Collateral")  # pledged-shares margin, NOT cash

        funds = {"cash": str(notional_cash), "net": str(net)}

        collateral_value = amount(collateral_value_raw) if collateral_value_raw not in (None, "") else None
        funds["collateral_value"] = str(collateral_value) if collateral_value is not None else None

        collateral = amount(collateral_raw) if collateral_raw not in (None, "") else None
        funds["collateral"] = str(collateral) if collateral is not None else None

        if collateral is not None and collateral < 0:
            raise LiveCheckError("Kotak returned negative pledged collateral.")
        funds["available_cash"] = str(max(Decimal(0), net - collateral)) if collateral is not None else None

        for key, field in (("pay_in", "RmsPayInAmt"), ("pay_out", "RmsPayOutAmt"), ("margin_used", "MarginUsed")):
            value = response.get(field)
            normalized = amount(value) if value not in (None, "") else None
            if normalized is not None and normalized < 0:
                raise LiveCheckError(f"Kotak returned a negative {field}; cash funding could not be verified.")
            funds[key] = str(normalized) if normalized is not None else None
        return funds

    def margin_evidence(self, token, side, price, *, product):
        """Return only the documented, non-identifying RMS response fields."""
        response = self._request(
            "margin_required", exchange_segment="nse_cm", product=product, order_type="L",
            quantity="1", instrument_token=token, transaction_type=side, price=str(price),
        )
        data = response.get("data") if isinstance(response, dict) else None
        if not isinstance(data, dict):
            raise LiveCheckError("Kotak margin check returned no order-specific RMS data.")
        # Numeric fields may be absent on a rejection. Never pass raw broker messages through.
        result = {}
        for key in ("avlCash", "ordMrgn", "insufFund"):
            raw = data.get(key)
            try:
                result[key] = str(amount(raw))
            except LiveCheckError:
                result[key] = None
        for key in ("stat", "rmsVldtd"):
            value = str(data.get(key, "")).strip()
            result[key] = value if value.lower() in {
                "ok", "not_ok", "not ok", "fail", "failed", "failure", "rejected", "error"
            } else None
        code = str(data.get("stCode", "")).strip()
        result["stCode"] = code if re.fullmatch(r"[0-9]{1,6}", code) else None
        result["rms_passed"] = (
            str(result["stat"]).lower() == "ok" and result["stCode"] == "200"
            and str(result["rmsVldtd"]).lower() == "ok"
            and result["insufFund"] is not None and amount(result["insufFund"]) == 0
            and result["avlCash"] is not None and result["ordMrgn"] is not None
            and amount(result["ordMrgn"]) >= 0
            and not any(key in response for key in ("error", "Error", "Error Message"))
            and str(response.get("stat", "Ok")).lower() == "ok"
            and str(response.get("stCode", 200)) == "200"
        )
        return result

    def margin(self, token, side, price, *, product="CNC"):
        evidence = self.margin_evidence(token, side, price, product=product)
        if not evidence["rms_passed"]:
            raise LiveCheckError("Kotak did not validate the margin check.")
        return {"available_cash": evidence["avlCash"], "order_margin": evidence["ordMrgn"]}

    def order_book(self):
        return [order_summary(row) for row in rows(self._request("order_report"), "Order book", allow_empty=True)]

    def status(self, order_id):
        return [order_summary(row) for row in rows(self._request("order_report", order_id=order_id), "Order status")]

    def history(self, order_id):
        response = self._request("order_history", order_id=order_id)
        payload = response.get("data") if isinstance(response, dict) else None
        # Kotak has returned both a direct envelope and a double-wrapped envelope
        # ({"data": {"stat": ..., "data": [...]}}) across SDK versions.
        envelope = payload if isinstance(payload, dict) and "data" in payload else response
        return [order_summary(row) for row in rows(envelope, "Order history")]

    def trades(self):
        return rows(self._request("trade_report"), "Trade book", allow_empty=True)

    def positions(self):
        return self.positions_by_product()["CNC"]

    def positions_by_product(self):
        raw = rows(self._request("positions"), "Positions", allow_empty=True)
        positions = {"CNC": [], "MIS": []}
        for row in raw:
            if row.get("exSeg") != "nse_cm" or row.get("prod") not in positions:
                continue
            buys = quantity(row.get("cfBuyQty")) + quantity(row.get("flBuyQty"))
            sells = quantity(row.get("cfSellQty")) + quantity(row.get("flSellQty"))
            positions[row["prod"]].append({"symbol": str(row.get("trdSym", "")), "token": str(row.get("tok", "")),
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

    def place(self, symbol, side, price, tag, *, product="CNC"):
        return self._request(
            "place_order",
            exchange_segment="nse_cm", product=product, price=str(price), order_type="L",
            quantity="1", validity="DAY", trading_symbol=symbol, transaction_type=side,
            amo="NO", disclosed_quantity="0", trigger_price="0", tag=tag,
        )

    def modify(self, order_id, price):
        return self._request("modify_order", order_id=order_id, price=str(price), order_type="L", quantity="1",
                             validity="DAY", trigger_price="0", disclosed_quantity="0", amo="NO")

    def cancel(self, order_id):
        return self._request("cancel_order", order_id=order_id, amo="NO", isVerify=False)
