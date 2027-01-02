"""Published TejHQ NSE EOD JSON contract. Raw INR OHLC, exchange dates only."""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from fractions import Fraction
import json
import re
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from backend.market_data.datasets.normalize import SYMBOL_PATTERN
from backend.market_data.permissions import collection_gate
from backend.market_data.providers.request_budget import ProviderError, RateLimited, RequestBudget

PROVIDER_ID = "tejhq"
BASE_URL = "https://api.tejhq.dev"
MAX_BYTES = 2_000_000
ISIN_PATTERN = re.compile(r"IN[A-Z0-9]{9}[0-9]")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(path):
    try:
        request = Request(BASE_URL + path, headers={"Accept": "application/json"})
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ProviderError("Provider response is too large.")
        return json.loads(body, parse_float=Decimal)
    except HTTPError as exc:
        try:
            if exc.code == 429:
                value = exc.headers.get("Retry-After", "")
                try:
                    delay = int(value)
                except ValueError:
                    try:
                        delay = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
                    except (ValueError, TypeError):
                        delay = 10
                raise RateLimited(delay) from None
            raise ProviderError("Provider HTTP request failed.") from None
        finally:
            exc.close()


def _rows(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ProviderError("Invalid provider response envelope.")
    meta = payload.get("meta", {})
    if not isinstance(meta, dict) or meta.get("truncated") or meta.get("clipped"):
        raise ProviderError("Incomplete provider response envelope.")
    if any(not isinstance(row, dict) for row in payload["data"]):
        raise ProviderError("Invalid provider response row.")
    if "count" in meta and meta["count"] != len(payload["data"]):
        raise ProviderError("Provider response row count does not match its metadata.")
    return payload["data"]


def _date(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ProviderError("Provider requires an ISO exchange date.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ProviderError("Provider requires an ISO exchange date.") from None


def _positive_number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ProviderError("Invalid provider number.") from None
    if not number.is_finite() or not 0 < number <= 10**10 or number.as_tuple().exponent < -12:
        raise ProviderError("Invalid provider number.")
    return number


class TejhqProvider:
    """Optional keyless transport. The application permission policy is fail-closed."""

    def __init__(self, *, enabled=False, transport=None, budget=None):
        self.enabled = enabled
        self.transport = transport or _get_json
        self.budget = budget or RequestBudget()

    @property
    def collection_enabled(self):
        return self.enabled and collection_gate([PROVIDER_ID])["eligible"]

    def _fetch(self, path):
        if not self.collection_enabled:
            raise ProviderError("TejHQ automated collection is disabled by policy.")
        def request():
            payload = self.transport(path)
            _rows(payload)
            return payload

        return self.budget.call(request)

    @staticmethod
    def _symbol(symbol):
        if not isinstance(symbol, str) or len(symbol) > 30 or not SYMBOL_PATTERN.fullmatch(symbol):
            raise ProviderError("Invalid NSE ticker.")
        return quote(symbol, safe="")

    def snapshot(self, day):
        return self._fetch(f"/v1/snapshot/nse?date={day.isoformat()}")

    def actions(self, symbol):
        return self._fetch(f"/v1/actions/{self._symbol(symbol)}")


def normalize_snapshot(day, payload, watchlist):
    rows = []
    prices = _rows(payload)
    # TejHQ's keyless export holds the date in the resource path and can omit
    # meta entirely. If the server does echo the request, require a match.
    meta = payload.get("meta", {})
    if (meta.get("date", day.isoformat()) != day.isoformat()
            or str(meta.get("exchange", "NSE")).upper() != "NSE"):
        raise ProviderError("Snapshot metadata does not match the requested NSE session.")
    for price in prices:
        symbol = price.get("symbol")
        if not isinstance(symbol, str) or symbol not in watchlist:
            continue
        if "date" in price and _date(price["date"]) != day:
            raise ProviderError("Snapshot row does not match its NSE session.")
        # The documented series field is required to distinguish EQ from BE/BZ.
        series = price.get("series")
        if isinstance(series, str) and series and series != "EQ":
            continue
        if series != "EQ":
            raise ProviderError("Provider daily row has an unverified NSE series.")
        if any(field in price for field in ("adj_close", "adj_factor_cumulative")):
            raise ProviderError("The pilot accepts raw prices only.")
        isin = price.get("isin")
        if not isinstance(isin, str) or not ISIN_PATTERN.fullmatch(isin):
            raise ProviderError("Provider daily row has no valid historical ISIN.")
        volume = price.get("volume")
        if type(volume) is not int or not 0 <= volume < 2**63:
            raise ProviderError("Invalid provider share volume.")
        rows.append({
            "token": isin, "trade_date": day, "symbol": symbol, "isin": isin, "series": "EQ",
            **{key: _positive_number(price.get(key)) for key in ("open", "high", "low", "close")},
            "volume": volume,
        })
    return rows


def normalize_actions(symbol, payload, start, end, available_on, identity_by_day):
    actions, skipped = [], 0
    for row in _rows(payload):
        if row.get("exchange") != "NSE":
            continue
        ex_date = _date(row.get("ex_date"))
        if not start <= ex_date <= end:
            continue
        kind = row.get("type")
        if kind not in {"split", "bonus"} or identity_by_day.get(ex_date) != row.get("isin"):
            skipped += 1
            continue
        if row.get("symbol", symbol) != symbol or not identity_by_day.get(ex_date):
            skipped += 1
            continue
        if kind == "split":
            ratio = Fraction(_positive_number(row.get("face_value_from"))) / Fraction(
                _positive_number(row.get("face_value_to")))
        else:
            added, old = row.get("ratio_num"), row.get("ratio_den")
            if type(added) is not int or type(old) is not int or min(added, old) <= 0:
                raise ProviderError("Invalid provider bonus ratio.")
            ratio = Fraction(added + old, old)
        if max(ratio.numerator, ratio.denominator) >= 2**63:
            raise ProviderError("Invalid provider action ratio.")
        actions.append({
            "token": row["isin"], "kind": kind, "numerator": ratio.numerator,
            "denominator": ratio.denominator, "effective_date": ex_date, "available_on": available_on,
        })
    return actions, skipped
