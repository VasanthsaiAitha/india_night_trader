"""Deterministic strategy compatibility (Phase 4).

Research-only shadow engine. Evaluates market-condition compatibility for the
ORB, Momentum and VWAP strategies and provides explainable suitability
assessments. All rules are research hypotheses. NO SUITABLE STRATEGY is a
valid outcome.

Disabled by default: nothing runs unless an explicit caller invokes the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Mapping, Optional, Sequence

from backend.core.market_time import IST, current_trading_date
from backend.analytics.market_intelligence import (
    BEARISH,
    BULLISH,
    MarketIntelligenceResult,
    SIDEWAYS,
    STRONG_BEARISH,
    STRONG_BULLISH,
)

NO_SUITABLE_STRATEGY = "NO SUITABLE STRATEGY"

STRATEGIES = ("opening_range", "momentum", "vwap")

# Default compatibility matrix: strategy -> market condition -> suitability.
# Each entry: (suitable, explanation).
# Compatibility is a research hypothesis, not a promise of performance.
DEFAULT_COMPATIBILITY = {
    "opening_range": {
        STRONG_BULLISH: (True, "Strong trend supports directional opening-range breakouts."),
        BULLISH: (True, "Bullish trend supports opening-range long bias."),
        SIDEWAYS: (False, "Sideways markets produce frequent false breakouts in the opening range."),
        BEARISH: (False, "Bearish pressure undermines opening-range breakout follow-through."),
        STRONG_BEARISH: (False, "Strong bearish trend favors breakdowns, not long breakouts."),
    },
    "momentum": {
        STRONG_BULLISH: (True, "Strong bullish trend is the ideal momentum environment."),
        BULLISH: (True, "Bullish conditions support momentum entries."),
        SIDEWAYS: (False, "Sideways markets lack the directional persistence momentum needs."),
        BEARISH: (False, "Bearish conditions work against long momentum setups."),
        STRONG_BEARISH: (False, "Strong bearish trend is adverse to long momentum."),
    },
    "vwap": {
        STRONG_BULLISH: (False, "Strong trending markets keep price away from VWAP, reducing mean-reversion setups."),
        BULLISH: (False, "Strongly bullish trends limit VWAP reversion opportunities."),
        SIDEWAYS: (True, "Sideways markets suit VWAP mean-reversion around the average price."),
        BEARISH: (False, "Bearish pressure makes VWAP long entries risky."),
        STRONG_BEARISH: (False, "Strong bearish trend is adverse to VWAP longs."),
    },
}

DEFAULT_CONFIG = {
    # Volatility above which ORB breakouts are considered unreliable.
    "volatility_orb_max": "High",
    # Volatility above which momentum is considered too risky.
    "volatility_momentum_max": "High",
    # Require NIFTY 50 to be available for any strategy assessment.
    "require_nifty": True,
}

VOLATILITY_SEVERITY = {
    "Low": 0, "Normal": 1, "Elevated": 2, "High": 3, "Extreme": 4,
    "Insufficient evidence": 1,
}


@dataclass
class StrategyCompatibility:
    """Suitability of one strategy under current market conditions."""

    strategy: str
    suitable: Optional[bool]   # None = unknown / missing evidence
    reason: str
    market_condition: str
    volatility_class: str
    volatility_blocked: bool
    missing_evidence: list[str]


@dataclass
class StrategyCompatibilityResult:
    """Complete Phase 4 strategy compatibility output."""

    as_of: date
    generated_at: str
    market_condition: str
    condition_score: Optional[float]
    volatility_class: str
    strategies: dict               # strategy -> StrategyCompatibility dict
    recommended: list[str]         # suitable strategies
    unsuitable: list[str]          # unsuitable strategies
    unknown: list[str]             # strategies with missing evidence
    outcome: str                   # suitable strategies or NO SUITABLE STRATEGY
    disclosures: list[str]


class StrategyCompatibilityEngine:
    """Evaluates strategy-market-condition compatibility deterministically."""

    def __init__(self, *,
                 config: Optional[Mapping[str, object]] = None,
                 compatibility: Optional[Mapping[str, Mapping[str, tuple]]] = None,
                 now: Optional[datetime] = None):
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)
        self.compatibility = dict(compatibility) if compatibility else dict(DEFAULT_COMPATIBILITY)
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)

    # --------------------------------------------------------------- entry point
    def evaluate(self, market: MarketIntelligenceResult) -> StrategyCompatibilityResult:
        """Assess each strategy against the market intelligence result."""
        condition = market.condition
        volatility_class = market.volatility_class

        strategies: dict[str, StrategyCompatibility] = {}
        recommended: list[str] = []
        unsuitable: list[str] = []
        unknown: list[str] = []

        for strategy in STRATEGIES:
            compat = self._assess_strategy(strategy, condition, volatility_class, market)
            strategies[strategy] = compat
            if compat.suitable is True:
                recommended.append(strategy)
            elif compat.suitable is False:
                unsuitable.append(strategy)
            else:
                unknown.append(strategy)

        if recommended:
            outcome = ", ".join(recommended)
        else:
            outcome = NO_SUITABLE_STRATEGY

        return StrategyCompatibilityResult(
            as_of=market.as_of,
            generated_at=self.now.astimezone(timezone.utc).isoformat(),
            market_condition=condition,
            condition_score=market.condition_score,
            volatility_class=volatility_class,
            strategies={name: self._compat_to_dict(c)
                        for name, c in strategies.items()},
            recommended=recommended,
            unsuitable=unsuitable,
            unknown=unknown,
            outcome=outcome,
            disclosures=self._disclosures(),
        )

    # --------------------------------------------------------------- single strategy
    def _assess_strategy(self, strategy: str, condition: str,
                         volatility_class: str,
                         market: MarketIntelligenceResult) -> StrategyCompatibility:
        missing: list[str] = []

        if (market.nifty is None or not market.nifty.available) and self.cfg.get("require_nifty", True):
            missing.append("NIFTY 50 evidence unavailable.")
            return StrategyCompatibility(
                strategy=strategy, suitable=None,
                reason="Cannot assess strategy without NIFTY 50 market evidence.",
                market_condition=condition,
                volatility_class=volatility_class,
                volatility_blocked=False,
                missing_evidence=missing,
        )

        matrix = self.compatibility.get(strategy, {})
        entry = matrix.get(condition)
        if entry is None:
            missing.append(f"No compatibility rule for condition '{condition}'.")
            return StrategyCompatibility(
                strategy=strategy, suitable=None,
                reason=f"No compatibility rule defined for {strategy} in '{condition}' markets.",
                market_condition=condition,
                volatility_class=volatility_class,
                volatility_blocked=False,
                missing_evidence=missing,
        )

        suitable, reason = entry

        # Volatility overlay: high/extreme volatility can block strategies even
        # when the direction-based rule says suitable.
        volatility_blocked = False
        vol_limit = str(self.cfg.get(f"volatility_{strategy}_max", "High"))
        limit_severity = VOLATILITY_SEVERITY.get(vol_limit, 3)
        actual_severity = VOLATILITY_SEVERITY.get(volatility_class, 1)
        if suitable and actual_severity > limit_severity:
            suitable = False
            volatility_blocked = True
            reason = (f"Volatility {volatility_class} exceeds the {vol_limit} "
                      f"limit for {strategy}; {reason.lower()}")

        return StrategyCompatibility(
            strategy=strategy, suitable=suitable,
            reason=reason,
            market_condition=condition,
            volatility_class=volatility_class,
            volatility_blocked=volatility_blocked,
            missing_evidence=missing,
        )

    # --------------------------------------------------------------- reporting
    @staticmethod
    def _compat_to_dict(c: StrategyCompatibility) -> dict:
        return {
            "strategy": c.strategy,
            "suitable": c.suitable,
            "reason": c.reason,
            "market_condition": c.market_condition,
            "volatility_class": c.volatility_class,
            "volatility_blocked": c.volatility_blocked,
            "missing_evidence": list(c.missing_evidence),
        }

    def _disclosures(self) -> list[str]:
        return [
            "Strategy compatibility is PAPER research only. No orders are placed and no broker is contacted.",
            "All rules are research hypotheses, not validated entry/exit criteria or investment advice.",
            "Suitability is based on market direction and volatility classifications only.",
            "NO SUITABLE STRATEGY is a valid outcome when no strategy passes the compatibility rules.",
            "Suitability never places an order and never overrides risk controls.",
        ]
