"""PAPER configuration validation."""

from datetime import datetime

from backend.core.money import paise


def positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def clock(value):
    if not isinstance(value, str) or len(value) != 5:
        raise ValueError("Session times must be HH:MM")
    parsed = datetime.strptime(value, "%H:%M").time()
    return parsed


def validate_config(config):
    if config.get("mode") != "paper":
        raise ValueError("Only paper mode is implemented. No live-order mode exists.")
    if config.get("currency") != "INR":
        raise ValueError("This simulator uses INR")
    if config.get("data_label") not in ("synthetic", "external"):
        raise ValueError("data_label must explicitly be synthetic or external")
    for key in ("starting_cash_inr", "max_position_inr", "risk_per_entry_inr", "daily_loss_inr"):
        if paise(config[key]) <= 0:
            raise ValueError(f"{key} must be positive")
    for key in ("max_entries_per_day", "max_quote_age_seconds", "max_spread_bps"):
        positive_int(config[key], key)
    for key in ("fee_bps", "slippage_bps"):
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
            raise ValueError(f"{key} must be an integer between 0 and 1000")
    paise(config["fixed_fee_inr"])
    strategy_only = isinstance(config.get("strategy"), dict) and config["strategy"].get("enabled") is True
    rules = config.get("rules")
    if not isinstance(rules, dict) or len(rules) > 100 or (not rules and not strategy_only):
        raise ValueError("Define between 1 and 100 watchlist rules")
    for symbol, rule in rules.items():
        if not isinstance(symbol, str) or not symbol or len(symbol) > 40:
            raise ValueError("Invalid symbol")
        stop, entry, target = (paise(rule[k]) for k in ("stop", "buy_limit", "target"))
        if not 0 < stop < entry < target:
            raise ValueError(f"{symbol}: require 0 < stop < buy_limit < target")
    if not config.get("sessions"):
        raise ValueError("An explicit session-date allowlist is required")
    for day, session in config["sessions"].items():
        datetime.strptime(day, "%Y-%m-%d")
        times = [clock(session[k]) for k in ("open", "entries_until", "exit_after", "close")]
        if not times[0] < times[1] < times[2] < times[3]:
            raise ValueError(f"{day}: session times must be strictly increasing")
    if "recording" in config:
        from backend.market_data.recorder import RecordingConfig

        recording = config["recording"]
        allowed = {"enabled", "storage_permission_confirmed", "retention_permission_confirmed",
                   "max_queue_records", "max_stored_records", "retention_days"}
        if not isinstance(recording, dict) or recording.keys() - allowed:
            raise ValueError("Invalid PAPER recording settings.")
        options = RecordingConfig(**recording)
        if options.enabled and (not strategy_only or not options.is_authorized()):
            raise ValueError("Recording requires automated PAPER and explicit storage and retention permission.")
    return config
