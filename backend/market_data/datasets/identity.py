"""Source-to-canonical instrument identity mapping for offline datasets.

The default map covers the 14-symbol paper watchlist plus the NIFTY, BANK NIFTY
and INDIA VIX indices. Tokens in this map are research-local identifiers unless
an operator supplies the official broker tokens in a symbol-map JSON file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

from backend.market_data.datasets.catalog import WATCHLIST_SYMBOLS
from backend.market_data.datasets.models import DatasetError, InstrumentSpec
from backend.market_data.datasets.normalize import validate_identity, NormalizationError


def default_symbol_map() -> dict[str, InstrumentSpec]:
    """Return a fresh map keyed by source symbol for the watchlist/indices."""
    mapping: dict[str, InstrumentSpec] = {}

    def add(source_symbol: str, canonical: str, token: str, kind: str, name: str) -> None:
        mapping[source_symbol] = InstrumentSpec(
            source_symbol=source_symbol,
            symbol=canonical,
            token=token,
            instrument_type=kind,
            name=name,
        )

    for base in WATCHLIST_SYMBOLS:
        canonical = f"{base}-EQ"
        token = f"NSE-{base}"
        name = base
        add(base, canonical, token, "equity", name)
        add(canonical, canonical, token, "equity", name)
    # NIFTY / BANK NIFTY aliases used across the three external datasets.
    add("NIFTY", "NIFTY", "IDX-NIFTY", "index", "NIFTY")
    add("NIFTY 50", "NIFTY", "IDX-NIFTY", "index", "NIFTY 50")
    add("BANKNIFTY", "BANKNIFTY", "IDX-BANKNIFTY", "index", "NIFTY BANK")
    add("NIFTY BANK", "BANKNIFTY", "IDX-BANKNIFTY", "index", "NIFTY BANK")
    add("INDIA VIX", "INDIAVIX", "IDX-INDIAVIX", "index", "INDIA VIX")
    add("INDIAVIX", "INDIAVIX", "IDX-INDIAVIX", "index", "INDIA VIX")
    return mapping


def _coerce_spec(source_symbol: str, entry: Any) -> InstrumentSpec:
    if isinstance(entry, InstrumentSpec):
        return InstrumentSpec(
            source_symbol=source_symbol,
            symbol=entry.symbol,
            token=entry.token,
            instrument_type=entry.instrument_type,
            name=entry.name,
            isin=entry.isin,
        )
    if not isinstance(entry, Mapping):
        raise DatasetError(
            f"Symbol map entry for {source_symbol!r} must be an object with symbol/token"
        )
    symbol = str(entry.get("symbol") or source_symbol).strip()
    token = str(entry.get("token") or "").strip()
    if not token:
        raise DatasetError(f"Symbol map entry for {source_symbol!r} is missing a token")
    kind = str(entry.get("instrument_type") or "equity").strip().lower()
    if kind not in {"equity", "index"}:
        raise DatasetError(
            f"Symbol map entry for {source_symbol!r} has invalid instrument_type {kind!r}"
        )
    name = entry.get("name")
    isin = entry.get("isin")
    spec = InstrumentSpec(
        source_symbol=source_symbol,
        symbol=symbol,
        token=token,
        instrument_type=kind,
        name=str(name) if name is not None else None,
        isin=str(isin).strip() if isin not in (None, "") else None,
    )
    try:
        validate_identity(spec.symbol, spec.token)
    except NormalizationError as exc:
        raise DatasetError(f"Invalid symbol map entry for {source_symbol!r}: {exc}") from exc
    return spec


def normalize_symbol_map(mapping: Optional[Mapping[str, Any]]) -> dict[str, InstrumentSpec]:
    """Validate and normalize a source-symbol -> instrument mapping."""
    if mapping is None:
        return default_symbol_map()
    if isinstance(mapping, Mapping) and isinstance(mapping.get("symbols"), Mapping):
        mapping = mapping["symbols"]
    if not isinstance(mapping, Mapping):
        raise DatasetError("Symbol map must be a JSON object keyed by source symbol")
    result: dict[str, InstrumentSpec] = {}
    for raw_key, entry in mapping.items():
        source_symbol = str(raw_key).strip()
        if not source_symbol:
            raise DatasetError("Symbol map contains an empty source symbol key")
        result[source_symbol] = _coerce_spec(source_symbol, entry)
    if not result:
        raise DatasetError("Symbol map is empty")
    return result


def load_symbol_map(path: Path | str) -> dict[str, InstrumentSpec]:
    """Load a symbol map JSON file from disk (local file only)."""
    map_path = Path(path)
    try:
        payload = json.loads(map_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise DatasetError(f"Cannot read symbol map {map_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise DatasetError(f"Invalid symbol map JSON {map_path}: {exc}") from exc
    return normalize_symbol_map(payload)


def expand_symbol_filters(
    requested_symbols: Optional[tuple[str, ...]],
    symbol_map: Mapping[str, InstrumentSpec],
) -> Optional[tuple[str, ...]]:
    """Expand requested canonical or source symbols to source-symbol filters.

    A requested value may match a source symbol key directly or a canonical
    symbol (which expands to all of its aliases in the map).
    """
    if not requested_symbols:
        return None
    source_symbols: set[str] = set()
    for requested in requested_symbols:
        matches = [
            key for key, spec in symbol_map.items()
            if key == requested or spec.symbol == requested
        ]
        if not matches:
            raise DatasetError(
                f"Symbol {requested!r} is not present in the symbol map; "
                "supply an explicit mapping or source symbol."
            )
        source_symbols.update(matches)
    return tuple(sorted(source_symbols))
