"""Environment-driven configuration for Breaking News Intelligence."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from backend.core.paths import ROOT
from backend.news.providers import resolve_provider_ids

DEFAULT_NEWS_DB = ROOT / "output" / "news" / "news.sqlite3"
DEFAULT_REFRESH_COOLDOWN_SECONDS = 60
DEFAULT_RETENTION_DAYS = 120
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_FEED_BYTES = 2_500_000
DEFAULT_AI_URL = "http://127.0.0.1:11434/api/generate"
DEFAULT_AI_TIMEOUT_SECONDS = 20.0
DEFAULT_AI_MAX_ITEMS = 8
DEFAULT_DEDUPE_NEAR_WINDOW_DAYS = 14
DEFAULT_SCHEDULER_POLL_SECONDS = 30
DEFAULT_SCHEDULER_LEASE_SECONDS = 120


def _int_env(env: Mapping[str, str], name: str, default: int, *, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _float_env(env: Mapping[str, str], name: str, default: float, *, low: float, high: float) -> float:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value != value or value in (float("inf"), float("-inf")):
        return default
    return max(low, min(high, value))


def _bool_env(env: Mapping[str, str], name: str) -> bool:
    raw = str(env.get(name) or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class NewsSettings:
    db_path: Path = DEFAULT_NEWS_DB
    enabled_provider_ids: tuple[str, ...] = ()
    refresh_cooldown_seconds: int = DEFAULT_REFRESH_COOLDOWN_SECONDS
    retention_days: int = DEFAULT_RETENTION_DAYS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_feed_bytes: int = DEFAULT_MAX_FEED_BYTES
    ai_enabled: bool = False
    ai_url: str = DEFAULT_AI_URL
    ai_model: str = ""
    ai_timeout_seconds: float = DEFAULT_AI_TIMEOUT_SECONDS
    ai_max_items_per_refresh: int = DEFAULT_AI_MAX_ITEMS
    dedupe_near_window_days: int = DEFAULT_DEDUPE_NEAR_WINDOW_DAYS
    scheduler_poll_seconds: int = DEFAULT_SCHEDULER_POLL_SECONDS
    scheduler_lease_seconds: int = DEFAULT_SCHEDULER_LEASE_SECONDS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "NewsSettings":
        source = dict(os.environ if env is None else env)
        root = source.get("NIGHT_TRADER_NEWS_ROOT")
        db_path = Path(root) / "news.sqlite3" if root else DEFAULT_NEWS_DB
        providers = resolve_provider_ids(source.get("NIGHT_TRADER_NEWS_PROVIDERS"))
        return cls(
            db_path=db_path,
            enabled_provider_ids=providers,
            refresh_cooldown_seconds=_int_env(
                source, "NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS",
                DEFAULT_REFRESH_COOLDOWN_SECONDS, low=0, high=86_400,
            ),
            retention_days=_int_env(
                source, "NIGHT_TRADER_NEWS_RETENTION_DAYS",
                DEFAULT_RETENTION_DAYS, low=1, high=3_650,
            ),
            timeout_seconds=_float_env(
                source, "NIGHT_TRADER_NEWS_TIMEOUT_SECONDS",
                DEFAULT_TIMEOUT_SECONDS, low=2.0, high=60.0,
            ),
            max_feed_bytes=_int_env(
                source, "NIGHT_TRADER_NEWS_MAX_FEED_BYTES",
                DEFAULT_MAX_FEED_BYTES, low=10_000, high=20_000_000,
            ),
            ai_enabled=_bool_env(source, "NIGHT_TRADER_NEWS_AI_ENABLED"),
            ai_url=str(source.get("NIGHT_TRADER_NEWS_AI_URL") or DEFAULT_AI_URL).strip(),
            ai_model=str(source.get("NIGHT_TRADER_NEWS_AI_MODEL") or "").strip(),
            ai_timeout_seconds=_float_env(
                source, "NIGHT_TRADER_NEWS_AI_TIMEOUT_SECONDS",
                DEFAULT_AI_TIMEOUT_SECONDS, low=1.0, high=120.0,
            ),
            ai_max_items_per_refresh=_int_env(
                source, "NIGHT_TRADER_NEWS_AI_MAX_ITEMS_PER_REFRESH",
                DEFAULT_AI_MAX_ITEMS, low=0, high=50,
            ),
            dedupe_near_window_days=_int_env(
                source, "NIGHT_TRADER_NEWS_DEDUPE_NEAR_WINDOW_DAYS",
                DEFAULT_DEDUPE_NEAR_WINDOW_DAYS, low=1, high=90,
            ),
            scheduler_poll_seconds=_int_env(
                source, "NIGHT_TRADER_NEWS_SCHEDULER_POLL_SECONDS",
                DEFAULT_SCHEDULER_POLL_SECONDS, low=5, high=300,
            ),
            scheduler_lease_seconds=_int_env(
                source, "NIGHT_TRADER_NEWS_SCHEDULER_LEASE_SECONDS",
                DEFAULT_SCHEDULER_LEASE_SECONDS, low=30, high=900,
            ),
        )
