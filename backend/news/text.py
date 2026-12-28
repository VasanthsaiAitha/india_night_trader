"""Untrusted news text normalization and sanitization helpers.

All external headlines, summaries, source labels and URLs pass through these
helpers before persistence or display. HTML is reduced to plain text with
script/style/embed content discarded, control characters are removed, lengths
are bounded and only http(s) article URLs are retained.
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from backend.core.market_time import IST, UTC

MAX_TITLE_LENGTH = 512
MAX_SUMMARY_LENGTH = 1200
MAX_URL_LENGTH = 2048
MAX_LABEL_LENGTH = 160

_SKIP_TAGS = frozenset({"script", "style", "noscript", "iframe", "object", "embed", "svg", "math", "template"})
_BLOCK_TAGS = frozenset({
    "p", "div", "br", "li", "tr", "td", "th", "table", "section", "article",
    "h1", "h2", "h3", "h4", "h5", "h6", "title", "description", "summary",
})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "_ga", "ref_src")
_TRACKING_KEYS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "_ga", "ref_src"})
_SOURCE_SUFFIX_RE = re.compile(
    r"\s+(?:\||-|–|—)\s+(?:economic times|et markets|mint|livemint|cnbc-tv18|cnbc tv18|cnbctv18|rbi|reserve bank of india)\s*$",
    re.IGNORECASE,
)
_PUNCT_RE = re.compile(r"[^0-9a-z\u00c0-\u024f]+", re.IGNORECASE)
_STOPWORDS = frozenset({
    "the", "and", "of", "to", "in", "for", "on", "as", "at", "by", "from", "with",
    "a", "an", "is", "are", "was", "were", "be", "been", "after", "before", "amid",
    "over", "under", "its", "this", "that", "these", "those", "will", "has", "have",
    "had", "but", "or", "not", "no", "out", "up", "down", "into", "than", "then",
})


class _PlainTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        name = tag.lower()
        if name in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth == 0 and name in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_startendtag(self, tag, attrs):
        if self.skip_depth == 0 and tag.lower() in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        name = tag.lower()
        if name in _SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth == 0 and name in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        if self.skip_depth == 0:
            self.parts.append(data)


def _extract_plain_text(value) -> str:
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    parser = _PlainTextExtractor()
    try:
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    except Exception:
        # HTMLParser is tolerant, but never let malformed markup escape raw.
        text = html.unescape(re.sub(r"<[^>]*>", " ", text))
    text = _CONTROL_RE.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def sanitize_text(value, *, max_length: int = MAX_SUMMARY_LENGTH) -> str:
    """Reduce untrusted text (possibly HTML) to bounded plain text."""
    text = _extract_plain_text(value)
    if len(text) > max_length:
        text = text[:max_length].rstrip()
    return text


def clean_title(value) -> str:
    return sanitize_text(value, max_length=MAX_TITLE_LENGTH)


def clean_summary(value) -> str:
    return sanitize_text(value, max_length=MAX_SUMMARY_LENGTH)


def clean_label(value, *, max_length: int = MAX_LABEL_LENGTH, fallback: str = "") -> str:
    text = _WHITESPACE_RE.sub(" ", _CONTROL_RE.sub("", str(value or ""))).strip()
    if len(text) > max_length:
        text = text[:max_length].rstrip()
    return text or fallback


def content_sha256(value) -> str:
    if isinstance(value, bytes):
        payload = value
    else:
        payload = str(value).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def canonical_json_sha256(value) -> str:
    import json

    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return content_sha256(payload)


def normalize_url(value, *, max_length: int = MAX_URL_LENGTH) -> str:
    """Return a safe http(s) URL with tracking parameters removed, or ''."""
    if value is None:
        return ""
    text = _CONTROL_RE.sub("", str(value)).strip()
    if not text or len(text) > max_length or any(ch.isspace() for ch in text):
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    hostname = (parts.hostname or "").lower().strip(".")
    if not hostname or "." not in hostname and hostname != "localhost":
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    if parts.username or parts.password:
        return ""
    netloc = hostname
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"
    query_pairs = []
    for key, val in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in _TRACKING_KEYS or lowered.startswith("utm_"):
            continue
        query_pairs.append((key, val))
    query = urlencode(query_pairs, doseq=True)
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def url_dedupe_key(url: str) -> str:
    """Normalize a safe URL for duplicate detection across http/https and www."""
    safe = normalize_url(url)
    if not safe:
        return ""
    parts = urlsplit(safe)
    hostname = (parts.hostname or "").lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = "&".join(f"{key}={value}" for key, value in sorted(parse_qsl(parts.query, keep_blank_values=True)))
    port = parts.port
    if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        hostname = f"{hostname}:{port}"
    return f"{hostname}{path}" + (f"?{query}" if query else "")


def normalize_title_text(title: str) -> str:
    text = unicodedata.normalize("NFKC", str(title or "")).strip()
    text = _SOURCE_SUFFIX_RE.sub("", text)
    text = text.casefold()
    text = _PUNCT_RE.sub(" ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def title_dedupe_key(title: str) -> str:
    normalized = normalize_title_text(title)
    if not normalized:
        return ""
    return "title:" + content_sha256(normalized)[:32]


def title_tokens(title: str) -> frozenset[str]:
    tokens = {token for token in normalize_title_text(title).split() if len(token) > 1 and token not in _STOPWORDS}
    return frozenset(tokens)


def titles_near_duplicate(first_title: str, second_title: str, *, threshold: float = 0.9) -> bool:
    first = title_tokens(first_title)
    second = title_tokens(second_title)
    if len(first) < 4 or len(second) < 4:
        return False
    union = first | second
    if not union:
        return False
    return len(first & second) / len(union) >= threshold


# ------------------------------------------------------------------ dates
_MONTHS = {
    "jan": 1, "january": 1, "janv": 1, "janvier": 1,
    "feb": 2, "february": 2, "fev": 2, "fevr": 2, "fevrier": 2,
    "mar": 3, "march": 3, "mars": 3,
    "apr": 4, "april": 4, "avr": 4, "avril": 4,
    "may": 5, "mai": 5,
    "jun": 6, "june": 6, "juin": 6,
    "jul": 7, "july": 7, "juil": 7, "juillet": 7,
    "aug": 8, "august": 8, "aout": 8, "ao\u00fbt": 8,
    "sep": 9, "sept": 9, "september": 9, "septembre": 9,
    "oct": 10, "october": 10, "octobre": 10,
    "nov": 11, "november": 11, "novembre": 11,
    "dec": 12, "december": 12, "decembre": 12, "d\u00e9c": 12, "d\u00e9cembre": 12,
}
_DATE_RE = re.compile(
    r"(?P<day>\d{1,2})[\s\-/.]+(?P<month>[A-Za-z\u00c0-\u00ff]+\.?)[\s\-/.]+(?P<year>\d{2,4})"
    r"(?:[,\s]+(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?)?"
    r"(?:\s*(?P<tz>[+-]\d{2}:?\d{2}|[A-Za-z]{2,5}))?",
)
_TZ_OFFSET_RE = re.compile(r"^(?P<sign>[+-])(?P<hours>\d{2}):?(?P<minutes>\d{2})$")
_TZ_NAMES = {"IST": IST, "UTC": UTC, "GMT": UTC, "Z": UTC}


def _parse_tz(token: str | None, default_tz):
    if not token:
        return default_tz
    match = _TZ_OFFSET_RE.match(token.strip())
    if match:
        sign = 1 if match.group("sign") == "+" else -1
        hours = int(match.group("hours"))
        minutes = int(match.group("minutes"))
        if hours > 23 or minutes > 59:
            return default_tz
        return timezone(timedelta(seconds=sign * (hours * 3600 + minutes * 60)))
    return _TZ_NAMES.get(token.strip().upper(), default_tz)


def _to_utc(parsed: datetime, default_tz) -> datetime:
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(UTC)


def parse_published_at(raw, *, default_tz=IST) -> datetime | None:
    """Parse RSS/Atom/import publication timestamps to aware UTC.

    Supports ISO-8601, RFC 2822 and localized day/month abbreviations observed
    in public Indian feeds. Naive timestamps use ``default_tz`` (IST for Indian
    sources). Invalid values return None so the caller can infer the timestamp
    from first observation rather than silently inventing a date.
    """
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return _to_utc(raw, default_tz)
    text = _WHITESPACE_RE.sub(" ", str(raw)).strip()
    if not text:
        return None
    iso_candidate = text.replace("Z", "+00:00").replace("z", "+00:00") if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(iso_candidate)
        return _to_utc(parsed, default_tz)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is not None:
            return _to_utc(parsed, default_tz)
    except (TypeError, ValueError, IndexError):
        pass
    match = _DATE_RE.search(text)
    if not match:
        return None
    month_key = match.group("month").lower().rstrip(".")
    month = _MONTHS.get(month_key)
    if not month:
        return None
    year = int(match.group("year"))
    if year < 100:
        year += 2000
    try:
        hour = int(match.group("hour") or 0)
        minute = int(match.group("minute") or 0)
        second = int(match.group("second") or 0)
        parsed = datetime(
            year, month, int(match.group("day")), hour, minute, second,
            tzinfo=_parse_tz(match.group("tz"), default_tz),
        )
    except ValueError:
        return None
    return parsed.astimezone(UTC)


def parse_aware_timestamp(value, *, field_name: str = "timestamp") -> datetime:
    """Parse an API parameter that must include an explicit UTC offset."""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"{field_name} is required.")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{field_name} must be an ISO-8601 timestamp.") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{field_name} requires an explicit UTC offset, e.g. +05:30 or Z.")
    return parsed.astimezone(UTC)


def iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def parse_stored_utc(value) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
