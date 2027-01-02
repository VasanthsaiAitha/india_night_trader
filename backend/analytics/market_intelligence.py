"""Deterministic market intelligence for Indian cash equities (Phase 1).

Research-only shadow engine. Evaluates overall market conditions from
NIFTY 50, BANK NIFTY and INDIA VIX candles plus market breadth, without
contacting a broker, downloading market data or placing orders. Every
judgement is evidence-gated: missing or stale evidence yields "Insufficient
evidence" rather than a fabricated classification.

Disabled by default: nothing runs unless an explicit caller invokes the engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Mapping, Optional, Sequence

from backend.core.market_time import IST, NSE_CALENDAR, current_trading_date
from backend.market_data.cache import Candle
from backend.analytics.intelligence_common import (
    CALCULATED,
    OFFICIAL,
    Evidence,
    advance_decline, dated_candles,
    clamp,
    compute_index_indicators,
    closes,
    opening_gap,
    returns_list,
    score_band,
    volatility_band,
    volatility_of_returns,
)

NO_SUITABLE_STRATEGY = "NO SUITABLE STRATEGY"


def _vix_band(vix_level: float,
              low_max: float, normal_max: float,
              elevated_max: float, high_max: float) -> str:
    """Classify INDIA VIX on its own annualised-percentage scale."""
    if vix_level <= low_max:
        return VOLATILITY_LOW
    if vix_level <= normal_max:
        return VOLATILITY_NORMAL
    if vix_level <= elevated_max:
        return VOLATILITY_ELEVATED
    if vix_level <= high_max:
        return VOLATILITY_HIGH
    return VOLATILITY_EXTREME

# Market condition classifications.
STRONG_BULLISH = "Strong bullish"
BULLISH = "Bullish"
SIDEWAYS = "Sideways"
BEARISH = "Bearish"
STRONG_BEARISH = "Strong bearish"
INSUFFICIENT_EVIDENCE = "Insufficient evidence"

# Volatility classifications (kept separate from market direction).
VOLATILITY_LOW = "Low"
VOLATILITY_NORMAL = "Normal"
VOLATILITY_ELEVATED = "Elevated"
VOLATILITY_HIGH = "High"
VOLATILITY_EXTREME = "Extreme"

DEFAULT_CONFIG = {
    # Maximum trading sessions between last index candle and as_of.
    "max_daily_session_age": 3,
    # Minimum candles required on an index before it contributes evidence.
    "min_index_candles": 21,
    # Minimum distinct stocks required to report breadth.
    "min_breadth_symbols": 10,
    # Lookback for momentum and trend (days).
    "momentum_window": 5,
    "trend_ema_window": 20,
    "volatility_window": 20,
    # Opening gap beyond this many bps is treated as meaningful.
    "gap_significance_bps": 25.0,
    # Volatility bands (daily standard deviation of returns).
    "vol_low_max": 0.010,
    "vol_normal_max": 0.020,
    "vol_elevated_max": 0.030,
    "vol_high_max": 0.050,
    # VIX levels (VIX is quoted as an annualised percentage).
    "vix_low_max": 13.0,
    "vix_normal_max": 18.0,
    "vix_elevated_max": 25.0,
    "vix_high_max": 35.0,
    # Classification score bands (score is -1 to +1).
    "strong_bullish_min": 0.60,
    "bullish_min": 0.20,
    "bearish_max": -0.20,
    "strong_bearish_max": -0.60,
    # Component weights for the overall market score (sum to 1.0 over available).
    "weight_nifty_trend": 0.25,
    "weight_nifty_momentum": 0.20,
    "weight_nifty_gap": 0.10,
    "weight_banknifty_trend": 0.15,
    "weight_breadth": 0.20,
    "weight_vix": 0.10,
}

# Recognised index symbols. The engine never hard-codes values for these;
# it only reports whatever cached evidence is supplied.
NIFTY_50 = "NIFTY 50"
BANK_NIFTY = "BANK NIFTY"
INDIA_VIX = "INDIA VIX"

INDEX_SYMBOLS = (NIFTY_50, BANK_NIFTY, INDIA_VIX)


def _session_age_days(last_date: Optional[date], as_of: date) -> Optional[int]:
    """Completed NSE trading sessions strictly after ``last_date`` up to ``as_of``.

    Same-day evidence has age 0. Weekends and exchange holidays are skipped.
    Mirrors the scanner's freshness gate so both layers agree.
    """
    if last_date is None or last_date > as_of:
        return None
    age = 0
    day = last_date
    while day < as_of:
        day = date.fromordinal(day.toordinal() + 1)
        if NSE_CALENDAR.is_historical_trading_day(day):
            age += 1
    return age


def _is_stale(last_date: Optional[date], as_of: date, max_age: int) -> bool:
    if last_date is None:
        return True
    age = _session_age_days(last_date, as_of)
    return age is None or age > max_age


@dataclass
class IndexCondition:
    """Condition of one market index."""

    symbol: str
    available: bool
    source: str  # official | calculated | missing
    close_inr: Optional[float] = None
    trend: Optional[str] = None          # up / down / sideways
    trend_score: Optional[float] = None   # -100 to 100
    momentum_pct: Optional[float] = None
    momentum_score: Optional[float] = None
    gap_pct: Optional[float] = None
    gap_score: Optional[float] = None
    volatility: Optional[float] = None
    volatility_score: Optional[float] = None
    candle_count: int = 0
    last_date: Optional[date] = None
    session_age: Optional[int] = None
    fresh: bool = False
    note: str = ""


@dataclass
class Breadth:
    """Market breadth from the stock universe."""

    available: bool
    advances: int = 0
    declines: int = 0
    unchanged: int = 0
    ratio: Optional[float] = None        # advances / declines
    ratio_score: Optional[float] = None  # -100 to 100
    symbol_count: int = 0
    note: str = ""


@dataclass
class MarketIntelligenceResult:
    """Complete Phase 1 market intelligence output."""

    as_of: date
    generated_at: str
    nifty: IndexCondition
    banknifty: IndexCondition
    vix: Optional[IndexCondition]
    breadth: Breadth
    condition: str                       # Strong bullish | Bullish | Sideways | Bearish | Strong bearish | Insufficient evidence
    condition_score: Optional[float]     # -1 to +1
    volatility_class: str                # Low | Normal | Elevated | High | Extreme | Insufficient evidence
    components: dict                     # per-component contributions to the condition score
    missing_evidence: list[str]
    disclosures: list[str]
    data_freshness: dict


class MarketIntelligenceEngine:
    """Evaluates overall market conditions deterministically from cached candles."""

    def __init__(self, *,
                 config: Optional[Mapping[str, object]] = None,
                 now: Optional[datetime] = None):
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)

    # ------------------------------------------------------------------ entry point
    def evaluate(self, *,
                 index_candles: Mapping[str, Sequence[Candle]],
                 breadth_candles: Mapping[str, Sequence[Candle]],
                 as_of: Optional[date] = None) -> MarketIntelligenceResult:
        """Run the full market intelligence evaluation.

        ``index_candles`` may contain any of ``NIFTY 50``, ``BANK NIFTY``,
        ``INDIA VIX``. Missing indices are reported as unavailable; the
        overall condition is "Insufficient evidence" when NIFTY 50 evidence
        is absent.
        """
        as_of = as_of or current_trading_date()
        max_age = int(self.cfg.get("max_daily_session_age", 3))

        nifty_candles = list(index_candles.get(NIFTY_50, []))
        banknifty_candles = list(index_candles.get(BANK_NIFTY, []))
        vix_candles = list(index_candles.get(INDIA_VIX, []))

        nifty = self._index_condition(NIFTY_50, nifty_candles, as_of, max_age)
        banknifty = self._index_condition(BANK_NIFTY, banknifty_candles, as_of, max_age)
        vix = self._index_condition(INDIA_VIX, vix_candles, as_of, max_age) if vix_candles else None

        breadth = self._breadth(breadth_candles, as_of)

        condition, condition_score, components = self._classify(
            nifty, banknifty, breadth, vix)
        volatility_class = self._volatility_class(nifty, vix)

        missing_evidence = []
        if not nifty.available:
            missing_evidence.append("NIFTY 50 candles unavailable or insufficient.")
        if not banknifty.available:
            missing_evidence.append("BANK NIFTY candles unavailable or insufficient.")
        if vix is None or not vix.available:
            missing_evidence.append("INDIA VIX candles unavailable.")
        if not breadth.available:
            missing_evidence.append(
                f"Market breadth unavailable (need >= {int(self.cfg['min_breadth_symbols'])} "
                "session-close pairs).")

        return MarketIntelligenceResult(
            as_of=as_of,
            generated_at=self.now.astimezone(timezone.utc).isoformat(),
            nifty=nifty,
            banknifty=banknifty,
            vix=vix,
            breadth=breadth,
            condition=condition,
            condition_score=condition_score,
            volatility_class=volatility_class,
            components=components,
            missing_evidence=missing_evidence,
            disclosures=self._disclosures(),
            data_freshness=self._freshness(nifty, banknifty, vix, breadth),
        )

    # ---------------------------------------------------------------- index
    def _index_condition(self, symbol: str, candles: Sequence[Candle],
                         as_of: date, max_age: int) -> IndexCondition:
        candles = dated_candles(candles, as_of)
        if not candles:
            return IndexCondition(symbol=symbol, available=False, source="missing",
                                  note="No index candles supplied.")
        last_date = candles[-1].trade_date
        source = OFFICIAL if symbol in INDEX_SYMBOLS else CALCULATED
        fresh = not _is_stale(last_date, as_of, max_age)
        condition = IndexCondition(
            symbol=symbol, available=False, source=source,
            close_inr=candles[-1].close / 100.0,
            candle_count=len(candles), last_date=last_date,
            session_age=_session_age_days(last_date, as_of),
            fresh=fresh,
        )
        if not fresh:
            condition.note = (
                f"Stale index evidence: last candle {last_date.isoformat()} is "
                f"{condition.session_age} session(s) old (max {max_age}).")
            return condition

        computed = compute_index_indicators(candles, as_of, self.cfg)
        ev = computed["evidence"]
        condition.available = True

        trend = ev["trend"]
        if trend.available:
            condition.trend_score = trend.score
            condition.trend = ("up" if trend.value > 0 else "down" if trend.value < 0 else "sideways")
        mom = ev["momentum"]
        if mom.available:
            condition.momentum_pct = mom.value
            condition.momentum_score = mom.score
        gap = ev["gap"]
        if gap.available:
            condition.gap_pct = gap.value
            condition.gap_score = gap.score
        vol = ev["volatility"]
        if vol.available:
            condition.volatility = vol.value
            condition.volatility_score = vol.score
        condition.note = computed["indicators"].get("note", "")
        return condition

    # ---------------------------------------------------------------- breadth
    def _breadth(self, candles_by_symbol: Mapping[str, Sequence[Candle]],
                 as_of: date) -> Breadth:
        min_symbols = int(self.cfg.get("min_breadth_symbols", 10))
        advances, declines, unchanged = advance_decline(candles_by_symbol, as_of)
        total = advances + declines + unchanged
        breadth = Breadth(available=False, advances=advances, declines=declines,
                          unchanged=unchanged, symbol_count=total)
        if total < min_symbols:
            breadth.note = (f"Only {total} symbols have session-close pairs; "
                            f"need at least {min_symbols} for breadth.")
            return breadth
        breadth.available = True
        if declines > 0:
            breadth.ratio = advances / declines
        elif advances > 0:
            breadth.ratio = float(advances)  # all advancing
        else:
            breadth.ratio = 0.0
        # Score: neutral at ratio 1.0, bullish above, bearish below.
        breadth.ratio_score = 100.0 * (advances - declines) / total
        breadth.note = (f"{advances} advancing / {declines} declining / "
                        f"{unchanged} unchanged (ratio {breadth.ratio:.2f}).")
        return breadth

    # ---------------------------------------------------------------- classification
    def _classify(self, nifty: IndexCondition, banknifty: IndexCondition,
                  breadth: Breadth, vix: Optional[IndexCondition]):
        """Combine evidence into a -1 to +1 score and a condition band."""
        weights = {
            "nifty_trend": float(self.cfg["weight_nifty_trend"]),
            "nifty_momentum": float(self.cfg["weight_nifty_momentum"]),
            "nifty_gap": float(self.cfg["weight_nifty_gap"]),
            "banknifty_trend": float(self.cfg["weight_banknifty_trend"]),
            "breadth": float(self.cfg["weight_breadth"]),
            "vix": float(self.cfg["weight_vix"]),
        }

        contributions: dict[str, float] = {}
        active_weights: dict[str, float] = {}

        def add(key: str, score: Optional[float], weight: float):
            if score is not None:
                contributions[key] = score / 100.0
                active_weights[key] = weight

        if nifty.available:
            if nifty.trend_score is not None:
                add("nifty_trend", nifty.trend_score, weights["nifty_trend"])
            if nifty.momentum_score is not None:
                add("nifty_momentum", nifty.momentum_score, weights["nifty_momentum"])
            if nifty.gap_score is not None:
                add("nifty_gap", nifty.gap_score, weights["nifty_gap"])
        if banknifty.available and banknifty.trend_score is not None:
            add("banknifty_trend", banknifty.trend_score, weights["banknifty_trend"])
        if breadth.available and breadth.ratio_score is not None:
            add("breadth", breadth.ratio_score, weights["breadth"])
        weight_sum = sum(active_weights.values())
        if weight_sum <= 0 or nifty.trend_score is None:
            condition = INSUFFICIENT_EVIDENCE
            score = None
        else:
            score = sum(contributions[k] * active_weights[k] for k in contributions) / weight_sum
            condition = score_band(
                score,
                float(self.cfg["strong_bullish_min"]),
                float(self.cfg["bullish_min"]),
                float(self.cfg["bearish_max"]),
                float(self.cfg["strong_bearish_max"]),
            )

        components = {
            key: round(contributions.get(key, 0.0) * active_weights.get(key, 0.0), 4)
            for key in weights
        }
        components["weight_sum"] = round(weight_sum, 4)
        components["score"] = round(score, 4) if score is not None else None
        return condition, score, components

    # ---------------------------------------------------------------- volatility
    def _volatility_class(self, nifty: IndexCondition,
                          vix: Optional[IndexCondition]) -> str:
        """Separate volatility classification.

        INDIA VIX is quoted as an annualised percentage and is classified on
        its own VIX scale. NIFTY daily volatility is classified on the daily
        returns scale. When both exist, the higher classification wins.
        """
        vix_level = vix.close_inr if (vix is not None and vix.available) else None
        daily_vol = nifty.volatility if nifty.available else None

        classifications: list[str] = []
        if vix_level is not None:
            classifications.append(_vix_band(
                vix_level,
                float(self.cfg["vix_low_max"]),
                float(self.cfg["vix_normal_max"]),
                float(self.cfg["vix_elevated_max"]),
                float(self.cfg["vix_high_max"]),
            ))
        if daily_vol is not None:
            classifications.append(volatility_band(
                daily_vol, None,
                float(self.cfg["vol_low_max"]), float(self.cfg["vol_normal_max"]),
                float(self.cfg["vol_elevated_max"]), float(self.cfg["vol_high_max"]),
            ))
        if not classifications:
            return "Insufficient evidence"
        # Take the more severe classification.
        order = ["Low", "Normal", "Elevated", "High", "Extreme",
                 "Insufficient evidence"]
        return max(classifications, key=lambda c: order.index(c))

    # ---------------------------------------------------------------- reporting
    def _freshness(self, nifty: IndexCondition, banknifty: IndexCondition,
                   vix: Optional[IndexCondition], breadth: Breadth) -> dict:
        def info(cond: IndexCondition) -> dict:
            return {
                "available": cond.available,
                "last_date": cond.last_date.isoformat() if cond.last_date else None,
                "session_age": cond.session_age,
                "fresh": cond.fresh,
            }
        return {
            "nifty_50": info(nifty),
            "bank_nifty": info(banknifty),
            "india_vix": info(vix) if vix else {"available": False, "last_date": None,
                                                "session_age": None, "fresh": False},
            "breadth_available": breadth.available,
            "breadth_symbol_count": breadth.symbol_count,
            "generated_at_ist": self.now.astimezone(IST).isoformat(),
        }

    def _disclosures(self) -> list[str]:
        return [
            "Market intelligence is PAPER research only. No orders are placed and no broker is contacted.",
            "Classifications are deterministic heuristics, not validated probabilities or investment advice.",
            "All values are derived from cached/local candles only; no external market data is downloaded.",
            "Missing or stale evidence yields 'Insufficient evidence'; nothing is fabricated.",
            "Volatility is classified separately from market direction.",
        ]
