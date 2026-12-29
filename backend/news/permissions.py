"""Provider permission matrix for automated news monitoring.

The matrix is deliberately conservative. A provider is eligible for scheduled
collection/archival only when an explicit, documented permission review marks
``live_collection_allowed`` true. Manual refreshes remain explicit operator
actions outside this automated gate.

No network request is made by this module. It is a deterministic code-owned
review record that is mirrored into SQLite for audit and dashboard display.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from backend.news.providers import BUILTIN_BY_ID, BUILTIN_PROVIDERS

PERMISSION_CHECK_DATE = "2026-12-29"

# Review records mirror the persisted ``news_provider_permissions`` table.
# All built-in feeds currently remain unverified for automated scheduled
# collection and archival; scheduled live collection is therefore blocked.
_PERMISSION_RECORDS: tuple[dict[str, Any], ...] = (
    {
        "provider_id": "et_markets",
        "name": "Economic Times Markets",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://economictimes.indiatimes.com/rss.cms",
        "evidence_url": "https://economictimes.indiatimes.com/rss.cms",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "RSS page permits personal non-commercial feed reading, but restricts downloading, "
            "modifying, publishing, distributing, reselling, aggregating or hosting feeds and "
            "retaining copies beyond individual use without express consent of Times Internet."
        ),
        "next_action": (
            "Obtain written confirmation from Times Internet for scheduled local collection, "
            "excerpt storage and archival retention before enabling."
        ),
    },
    {
        "provider_id": "mint_markets",
        "name": "Mint Markets",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://www.livemint.com/rss",
        "evidence_url": "https://www.livemint.com/terms-of-use",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "RSS page describes feeds for individual personal non-commercial newsreader use; "
            "robots.txt permits feed paths. Site terms restrict automated access, copying, "
            "storage and caching without permission."
        ),
        "next_action": (
            "Confirm in writing whether scheduled local retrieval and bounded excerpt archival "
            "are permitted; keep disabled until confirmed."
        ),
    },
    {
        "provider_id": "cnbc_markets",
        "name": "CNBC-TV18 Markets",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://www.cnbctv18.com/termsofuse",
        "evidence_url": "https://www.cnbctv18.com/termsofuse",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "robots.txt permits the RSS feed path and does not disallow it, but Terms of Use "
            "prohibit copying, storing, machine-readable use, scraping or crawling without "
            "express written permission from Network18."
        ),
        "next_action": (
            "Obtain written authorization from Network18 for scheduled collection and storage "
            "before enabling; manual operator refresh remains explicit."
        ),
    },
    {
        "provider_id": "rbi_press",
        "name": "RBI Press Releases",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://www.rbi.org.in/Scripts/RSS.aspx",
        "evidence_url": "https://www.rbi.org.in/Scripts/Disclaimer.aspx",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "RBI publishes RSS feeds for press releases, notifications, speeches and tenders "
            "for feed readers/aggregators. Copyright policy permits accurate attributed "
            "reproduction without modification but restricts unauthorized caching/framing; "
            "stored transformed excerpts under a scheduler remain unconfirmed."
        ),
        "next_action": (
            "Confirm that transformed, length-bounded headline/excerpt archival under a local "
            "scheduler is acceptable; keep disabled until confirmed."
        ),
    },
    {
        "provider_id": "sebi_press",
        "name": "SEBI Press Releases / Website",
        "status": "permission_required",
        "automated_collection": "not_permitted_without_permission",
        "scheduled_archival": "not_permitted_without_permission",
        "live_collection_allowed": False,
        "terms_url": "https://www.sebi.gov.in/website-policy.html",
        "evidence_url": "https://www.sebi.gov.in/website-policy.html",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "SEBI copyright policy permits reproduction free of charge only after taking proper "
            "permission by email; material must be accurate, attributed and not misleading. "
            "No SEBI provider is registered."
        ),
        "next_action": "Request written permission from SEBI before adding any feed or collector.",
    },
    {
        "provider_id": "pib_press",
        "name": "PIB Press Releases",
        "status": "feed_unverified",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://www.pib.gov.in/content/102_2_Copyright-Policy.aspx",
        "evidence_url": "https://www.pib.gov.in/ViewRss.aspx?reg=20&lang=1",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "PIB copyright policy allows accurate, attributed reproduction without prior "
            "approval (excluding third-party material), and PIB lists an English press-release "
            "RSS feed. Earlier live checks of the feed returned HTTP 403/redirected to a Hindi "
            "feed, and automated archival terms are not separately stated. No PIB provider is registered."
        ),
        "next_action": "Resolve a stable English feed URL and confirm automated reuse before adding a provider.",
    },
    {
        "provider_id": "company_ir",
        "name": "Company investor-relations pages / press releases",
        "status": "per_issuer_permission_required",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "",
        "evidence_url": "",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "Issuer websites, PDFs and IR pages have separate terms and copyright ownership. "
            "No company IR scraper is registered; only explicit operator-authorized imports "
            "with an authorization note are supported."
        ),
        "next_action": "Obtain per-issuer authorization before automated collection or archival.",
    },
    {
        "provider_id": "free_apis",
        "name": "Third-party free news APIs",
        "status": "not_registered",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "",
        "evidence_url": "",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "No third-party news API is registered. Any future API must document attribution, "
            "storage, retention, rate limits and redistribution terms and must not require "
            "paid credentials or paywall bypass."
        ),
        "next_action": "Evaluate a specific API's written terms before adding a provider.",
    },
)

# Only providers that actually exist as built-ins can ever be requested by the
# scheduler. Extra matrix rows document excluded/unregistered sources.
BUILTIN_PERMISSION_IDS: tuple[str, ...] = tuple(
    provider.provider_id for provider in BUILTIN_PROVIDERS if provider.provider_id in BUILTIN_BY_ID
)


def provider_permission_records() -> list[dict[str, Any]]:
    """Return a copy of the code-owned provider permission matrix."""
    return [dict(record) for record in _PERMISSION_RECORDS]


def _default_unverified(provider_id: str) -> dict[str, Any]:
    provider = BUILTIN_BY_ID.get(provider_id)
    return {
        "provider_id": str(provider_id),
        "name": provider.name if provider else str(provider_id),
        "status": "unverified",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": provider.terms_url if provider else "",
        "evidence_url": provider.url if provider else "",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": "No completed provider permission review is recorded.",
        "next_action": "Complete a documented permission review before scheduled collection.",
    }


def permission_for(provider_id: str) -> dict[str, Any]:
    wanted = str(provider_id or "").strip()
    for record in _PERMISSION_RECORDS:
        if record["provider_id"] == wanted:
            return dict(record)
    return _default_unverified(wanted)


def permission_lookup_from_records(
    records: Iterable[Mapping[str, Any]],
) -> Callable[[str], dict[str, Any]]:
    """Build a lookup callable from explicit records (used by tests)."""
    by_id = {str(record.get("provider_id")): dict(record) for record in records}
    return lambda provider_id: by_id.get(str(provider_id)) or _default_unverified(provider_id)


def collection_gate(
    provider_ids: Iterable[str],
    *,
    lookup: Callable[[str], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return whether every requested built-in provider is permitted for scheduled collection."""
    resolver = lookup or permission_for
    requested = [str(item) for item in provider_ids if str(item)]
    blocked: list[dict[str, Any]] = []
    allowed: list[str] = []
    for provider_id in requested:
        record = resolver(provider_id)
        if bool(record.get("live_collection_allowed")):
            allowed.append(provider_id)
            continue
        blocked.append({
            "provider_id": provider_id,
            "name": str(record.get("name") or provider_id),
            "status": str(record.get("status") or "unverified"),
            "reason": str(record.get("next_action") or "Provider permission is unverified."),
            "terms_url": str(record.get("terms_url") or ""),
        })
    if not requested:
        return {
            "eligible": False,
            "requested_provider_ids": [],
            "allowed_provider_ids": [],
            "blocked_providers": [],
            "reason": "No public providers are enabled; scheduled collection has nothing to fetch.",
            "next_action": "Configure an explicitly permitted provider before enabling live collection.",
        }
    if blocked:
        names = ", ".join(item["provider_id"] for item in blocked)
        return {
            "eligible": False,
            "requested_provider_ids": requested,
            "allowed_provider_ids": allowed,
            "blocked_providers": blocked,
            "reason": (
                "Scheduled live collection is blocked because provider permission is unverified "
                f"or not permitted for: {names}."
            ),
            "next_action": (
                "Keep scheduled collection disabled and obtain written permission, or run an "
                "explicit operator dashboard refresh instead."
            ),
        }
    return {
        "eligible": True,
        "requested_provider_ids": requested,
        "allowed_provider_ids": allowed,
        "blocked_providers": [],
        "reason": "All enabled providers have a verified scheduled-collection permission.",
        "next_action": "Monitor scheduler runs and provider health.",
    }
