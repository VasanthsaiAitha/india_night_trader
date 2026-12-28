"""Free public news feed providers and defensive RSS/Atom parsing.

Only public feeds that were verified live with respectful conditional GETs are
registered as built-in providers. Responses are capped by size, redirects are
not followed, XML entity declarations are rejected, HTML is stripped and every
stored field is length-bounded. No paid subscription, paywall bypass or
authenticated scraping is implemented.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

import httpx

from backend.core.market_time import IST, UTC
from backend.news.text import (
    MAX_LABEL_LENGTH,
    clean_label,
    clean_summary,
    clean_title,
    content_sha256,
    normalize_url,
    parse_published_at,
)

USER_AGENT = "IndiaNightTraderNews/1.0 (local personal research reader; attributed headline excerpts only)"
ACCEPT_HEADER = "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1"
MAX_FEED_BYTES = 2_500_000
MAX_RETRY_AFTER_SECONDS = 86_400
_DOCTYPE_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class FeedParseError(ValueError):
    """Raised when an untrusted feed payload cannot be safely parsed."""


class ProviderFetchError(Exception):
    """Sanitized provider fetch failure safe to show on the dashboard."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class FeedProvider:
    provider_id: str
    name: str
    source_name: str
    url: str
    attribution: str
    terms_url: str
    default_enabled: bool = True
    min_interval_seconds: int = 300
    max_items: int = 100
    default_tz: Any = IST
    verified_at: str = "2026-12-28"
    verification_note: str = ""


@dataclass(frozen=True)
class NewsItem:
    provider_id: str
    source_name: str
    source_url: str
    external_id: str
    url: str
    title: str
    summary: str
    published_at: datetime | None
    published_at_raw: str = ""
    source_meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class ParsedFeed:
    items: list[NewsItem]
    rejected_count: int = 0
    truncated_count: int = 0
    channel_title: str = ""


@dataclass
class FetchResult:
    items: list[NewsItem]
    rejected_count: int = 0
    truncated_count: int = 0
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None
    status_code: int = 200
    content_bytes: int = 0
    channel_title: str = ""
    received_at: datetime | None = None


VERIFIED_NOTE = (
    "Public RSS feed returned HTTP 200 XML on 2026-12-28; headlines/excerpts only with "
    "attribution and link-out. Personal research use; no redistribution or commercial use."
)

BUILTIN_PROVIDERS: tuple[FeedProvider, ...] = (
    FeedProvider(
        provider_id="et_markets",
        name="Economic Times Markets",
        source_name="Economic Times",
        url="https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
        attribution="Economic Times / Times Internet",
        terms_url="https://economictimes.indiatimes.com/rss.cms",
        min_interval_seconds=300,
        max_items=100,
        verification_note=VERIFIED_NOTE + " RSS page permits personal use of feeds.",
    ),
    FeedProvider(
        provider_id="mint_markets",
        name="Mint Markets",
        source_name="Mint",
        url="https://www.livemint.com/rss/markets",
        attribution="Mint (LiveMint)",
        terms_url="https://www.livemint.com/rss",
        min_interval_seconds=180,
        max_items=80,
        verification_note=VERIFIED_NOTE + " robots.txt permits feed paths; localized pubDate parsed.",
    ),
    FeedProvider(
        provider_id="cnbc_markets",
        name="CNBC-TV18 Markets",
        source_name="CNBC-TV18",
        url="https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml",
        attribution="CNBC-TV18",
        terms_url="https://www.cnbctv18.com/",
        min_interval_seconds=180,
        max_items=150,
        verification_note=VERIFIED_NOTE + " robots.txt permits feed path.",
    ),
    FeedProvider(
        provider_id="rbi_press",
        name="RBI Press Releases",
        source_name="Reserve Bank of India",
        url="https://www.rbi.org.in/pressreleases_rss.xml",
        attribution="Reserve Bank of India",
        terms_url="https://www.rbi.org.in/Scripts/RSS.aspx",
        min_interval_seconds=180,
        max_items=50,
        verification_note=(
            "Official RBI public RSS feed returned HTTP 200 XML on 2026-12-28; naive "
            "timestamps interpreted as IST. Attribution and link-out required."
        ),
    ),
)

BUILTIN_BY_ID: Mapping[str, FeedProvider] = {provider.provider_id: provider for provider in BUILTIN_PROVIDERS}
DEFAULT_PROVIDER_IDS: tuple[str, ...] = tuple(
    provider.provider_id for provider in BUILTIN_PROVIDERS if provider.default_enabled
)


def resolve_provider_ids(raw: str | None) -> tuple[str, ...]:
    """Resolve an operator provider override; empty means all verified defaults."""
    if raw is None or not str(raw).strip():
        return DEFAULT_PROVIDER_IDS
    tokens = [token.strip().lower() for token in str(raw).split(",") if token.strip()]
    if not tokens or tokens == ["none"]:
        return ()
    selected: list[str] = []
    for token in tokens:
        if token in BUILTIN_BY_ID and token not in selected:
            selected.append(token)
    return tuple(selected)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _first_child_text(element, names: Iterable[str]) -> str:
    wanted = {name.lower() for name in names}
    for child in list(element):
        if _local_name(child.tag) in wanted:
            text = "".join(child.itertext()) if len(child) else (child.text or "")
            if text and text.strip():
                return text.strip()
    return ""


def _first_child(element, names: Iterable[str]):
    wanted = {name.lower() for name in names}
    for child in list(element):
        if _local_name(child.tag) in wanted:
            return child
    return None


def _link_from_entry(entry) -> str:
    fallback = ""
    for child in list(entry):
        if _local_name(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        rel = (child.attrib.get("rel") or "alternate").strip().lower()
        if href:
            if rel == "alternate":
                return href
            fallback = fallback or href
        elif (child.text or "").strip():
            return (child.text or "").strip()
    return fallback


def parse_feed(payload: bytes | str, provider: FeedProvider) -> ParsedFeed:
    """Parse an RSS 2.0 or Atom feed into sanitized bounded items."""
    if isinstance(payload, str):
        raw_bytes = payload.encode("utf-8")
    else:
        raw_bytes = bytes(payload)
    if _DOCTYPE_RE.search(raw_bytes):
        raise FeedParseError("Feed XML declarations are not allowed.")
    try:
        root = ElementTree.fromstring(raw_bytes)
    except ElementTree.ParseError:
        raise FeedParseError("Feed is not well-formed XML.") from None
    except Exception:
        raise FeedParseError("Feed could not be parsed.") from None

    root_name = _local_name(root.tag)
    channel = None
    if root_name == "rss":
        channel = _first_child(root, ("channel",))
    elif root_name == "feed":
        channel = root
    elif root_name in ("rdf", "rdf:rdf"):
        channel = root
    else:
        # Some feeds wrap channel under an unexpected root; still require items.
        channel = root
    channel_title = clean_label(
        _first_child_text(channel, ("title",)) if channel is not None else "",
        max_length=120,
        fallback=provider.name,
    )

    entries = [node for node in root.iter() if _local_name(node.tag) in ("item", "entry")]
    parsed_items: list[NewsItem] = []
    rejected = 0
    for entry in entries:
        raw_title = _first_child_text(entry, ("title",))
        title = clean_title(raw_title)
        if not title:
            rejected += 1
            continue
        is_atom_entry = _local_name(entry.tag) == "entry"
        raw_link = _link_from_entry(entry) if is_atom_entry else _first_child_text(entry, ("link",))
        link = normalize_url(raw_link)
        raw_guid = _first_child_text(entry, ("guid", "id"))
        if raw_guid and normalize_url(raw_guid):
            external_source = normalize_url(raw_guid)
        elif raw_guid:
            external_source = clean_label(raw_guid, max_length=512)
        elif link:
            external_source = link
        else:
            external_source = ""
        raw_date = _first_child_text(entry, ("pubdate", "published", "updated", "date"))
        published_at = parse_published_at(raw_date, default_tz=provider.default_tz) if raw_date else None
        if not external_source:
            external_source = content_sha256(f"{title}|{raw_date}")[:40]
        summary = clean_summary(_first_child_text(
            entry,
            ("description", "encoded", "summary", "content"),
        ))
        if summary == title:
            summary = ""
        parsed_items.append(NewsItem(
            provider_id=provider.provider_id,
            source_name=provider.source_name,
            source_url=provider.url,
            external_id=external_source[:512],
            url=link,
            title=title,
            summary=summary,
            published_at=published_at,
            published_at_raw=clean_label(raw_date, max_length=120),
            source_meta={"feed_title": channel_title},
        ))
    truncated = 0
    if len(parsed_items) > provider.max_items:
        truncated = len(parsed_items) - provider.max_items
        parsed_items = parsed_items[: provider.max_items]
    return ParsedFeed(
        items=parsed_items,
        rejected_count=rejected,
        truncated_count=truncated,
        channel_title=channel_title,
    )


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> int | None:
    """Parse Retry-After seconds or HTTP-date, bounded to one day."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return max(0, min(int(text), MAX_RETRY_AFTER_SECONDS))
    try:
        parsed = parse_published_at(text, default_tz=UTC)
    except Exception:
        parsed = None
    if parsed is None:
        return None
    reference = (now or datetime.now(UTC)).astimezone(UTC)
    seconds = int((parsed - reference).total_seconds())
    return max(0, min(seconds, MAX_RETRY_AFTER_SECONDS))


def _safe_header(value: str | None, *, limit: int = 256) -> str | None:
    if not value:
        return None
    cleaned = clean_label(value, max_length=limit)
    return cleaned or None


class NewsHTTPFetcher:
    """Conditional, size-capped, non-redirecting HTTP fetcher for public feeds."""

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        max_bytes: int = MAX_FEED_BYTES,
        transport: httpx.BaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.timeout = max(1.0, float(timeout))
        self.max_bytes = max(1024, int(max_bytes))
        self._transport = transport
        self._now = now_fn or (lambda: datetime.now(UTC))

    def fetch(
        self,
        provider: FeedProvider,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        headers = {"User-Agent": USER_AGENT, "Accept": ACCEPT_HEADER}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                with client.stream("GET", provider.url, headers=headers) as response:
                    status = response.status_code
                    if status == 304:
                        return FetchResult(
                            items=[],
                            not_modified=True,
                            etag=_safe_header(response.headers.get("etag")) or etag,
                            last_modified=_safe_header(response.headers.get("last-modified")) or last_modified,
                            status_code=304,
                            received_at=self._now(),
                        )
                    if 300 <= status < 400:
                        raise ProviderFetchError(
                            "redirect_blocked",
                            f"Provider returned HTTP {status}; redirects are not followed.",
                            status_code=status,
                        )
                    if status != 200:
                        retry_after = parse_retry_after(response.headers.get("retry-after"), now=self._now())
                        code = "rate_limited" if status in (429, 503) else "http_error"
                        message = f"Provider returned HTTP {status}."
                        if retry_after is not None:
                            message += f" Retry after {retry_after} seconds."
                        raise ProviderFetchError(
                            code,
                            message,
                            status_code=status,
                            retry_after_seconds=retry_after,
                        )
                    content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                    if content_type == "text/html":
                        raise ProviderFetchError(
                            "unexpected_content_type",
                            "Provider returned HTML instead of XML.",
                            status_code=status,
                        )
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > self.max_bytes:
                            raise ProviderFetchError(
                                "payload_too_large",
                                "Provider response exceeded the size limit.",
                                status_code=status,
                            )
                    received_at = self._now()
                    try:
                        parsed = parse_feed(bytes(body), provider)
                    except FeedParseError as exc:
                        raise ProviderFetchError(
                            "parse_error", str(exc), status_code=status
                        ) from None
                    return FetchResult(
                        items=parsed.items,
                        rejected_count=parsed.rejected_count,
                        truncated_count=parsed.truncated_count,
                        etag=_safe_header(response.headers.get("etag")) or etag,
                        last_modified=_safe_header(response.headers.get("last-modified")) or last_modified,
                        status_code=status,
                        content_bytes=len(body),
                        channel_title=parsed.channel_title,
                        received_at=received_at,
                    )
        except ProviderFetchError:
            raise
        except httpx.TimeoutException:
            raise ProviderFetchError("timeout", "Provider request timed out.") from None
        except httpx.RequestError:
            raise ProviderFetchError("network_error", "Provider could not be reached.") from None
        except Exception:
            raise ProviderFetchError("fetch_error", "Provider request failed.") from None
