"""Point-in-time execution diagnostics for simulated trades and observed quotes."""

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable


@dataclass(frozen=True)
class Observation:
    at: datetime
    bid_paise: int
    ask_paise: int


def diagnose_long_trade(
    *,
    quantity: int,
    entry_at: datetime,
    exit_at: datetime,
    entry_paise: int,
    exit_paise: int,
    fee_paise: int | None = None,
    stop_paise: int | None = None,
    target_paise: int | None = None,
    signal_at: datetime | None = None,
    signal_paise: int | None = None,
    entry_decision_at: datetime | None = None,
    entry_quote: Observation | None = None,
    exit_quote: Observation | None = None,
    observations: Iterable[Observation] = (),
) -> dict:
    """Measure extrema over sampled bids and leave missing evidence unset."""
    if entry_at.utcoffset() is None or exit_at.utcoffset() is None or exit_at < entry_at:
        raise ValueError("Supply ordered, timezone-aware simulated fill timestamps.")
    if min(quantity, entry_paise, exit_paise) <= 0 or (fee_paise is not None and fee_paise < 0):
        raise ValueError("Amounts and quantity must be positive and fees nonnegative.")

    def usable(item, deadline):
        return (item is not None and item.at.utcoffset() is not None
                and item.at <= deadline and 0 < item.bid_paise <= item.ask_paise)

    sample = sorted(
        (item for item in observations if usable(item, exit_at) and item.at >= entry_at),
        key=lambda item: item.at,
    )
    entry_quote = entry_quote if usable(entry_quote, entry_at) else None
    exit_quote = exit_quote if usable(exit_quote, exit_at) else None
    stop = next((item for item in sample if stop_paise is not None and item.bid_paise <= stop_paise), None)
    target = next((item for item in sample if target_paise is not None and item.bid_paise >= target_paise), None)
    gross = (exit_paise - entry_paise) * quantity
    mfe = max(0, max(item.bid_paise for item in sample) - entry_paise) if sample else None
    mae = max(0, entry_paise - min(item.bid_paise for item in sample)) if sample else None
    threshold = min((item for item in (stop, target) if item is not None),
                    key=lambda item: item.at, default=None)
    gaps = [entry_at, *(item.at for item in sample), exit_at]
    return {
        "signal_at": signal_at, "signal_paise": signal_paise,
        "entry_decision_at": entry_decision_at,
        "entry_at": entry_at, "exit_at": exit_at,
        "entry_quote_at": entry_quote.at if entry_quote else None,
        "exit_quote_at": exit_quote.at if exit_quote else None,
        "entry_delay_seconds": (entry_at - signal_at).total_seconds() if signal_at else None,
        "exit_delay_from_observed_threshold_seconds": (
            (exit_at - threshold.at).total_seconds() if threshold else None
        ),
        "entry_spread_paise": entry_quote.ask_paise - entry_quote.bid_paise if entry_quote else None,
        "exit_spread_paise": exit_quote.ask_paise - exit_quote.bid_paise if exit_quote else None,
        "entry_simulated_fill_paise": entry_paise,
        "exit_simulated_fill_paise": exit_paise,
        "entry_expected_paise": entry_quote.ask_paise if entry_quote else None,
        "exit_expected_paise": exit_quote.bid_paise if exit_quote else None,
        "entry_modeled_slippage_paise": entry_paise - entry_quote.ask_paise if entry_quote else None,
        "exit_modeled_slippage_paise": exit_quote.bid_paise - exit_paise if exit_quote else None,
        "observed_mfe_paise_per_share": mfe, "observed_mae_paise_per_share": mae,
        "observed_max_unrealized_profit_paise": mfe * quantity if mfe is not None else None,
        "observed_max_unrealized_loss_paise": mae * quantity if mae is not None else None,
        "first_observed_stop_at": stop.at if stop else None,
        "first_observed_target_at": target.at if target else None,
        "gross_pnl_paise": gross, "charges_paise": fee_paise,
        "net_pnl_paise": gross - fee_paise if fee_paise is not None else None,
        "observed_quote_count": len(sample),
        "max_unsampled_seconds": max((b - a).total_seconds() for a, b in zip(gaps, gaps[1:])),
    }
