"""Independent, read-only NSE discovery. No trading credentials beyond the market API key."""
import csv
import io
import json
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from backend.core.paths import ROOT
from urllib.parse import urlsplit

import httpx
from backend.accounting.charges import estimate_charges
from backend.brokers.kotak.session import BrokerRequests
from backend.core.market_time import IST
from backend.core.market_time import timestamp
from backend.core.file_io import atomic_write
from backend.market_data.screening import screen


def master(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    reader.fieldnames = [k.strip() for k in reader.fieldnames or []]
    required = set("pSymbol pGroup pExchSeg pTrdSymbol pISIN dTickSize lLotSize pDesc".split())
    if not required.issubset(reader.fieldnames):
        raise ValueError("Incomplete master")
    instruments, names = {}, set()
    for r in reader:
        if None in r or None in r.values():
            raise ValueError("Truncated master")
        symbol, token = r["pTrdSymbol"], r["pSymbol"]
        if (r["pExchSeg"] != "nse_cm" or r["pGroup"] != "EQ" or r["lLotSize"] != "1"
                or not re.fullmatch(r"INE[A-Z0-9]{4}01[0-9]{3}", r["pISIN"])
                or not re.fullmatch(r"[A-Z0-9&.-]+-EQ", symbol)
                or not re.fullmatch(r"[1-9][0-9]*", token)
                or not r["dTickSize"].isdigit() or int(r["dTickSize"]) <= 0):
            continue
        if token in instruments or symbol in names:
            raise ValueError("Ambiguous master")
        names.add(symbol)
        instruments[token] = dict(symbol=symbol, token=token, tick=int(r["dTickSize"]),
                                  isin=r["pISIN"], name=r["pDesc"])
    if not instruments:
        raise ValueError("Empty universe")
    return dict(rows=reader.line_num-1, instruments=instruments)


def evaluate(stock, q, now, budget, cap):
    if q is None:
        return "Missing or duplicate quote"
    try:
        if q["display_symbol"] != stock["symbol"] or q["exchange"] != "nse_cm":
            return "Identity mismatch"
        at = datetime.fromtimestamp(int(q["lstup_time"]), timezone.utc)
        if not 0 <= (now-at).total_seconds() <= 30:
            return "Stale or future quote"
        volume = int(q["last_volume"])
        if volume < 10000:
            return "Low volume"
        low, high, last = (Decimal(str(x)) for x in (q["ohlc"]["low"], q["ohlc"]["high"], q["ltp"]))
        if not 0 < low <= last <= high or high > low * Decimal("1.10"):
            return "Invalid or excessive daily range"
        def best(side, choose):
            return choose((Decimal(str(x["price"])), int(x["quantity"]))
                          for x in q["depth"][side] if int(x["quantity"]) > 0)
        bid, bs = best("buy", max)
        ask, size = best("sell", min)
        tick = Decimal(stock["tick"])/100
        if min(bs, size) < 10 or not 2*tick < bid <= ask or bid % tick or ask % tick:
            return "Invalid or thin depth"
        cost = sum(Decimal(estimate_charges("MIS", side, ask)["total"]) for side in "BS")
        if ask + cost > budget or ask >= cap:
            return "Budget or price cap"
        row = dict(symbol=stock["symbol"], timestamp=at.isoformat(), bid=bid, ask=ask,
                   bid_size=bs, ask_size=size)
        if not screen(dict(feed_status="ready", quotes=[row]), now, cap, budget):
            return "Wide spread"
        friction = (ask-bid+cost)*10000/ask
        if friction > 60:
            return "Excessive estimated costs"
        # A pullback below the observed bid still requires a subsequent engine signal.
        entry = bid-tick
        distance = max(1, int(entry/tick/100))*tick
        return dict(symbol=stock["symbol"], at=at.isoformat(), volume=volume,
                    score=round(float(friction), 4), costs=str(cost),
                    rule=dict(buy_limit=float(entry), stop=float(entry-distance), target=float(entry+2*distance)))
    except (KeyError, TypeError, ArithmeticError, ValueError, OverflowError, OSError):
        return "Incomplete or invalid data"


class Discovery(BrokerRequests):
    def __init__(self, *, consumer_key=None):
        self.consumer_key = consumer_key
        self.lock = threading.Lock()
        self._guard = threading.RLock()
        self.health, self.cooldown = {}, {}
        self.next_read = self.next_batch = 0
        self.client = self.day = None
        self.cursor = 0
        self.samples = {}
        # Market-driven ranking order (list of symbols in priority order). When
        # set, discovery scans the universe in this order instead of arbitrary
        # token order, replacing token-ordered discovery with market-driven
        # ranking. Set via set_ranking_order() or build_ranked_discovery().
        self.ranking_order = None

    def observe(self, response):
        self.http = response.status_code
        self.retry_after = response.headers.get("Retry-After")

    def _once(self, generation, method, **kwargs):
        if method == "master_csv":
            with httpx.Client(timeout=20, event_hooks={"response":[self.observe]}) as client:
                response = client.get(kwargs["url"])
                response.raise_for_status()
                return response.content.decode("utf-8-sig")
        if self.client is None:
            os.environ["NEO_LOG_FILE_ENABLED"] = "false"
            from neo_api_client import NeoAPI
            from backend.brokers.kotak.credentials import local_credential
            self.client = NeoAPI(consumer_key=self.consumer_key or local_credential(
                                     "NEO_CONSUMER_KEY", "", allow_prompt=False),
                                 environment="prod")
            self.client.api_client.rest_client.session.event_hooks["response"].append(self.observe)
        return getattr(self.client, method)(**kwargs)

    def load(self, day):
        path = ROOT / "output/discovery" / (day+".json")
        if path.exists():
            data = json.loads(path.read_text(encoding="utf8"))
        else:
            url = self._request(None, "scrip_master", exchange_segment="nse_cm")
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com":
                raise ValueError("Unexpected master host")
            data = master(self._request(None, "master_csv", url=url))
            if len(data["instruments"]) < 500:
                raise ValueError("Suspect incomplete NSE master")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, json.dumps(data))
        self.data, self.day, self.cursor, self.samples = data, day, 0, {}
        self.health["master"] = "daily cache ready"

    def set_ranking_order(self, tokens):
        """Set the market-driven scanning order (list of symbols in priority order).

        When set, discovery scans the universe in this order instead of
        arbitrary token order. Symbols absent from the current master are
        skipped. Open positions are preserved: ranking only orders candidate
        evaluation, it never forces dropping an existing position.

        An empty list means no symbols are eligible — discovery returns no
        candidates rather than falling back to token order.
        """
        self.ranking_order = list(tokens)
        # Clear stale samples from previous rankings so they are not
        # evaluated against the new (possibly empty) shortlist.
        self.samples.clear()
        self.cursor = 0

    def scan(self, budget, cap):
        budget, cap = Decimal(str(budget)), Decimal(str(cap))
        if not (0 < budget <= 10**9 and 0 < cap <= 10**9):
            raise ValueError("Invalid limits")
        with self.lock:
            day = datetime.now(IST).date().isoformat()
            if day != self.day:
                self.load(day)
            universe = self.data["instruments"]
            if time.monotonic() >= self.next_batch:
                if self.ranking_order is not None:
                    # Ranking order is set (even if empty): use it exclusively.
                    ordered = [t for t in self.ranking_order if t in universe]
                    pool = ordered
                    # Filter saved samples to only those in the active ranking.
                    if self.samples:
                        active = set(ordered)
                        self.samples = {t: q for t, q in self.samples.items()
                                        if t in active}
                else:
                    pool = sorted(universe)
                if not pool:
                    self.samples.clear()
                    self.cursor = 0
                    self.next_batch = time.monotonic() + 3
                    raise ValueError("Universe is empty")
                batch = pool[self.cursor:self.cursor + 10]
                if not batch:
                    self.cursor = 0
                    batch = pool[self.cursor:self.cursor + 10]
                self.next_batch = time.monotonic() + 3
                try:
                    rows = self._request(None, "quotes", instrument_tokens=[
                        dict(exchange_segment="nse_cm", instrument_token=t) for t in batch], quote_type="all")
                    if not isinstance(rows, list):
                        raise ValueError("Unavailable quotes")
                    found = {}
                    for q in rows:
                        t = str(q["exchange_token"])
                        found[t] = None if t in found else q
                    self.samples.update({t: found.get(t) for t in batch})
                    self.cursor = (self.cursor + len(batch)) % len(pool)
                except Exception:
                    self.samples.clear()
                    raise
            now = datetime.now(timezone.utc)
            reasons, candidates = Counter(), []
            for token, quote in self.samples.items():
                result = evaluate(universe[token], quote, now, budget, cap)
                if isinstance(result, str):
                    reasons[result] += 1
                else:
                    candidates.append(result)
            candidates.sort(key=lambda x: (x["score"], -x["volume"], x["symbol"]))
            return dict(rows=self.data["rows"], discovered=len(universe), scanned=len(self.samples),
                        rejected=sum(reasons.values()), reasons=reasons, candidates=candidates,
                        health=dict(self.health), as_of=now.isoformat(),
                        sampled=len(self.samples), master=len(universe))


def build_ranked_discovery(cache, instruments, config=None, *, as_of=None,
                           lookback_days=90, include_rejected=False):
    """Wire a MarketRanker into a Discovery instance.

    The returned discovery scans the universe in market-driven ranking priority
    order instead of arbitrary token order. Returns ``(discovery, result)``
    where ``result`` is the full MarketRanker output (shortlist, rejected,
    per-stock scores and rejection reasons).

    Open positions are preserved: ranking only orders candidate evaluation, it
    never forces dropping an existing position.

    By default, only shortlisted symbols are included in the scan queue. Set
    ``include_rejected=True`` to also scan rejected symbols (lower priority).
    """
    from backend.market_data.ranking import MarketRanker

    ranker = MarketRanker(cache, instruments, config=config, as_of=as_of,
                          lookback_days=lookback_days)
    result = ranker.rank()
    # Only include shortlisted symbols by default; rejected symbols are excluded
    # from the scan queue to avoid wasting API calls on screened-out instruments.
    order = [s.token for s in result.shortlist]
    if include_rejected:
        order.extend(s.token for s in result.rejected)
    disc = Discovery()
    disc.set_ranking_order(order)
    return disc, result


discovery = Discovery()
