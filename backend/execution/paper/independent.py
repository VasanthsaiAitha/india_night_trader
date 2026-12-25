"""Configuration and defaults for independent PAPER strategy portfolios.

Each strategy (opening_range / momentum / vwap) can run in its own virtual
PAPER sleeve with isolated cash, limits and counters. This module is pure
configuration logic: it never places orders and never imports broker code.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping, Optional, Sequence

from backend.execution.paper.configuration import positive_int

DEFAULT_EVALUATION_MODE = "shared"
EVALUATION_MODES = ("shared", "independent")

# Experimental default configuration for each independent virtual portfolio.
INDEPENDENT_PORTFOLIO_DEFAULTS = {
    "starting_capital_inr": Decimal("100000.00"),
    "max_position_inr": Decimal("25000.00"),
    "risk_per_entry_inr": Decimal("1000.00"),
    "daily_loss_inr": Decimal("2000.00"),
    "max_entries_per_day": 5,
    "max_concurrent_positions": 2,
}
PORTFOLIO_FIELDS = tuple(INDEPENDENT_PORTFOLIO_DEFAULTS)


@dataclass(frozen=True)
class PortfolioSettings:
    """Immutable virtual portfolio settings for one strategy."""

    strategy: str
    starting_capital_inr: Decimal
    max_position_inr: Decimal
    risk_per_entry_inr: Decimal
    daily_loss_inr: Decimal
    max_entries_per_day: int
    max_concurrent_positions: int
    source: str = "independent_default"

    def to_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "starting_capital_inr": float(self.starting_capital_inr),
            "max_position_inr": float(self.max_position_inr),
            "risk_per_entry_inr": float(self.risk_per_entry_inr),
            "daily_loss_inr": float(self.daily_loss_inr),
            "max_entries_per_day": self.max_entries_per_day,
            "max_concurrent_positions": self.max_concurrent_positions,
            "source": self.source,
        }

    def starting_capital_paise(self) -> int:
        return int((self.starting_capital_inr * 100).to_integral_value())


def _positive_money(value, label: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a positive INR amount")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be a positive INR amount") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{label} must be a positive INR amount")
    return amount


def validate_portfolio_overrides(
    value, strategies: Sequence[str], evaluation_mode: str
) -> dict[str, dict]:
    """Validate optional ``strategy.portfolios`` overrides for independent mode."""
    if value is None:
        return {}
    if evaluation_mode != "independent":
        raise ValueError("strategy.portfolios is only valid when evaluation_mode is independent")
    if not isinstance(value, Mapping):
        raise ValueError("strategy.portfolios must be an object keyed by strategy name")
    allowed = set(strategies)
    cleaned: dict[str, dict] = {}
    for strategy, overrides in value.items():
        if strategy not in allowed:
            raise ValueError(
                f"strategy.portfolios contains a strategy that is not enabled: {strategy!r}"
            )
        if not isinstance(overrides, Mapping):
            raise ValueError(f"strategy.portfolios.{strategy} must be an object")
        unknown = set(overrides) - set(PORTFOLIO_FIELDS)
        if unknown:
            raise ValueError(
                f"strategy.portfolios.{strategy} contains unsupported fields: "
                + ", ".join(sorted(unknown))
            )
        row: dict = {}
        for key, item in overrides.items():
            if key in ("max_entries_per_day", "max_concurrent_positions"):
                if isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= 100:
                    raise ValueError(
                        f"strategy.portfolios.{strategy}.{key} must be an integer between 1 and 100"
                    )
                row[key] = item
            else:
                row[key] = float(_positive_money(
                    item, f"strategy.portfolios.{strategy}.{key}"
                ))
        cleaned[strategy] = row
    return cleaned


def resolve_portfolio_settings(
    strategy: str,
    overrides: Optional[Mapping[str, object]] = None,
    *,
    defaults: Optional[Mapping[str, object]] = None,
) -> PortfolioSettings:
    """Resolve one strategy's virtual portfolio settings from defaults + overrides."""
    base = dict(INDEPENDENT_PORTFOLIO_DEFAULTS)
    if defaults:
        base.update(defaults)
    source = "independent_default"
    if overrides:
        base.update(overrides)
        source = "configured"
    return PortfolioSettings(
        strategy=strategy,
        starting_capital_inr=_positive_money(base["starting_capital_inr"], "starting_capital_inr"),
        max_position_inr=_positive_money(base["max_position_inr"], "max_position_inr"),
        risk_per_entry_inr=_positive_money(base["risk_per_entry_inr"], "risk_per_entry_inr"),
        daily_loss_inr=_positive_money(base["daily_loss_inr"], "daily_loss_inr"),
        max_entries_per_day=positive_int(base["max_entries_per_day"], "max_entries_per_day"),
        max_concurrent_positions=positive_int(
            base["max_concurrent_positions"], "max_concurrent_positions"
        ),
        source=source,
    )


def resolve_portfolios(
    strategies: Sequence[str], portfolios: Optional[Mapping[str, Mapping[str, object]]] = None
) -> dict[str, PortfolioSettings]:
    """Return one isolated settings object per enabled strategy."""
    overrides = dict(portfolios or {})
    return {
        name: resolve_portfolio_settings(name, overrides.get(name))
        for name in strategies
    }
