"""Built-in strategy registration and lookup."""

from backend.strategies.base import Signal, Strategy
from backend.strategies.momentum import MomentumStrategy
from backend.strategies.opening_range import OpeningRangeStrategy
from backend.strategies.vwap import VWAPStrategy


# Registry: name -> strategy class. Future strategies register here.
STRATEGY_REGISTRY: dict[str, type[Strategy]] = {
    "opening_range": OpeningRangeStrategy,
    "momentum": MomentumStrategy,
    "vwap": VWAPStrategy,
}


def load_strategy(name: str, **kwargs) -> Strategy:
    """Instantiate a registered strategy by name."""
    if name not in STRATEGY_REGISTRY:
        raise ValueError(
            f"Unknown strategy '{name}'. Registered: {sorted(STRATEGY_REGISTRY)}"
        )
    return STRATEGY_REGISTRY[name](**kwargs)


def list_strategies() -> list[dict]:
    """List registered strategies with metadata."""
    return [
        {"name": cls.name, "description": cls.description, "min_candles": cls.min_candles}
        for cls in STRATEGY_REGISTRY.values()
    ]
