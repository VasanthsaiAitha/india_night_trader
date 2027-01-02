"""Configurable research stages for full-universe candidate screening.

Expresses the pipeline as named stages with configurable thresholds and
**measured** drop-off at each boundary. Nothing is hardcoded to a shortlist
size and no stage is forced to emit candidates: a stage may legitimately return
zero, and ``NO SUITABLE_STOCKS`` remains a valid final outcome.

Stages
------
1. ``universe``          -- eligible dated NSE master.
2. ``fresh_history``     -- fresh daily evidence within the session-age budget.
3. ``budget_liquidity``  -- affordable, liquid, complete, volatility-bounded.
4. ``technical_rank``    -- factor scoring and ranking.
5. ``intraday_shortlist``-- optional hand-off for future intraday evaluation.
6. ``final_ranking``     -- final ordered candidate list.
7. ``strategy_fit``      -- registered-strategy compatibility.

Design rules
------------
* No stage hardcodes an output size. ``shortlist_size`` is advisory metadata for
  a *future* intraday stage and never truncates the candidate list here.
* Every drop is attributed to exactly one stage with an explicit reason.
* Costs are counted once (fees + full round-trip spread), shared with the
  dynamic scanner's factor definitions.
* No broker, no network, no cache writes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Mapping, Optional, Sequence

from backend.core.market_time import NSE_CALENDAR
from backend.market_data.cache import Candle, compute_indicators
from backend.market_data.dynamic_scan import (
    DEFAULT_SCAN_CONFIG,
    NO_SUITABLE_STOCKS,
    affordable_quantity,
)

log = logging.getLogger(__name__)

STAGE_ORDER = (
    "universe",
    "fresh_history",
    "budget_liquidity",
    "technical_rank",
    "intraday_shortlist",
    "final_ranking",
    "strategy_fit",
)

STAGE_LABELS = {
    "universe": "Eligible dated NSE universe",
    "fresh_history": "Fresh historical data",
    "budget_liquidity": "Budget and liquidity eligibility",
    "technical_rank": "Technical ranking",
    "intraday_shortlist": "Shortlist for future intraday evaluation",
    "final_ranking": "Final candidate ranking",
    "strategy_fit": "Strategy compatibility",
}


@dataclass
class StageResult:
    stage: str
    label: str
    entered: int
    passed: int
    dropped: int
    drop_reasons: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "stage": self.stage,
            "label": self.label,
            "entered": self.entered,
            "passed": self.passed,
            "dropped": self.dropped,
            "drop_reasons": dict(self.drop_reasons),
            "pass_rate_percentage": round(self.passed / self.entered * 100.0, 2)
            if self.entered else 0.0,
        }


@dataclass
class StageCandidate:
    token: str
    symbol: str
    score: Optional[float] = None
    quantity: int = 0
    price_paise: int = 0
    avg_volume: Optional[int] = None
    atr_pct: Optional[float] = None
    last_session: Optional[str] = None
    session_age: Optional[int] = None
    strategy_fit: dict = field(default_factory=dict)
    dropped_at: Optional[str] = None
    drop_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "token": self.token,
            "symbol": self.symbol,
            "score": round(self.score, 4) if self.score is not None else None,
            "quantity": self.quantity,
            "price_inr": round(self.price_paise / 100.0, 2),
            "avg_volume": self.avg_volume,
            "atr_pct": round(self.atr_pct, 4) if self.atr_pct is not None else None,
            "last_session": self.last_session,
            "session_age": self.session_age,
            "strategy_fit": dict(self.strategy_fit),
            "dropped_at": self.dropped_at,
            "drop_reason": self.drop_reason,
        }


def default_stage_config(**overrides) -> dict:
    cfg = {
        # stage 2
        "max_daily_session_age": 3,
        "min_daily_candles": 20,
        "historical_research_mode": False,
        # Completeness denominator: sessions the evidence window actually spans,
        # capped by this lookback. Not a fixed divisor.
        "lookback_days": 90,
        # stage 3
        "min_avg_volume": 20_000,
        "min_completeness": 0.60,
        "max_atr_pct": 0.10,
        # stage 4
        "min_score": 25.0,
        # stage 5: advisory only -- never truncates
        "shortlist_size": None,
        "intraday_provider_configured": False,
        # stage 7
        "require_strategy_fit": False,
    }
    cfg.update(overrides)
    return cfg


class StagedScanner:
    """Runs the seven research stages and reports measured drop-off."""

    def __init__(self, config: Optional[Mapping] = None, *,
                 session_day: Optional[Callable[[date], bool]] = None,
                 instrument_id_valid: Optional[Callable[[str], bool]] = None):
        self.cfg = default_stage_config(**dict(config or {}))
        self.session_day = session_day or NSE_CALENDAR.is_historical_trading_day
        self.instrument_id_valid = instrument_id_valid or str.isdigit

    # ------------------------------------------------------------- helpers
    def _session_age(self, last_session: date, as_of: date) -> Optional[int]:
        if last_session is None or last_session > as_of:
            return None
        return self._expected_sessions_between(last_session + timedelta(days=1), as_of)

    def _expected_sessions_between(self, start: date, end: date) -> int:
        """Verified trading sessions in ``[start, end]`` inclusive."""
        if start > end:
            return 0
        total = 0
        day = start
        while day <= end:
            if self.session_day(day):
                total += 1
            day += timedelta(days=1)
        return total

    def _expected_sessions(self, as_of: date) -> int:
        return self._expected_sessions_between(
            as_of - timedelta(days=int(self.cfg["lookback_days"])), as_of)

    def run(
        self,
        instruments: Mapping[str, Mapping],
        *,
        budget_inr,
        as_of: date,
        daily_provider: Optional[Callable[[str], Sequence[Candle]]] = None,
        intraday_provider: Optional[Callable[[str], Sequence[Candle]]] = None,
        now: Optional[datetime] = None,
    ) -> dict:
        budget = Decimal(str(budget_inr))
        stamp = now or datetime.now(timezone.utc)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)

        stages: list[StageResult] = []
        # stage 1 -- universe
        pool: list[StageCandidate] = []
        master_total = len(instruments)
        drop: dict[str, int] = {}
        for token, inst in instruments.items():
            symbol = inst.get("symbol") if isinstance(inst, Mapping) else None
            if not (isinstance(symbol, str) and symbol.endswith("-EQ")):
                drop["not_an_eq_symbol"] = drop.get("not_an_eq_symbol", 0) + 1
                continue
            tok = inst.get("token")
            if tok is None or not self.instrument_id_valid(str(tok)):
                drop["invalid_token"] = drop.get("invalid_token", 0) + 1
                continue
            pool.append(StageCandidate(token=str(tok), symbol=symbol))

        stages.append(StageResult(
            "universe", STAGE_LABELS["universe"], master_total, len(pool),
            master_total - len(pool), drop))

        # stage 2 -- fresh history
        survivors, drop = [], {}
        for c in pool:
            try:
                candles = list(daily_provider(c.token)) if daily_provider else []
            except Exception:  # noqa: BLE001
                candles = []
                drop["daily_lookup_failed"] = drop.get("daily_lookup_failed", 0) + 1
            if not candles:
                drop["no_daily_history"] = drop.get("no_daily_history", 0) + 1
                continue
            c.last_session = candles[-1].trade_date.isoformat()
            if candles[-1].trade_date > as_of:
                drop["future_evidence"] = drop.get("future_evidence", 0) + 1
                continue
            c.session_age = self._session_age(candles[-1].trade_date, as_of)
            if not self.cfg["historical_research_mode"] and \
                    c.session_age is not None and c.session_age > int(self.cfg["max_daily_session_age"]):
                drop[f"stale_{c.session_age}_sessions"] = drop.get(
                    f"stale_{c.session_age}_sessions", 0) + 1
                continue
            if len(candles) < int(self.cfg["min_daily_candles"]):
                drop["insufficient_candles"] = drop.get("insufficient_candles", 0) + 1
                continue
            c._candles = candles  # carried to the next stage without re-reading
            survivors.append(c)
        stages.append(StageResult(
            "fresh_history", STAGE_LABELS["fresh_history"], len(pool), len(survivors),
            len(pool) - len(survivors), drop))
        pool = survivors

        # stage 3 -- budget and liquidity
        expected_sessions = self._expected_sessions(as_of)
        survivors, drop = [], {}
        for c in pool:
            candles = getattr(c, "_candles", [])
            ind = compute_indicators(candles)
            c.price_paise = candles[-1].close
            c.avg_volume = ind["average_volume"]
            c.atr_pct = (ind["atr"] / c.price_paise) if (ind["atr"] and c.price_paise) else None
            # Completeness is measured against the trading sessions the evidence
            # window actually spans, capped by the configured lookback -- not a
            # hardcoded divisor that would reject every short fixture.
            span = self._expected_sessions_between(candles[0].trade_date,
                                                   candles[-1].trade_date)
            denominator = min(span, expected_sessions) or 1
            completeness = min(1.0, len(candles) / denominator)

            c.quantity = affordable_quantity(budget, c.price_paise)
            if c.quantity < 1:
                drop["budget_below_one_share"] = drop.get("budget_below_one_share", 0) + 1
                continue
            if c.avg_volume is None:
                drop["avg_volume_unavailable"] = drop.get("avg_volume_unavailable", 0) + 1
                continue
            if c.avg_volume < int(self.cfg["min_avg_volume"]):
                drop["low_average_volume"] = drop.get("low_average_volume", 0) + 1
                continue
            if completeness < float(self.cfg["min_completeness"]):
                drop["low_completeness"] = drop.get("low_completeness", 0) + 1
                continue
            if c.atr_pct is not None and c.atr_pct > float(self.cfg["max_atr_pct"]):
                drop["atr_above_max"] = drop.get("atr_above_max", 0) + 1
                continue
            survivors.append(c)
        stages.append(StageResult(
            "budget_liquidity", STAGE_LABELS["budget_liquidity"], len(pool), len(survivors),
            len(pool) - len(survivors), drop))
        pool = survivors

        # stage 4 -- technical ranking
        for c in pool:
            c.score = self._technical_score(c)
        ranked = sorted(pool, key=lambda c: (-(c.score or 0.0), c.symbol))
        stages.append(StageResult(
            "technical_rank", STAGE_LABELS["technical_rank"], len(pool), len(pool), 0, {}))

        # stage 5 -- intraday shortlist (advisory; never truncates)
        shortlist_size = self.cfg.get("shortlist_size")
        if self.cfg.get("intraday_provider_configured") and intraday_provider is not None:
            reachable = 0
            for c in ranked:
                try:
                    bars = list(intraday_provider(c.token) or [])
                except Exception:  # noqa: BLE001
                    bars = []
                if bars:
                    reachable += 1
            stages.append(StageResult(
                "intraday_shortlist", STAGE_LABELS["intraday_shortlist"],
                len(ranked), reachable, len(ranked) - reachable,
                {"no_intraday_evidence": len(ranked) - reachable}))
        else:
            stages.append(StageResult(
                "intraday_shortlist", STAGE_LABELS["intraday_shortlist"],
                len(ranked), len(ranked), 0, {"intraday_not_configured": len(ranked)}))
        # Deliberately no truncation: shortlist_size is advisory metadata only.
        pool = ranked

        # stage 6 -- final ranking (min_score floor only; no forced fill)
        floor = float(self.cfg["min_score"])
        kept = [c for c in pool if c.score is not None and c.score >= floor]
        dropped_count = len(pool) - len(kept)
        stages.append(StageResult(
            "final_ranking", STAGE_LABELS["final_ranking"], len(pool), len(kept),
            dropped_count,
            {"below_min_score": dropped_count} if dropped_count else {}))
        pool = kept

        # stage 7 -- strategy compatibility
        if self.cfg.get("require_strategy_fit"):
            survivors = [c for c in pool
                         if any(v is True for v in c.strategy_fit.values())]
            stages.append(StageResult(
                "strategy_fit", STAGE_LABELS["strategy_fit"], len(pool), len(survivors),
                len(pool) - len(survivors), {"no_fit": len(pool) - len(survivors)}))
            pool = survivors
        else:
            stages.append(StageResult(
                "strategy_fit", STAGE_LABELS["strategy_fit"], len(pool), len(pool), 0,
                {"fit_not_required": len(pool)}))

        no_suitable = not pool
        return {
            "as_of": as_of.isoformat(),
            "generated_at": stamp.astimezone(timezone.utc).isoformat(),
            "budget_inr": str(budget),
            "config": dict(self.cfg),
            "stages": [s.to_dict() for s in stages],
            "stage_order": list(STAGE_ORDER),
            "master_total": master_total,
            "candidates": [c.to_dict() for c in pool],
            "candidate_count": len(pool),
            "no_suitable_stocks": no_suitable,
            "outcome": NO_SUITABLE_STOCKS if no_suitable else "CANDIDATES AVAILABLE",
            "advisory_shortlist_size": shortlist_size,
            "disclosures": [
                "Research only. No orders, no broker contact, no cache writes.",
                "No stage is forced to emit candidates; NO SUITABLE STOCKS is valid.",
                "shortlist_size is advisory for a future intraday stage and never "
                "truncates the candidate list.",
            ],
        }

    def _technical_score(self, c: StageCandidate) -> Optional[float]:
        """Transparent daily-only composite. None when evidence is insufficient."""
        if c.atr_pct is None or not c.avg_volume:
            return None
        import math
        liq = max(0.0, min(100.0, 40.0 + 30.0 * math.log10(max(c.avg_volume, 1) / 20_000.0)))
        atr = c.atr_pct
        if atr < 0.0075:
            vol = 100.0 * (atr / 0.0075) * 0.5
        elif atr <= 0.02:
            vol = 50.0 + 50.0 * (atr - 0.0075) / (0.02 - 0.0075)
        elif atr <= 0.05:
            vol = 100.0 - 60.0 * (atr - 0.02) / 0.03
        else:
            vol = max(0.0, 40.0 - 40.0 * (atr - 0.05) / 0.05)
        return round(0.5 * liq + 0.5 * vol, 4)
