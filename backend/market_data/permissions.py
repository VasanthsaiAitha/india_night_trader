"""Provider permission matrix for automated market data collection.

The matrix is deliberately conservative. A data source is eligible for
automated historical or live collection only when an explicit, documented
permission review marks it as permitted. Manual operator refreshes remain
explicit actions outside this automated gate.

No network request is made by this module. It is a deterministic code-owned
review record that can be mirrored into SQLite for audit and dashboard
display.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Optional

PERMISSION_CHECK_DATE = "2026-12-30"
KOTAK_TRADE_API_TERMS = "https://www.kotakneo.com/disclaimer/"
NSE_WDM_TERMS = "https://ndm.nseindia.com/wdm/html/disclaimer.html"

# Internal scheduling decisions, not assertions about provider contracts.
_PERMISSION_RECORDS: tuple[dict[str, Any], ...] = (
    {
        "provider_id": "tejhq",
        "name": "TejHQ NSE end-of-day data",
        "status": "pending_exchange_rights_review",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "https://tejhq.dev/data-terms",
        "evidence_url": "https://api.tejhq.dev/openapi.yaml",
        "checked_at": "2027-01-02",
        "notes": "TejHQ permits private personal research and storage under its own terms. NSE rights apply separately.",
        "next_action": "Record the applicable NSE access and retention authorization before collecting or importing real data.",
    },
    {
        "provider_id": "kotak_historical",
        "name": "Kotak Neo Historical Data API",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": KOTAK_TRADE_API_TERMS,
        "evidence_url": KOTAK_TRADE_API_TERMS,
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": "Endpoint availability does not establish recurring collection or retention rights.",
        "next_action": (
            "Obtain written confirmation from Kotak Neo for scheduled historical "
            "collection, local storage and PAPER research retention before "
            "enabling automated imports."
        ),
    },
    {
        "provider_id": "kotak_read_only_quotes",
        "name": "Kotak Neo Read-Only Quotes (consumer key)",
        "status": "unverified_for_automation",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": KOTAK_TRADE_API_TERMS,
        "evidence_url": KOTAK_TRADE_API_TERMS,
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "Consumer-key-only read-only quote endpoint. No sign-in or order "
            "endpoints are used. Automated recurring collection terms are not "
            "confirmed in writing."
        ),
        "next_action": (
            "Confirm written authorization for scheduled read-only quote "
            "collection and storage before enabling."
        ),
    },
    {
        "provider_id": "nse_historical",
        "name": "NSE historical data (website)",
        "status": "permission_required",
        "automated_collection": "not_permitted_without_permission",
        "scheduled_archival": "not_permitted_without_permission",
        "live_collection_allowed": False,
        "terms_url": "",
        "evidence_url": NSE_WDM_TERMS,
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "The NSE WDM disclaimer restricts automated collection on its own site. "
            "It is not a terms citation for the equity history endpoint. "
            "The project keeps automated equity website collection off pending a source-specific review. "
            "An ``authorize_nse`` flag records an operator assertion "
            "but does not grant or verify data-source permission under NSE's "
            "terms. The NseHistoricalSource is disabled by default."
        ),
        "next_action": (
            "Do not automate NSE collection. Obtain historical data from a "
            "source whose written terms permit the intended research and "
            "PAPER use."
        ),
    },
    {
        "provider_id": "operator_csv",
        "name": "Operator-supplied CSV",
        "status": "per_file_authorization",
        "automated_collection": "not_applicable",
        "scheduled_archival": "not_applicable",
        "live_collection_allowed": False,
        "terms_url": "",
        "evidence_url": "",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": (
            "Operator-supplied CSV files are supported as a historical source. "
            "Each file requires explicit operator authorization and an "
            "authorization note before import. No automated collection is "
            "performed for this source."
        ),
        "next_action": (
            "Record an authorization note and content SHA-256 for each imported "
            "CSV before using it for research."
        ),
    },
)

BUILTIN_PERMISSION_IDS: tuple[str, ...] = tuple(
    record["provider_id"] for record in _PERMISSION_RECORDS
)


def provider_permission_records() -> list[dict[str, Any]]:
    """Return a copy of the code-owned market data provider permission matrix."""
    return [permission_for(record["provider_id"]) for record in _PERMISSION_RECORDS]


def _default_unverified(provider_id: str) -> dict[str, Any]:
    return {
        "provider_id": str(provider_id),
        "name": str(provider_id),
        "status": "unverified",
        "automated_collection": "unverified",
        "scheduled_archival": "unverified",
        "live_collection_allowed": False,
        "terms_url": "",
        "evidence_url": "",
        "checked_at": PERMISSION_CHECK_DATE,
        "notes": "No completed provider permission review is recorded.",
        "next_action": "Complete a documented permission review before automated collection.",
    }


def permission_for(provider_id: str) -> dict[str, Any]:
    """Return the permission record for a provider, or a default unverified record."""
    wanted = str(provider_id or "").strip()
    for record in _PERMISSION_RECORDS:
        if record["provider_id"] == wanted:
            return dict(
                record,
                internal_policy=("operator_import_only" if wanted == "operator_csv"
                                 else "automated_collection_disabled"),
                provider_requirements="Verify applicable access and retention terms for the source.",
            )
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
    lookup: Optional[Callable[[str], Mapping[str, Any]]] = None,
) -> dict[str, Any]:
    """Return whether every requested provider is permitted for automated collection."""
    resolver = lookup or permission_for
    requested = [str(item) for item in provider_ids if str(item)]
    blocked: list[dict[str, Any]] = []
    allowed: list[str] = []
    for provider_id in requested:
        record = resolver(provider_id)
        if bool(record.get("live_collection_allowed")):
            allowed.append(provider_id)
            continue
        blocked.append(
            {
                "provider_id": provider_id,
                "name": str(record.get("name") or provider_id),
                "status": str(record.get("status") or "unverified"),
                "reason": str(record.get("next_action") or "Provider permission is unverified."),
                "terms_url": str(record.get("terms_url") or ""),
            }
        )
    if not requested:
        return {
            "eligible": False,
            "requested_provider_ids": [],
            "allowed_provider_ids": [],
            "blocked_providers": [],
            "reason": "No public providers are enabled; automated collection has nothing to fetch.",
            "next_action": "Configure an explicitly permitted provider before enabling automated collection.",
        }
    if blocked:
        names = ", ".join(item["provider_id"] for item in blocked)
        return {
            "eligible": False,
            "requested_provider_ids": requested,
            "allowed_provider_ids": allowed,
            "blocked_providers": blocked,
            "reason": (
                "Automated market data collection is blocked because provider permission "
                f"is unverified or not permitted for: {names}."
            ),
            "next_action": (
                "Keep automated collection disabled and obtain written permission, "
                "and verify requirements for the intended access and retention separately."
            ),
        }
    return {
        "eligible": True,
        "requested_provider_ids": requested,
        "allowed_provider_ids": allowed,
        "blocked_providers": [],
        "reason": "All enabled providers have a verified automated-collection permission.",
        "next_action": "Monitor scheduler runs and provider health.",
    }


def import_authorization_record(
    *,
    import_id: str,
    imported_at: str,
    source_label: str,
    authorization_note: str,
    format: str,
    content_sha256: str,
    submitted_count: int = 0,
    accepted_count: int = 0,
    duplicate_count: int = 0,
    rejected_count: int = 0,
    summary: Optional[Mapping] = None,
) -> dict[str, Any]:
    """Build an import authorization record for operator-supplied data."""
    return {
        "import_id": str(import_id),
        "imported_at": str(imported_at),
        "source_label": str(source_label),
        "authorization_note": str(authorization_note),
        "format": str(format),
        "content_sha256": str(content_sha256),
        "submitted_count": int(submitted_count),
        "accepted_count": int(accepted_count),
        "duplicate_count": int(duplicate_count),
        "rejected_count": int(rejected_count),
        "summary": dict(summary or {}),
    }
