"""Shared offline helpers for Breaking News Intelligence tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.news.providers import FetchResult, NewsItem

UTC = timezone.utc
BASE_NOW = datetime(2026, 12, 28, 16, 0, tzinfo=UTC)


class MutableClock:
    def __init__(self, now: datetime = BASE_NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


class FakeFetcher:
    """Deterministic provider fetcher used by service tests."""

    def __init__(self, payloads: dict[str, Any] | None = None) -> None:
        self.payloads: dict[str, Any] = dict(payloads or {})
        self.calls: list[dict[str, Any]] = []

    def fetch(self, provider, *, etag=None, last_modified=None) -> FetchResult:
        self.calls.append({
            "provider_id": provider.provider_id,
            "etag": etag,
            "last_modified": last_modified,
        })
        result = self.payloads[provider.provider_id]
        if callable(result):
            result = result(provider, etag, last_modified)
        if isinstance(result, Exception):
            raise result
        return result


def make_item(
    *,
    provider_id: str = "et_markets",
    source_name: str = "Economic Times",
    source_url: str = "https://example.com/rss",
    external_id: str = "item-1",
    url: str = "https://example.com/news/item-1",
    title: str = "Reliance Industries shares jump 5% after strong Q3 results",
    summary: str = "Net profit rises 12% to Rs 5,000 crore; company beats estimates.",
    published_at: datetime | None = None,
    published_at_raw: str = "",
    source_meta: dict[str, Any] | None = None,
) -> NewsItem:
    return NewsItem(
        provider_id=provider_id,
        source_name=source_name,
        source_url=source_url,
        external_id=external_id,
        url=url,
        title=title,
        summary=summary,
        published_at=published_at,
        published_at_raw=published_at_raw,
        source_meta=source_meta or {},
    )


def fetch_result(items: list[NewsItem] | None = None, **kwargs: Any) -> FetchResult:
    return FetchResult(items=list(items or []), **kwargs)
