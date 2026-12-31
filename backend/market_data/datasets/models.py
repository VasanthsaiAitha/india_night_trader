"""Shared contracts for offline historical dataset imports.

This package is research-only and local-file-only. Adapters never download data
and never contact a broker or exchange. All observations flow through the
existing cache normalization contract in ``backend.market_data.cache`` so prices
are converted to integer paise exactly once.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Optional

from backend.market_data.cache import Candle


class DatasetError(ValueError):
    """Base error for offline dataset operations."""


class DatasetFormatError(DatasetError):
    """The supplied local snapshot does not match the declared schema."""


class DependencyError(DatasetError):
    """An optional local processing dependency is unavailable."""


class UnsafeDatabaseError(DatasetError):
    """A destination database is not an owned isolated research database."""


class ProvenanceConflictError(DatasetError):
    """An import would silently mix incompatible price or provenance bases."""


class HoldoutBoundaryError(DatasetError):
    """A requested range or row crosses the protected holdout boundary."""


class AuthorizationError(DatasetError):
    """An import lacks an explicit operator authorization note."""


class NormalizationError(ValueError):
    """A raw bar failed normalization/validation with a stable issue kind."""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        session_date: Optional[date] = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.session_date = session_date


@dataclass(frozen=True)
class DatasetFilters:
    """Selective symbol/date filters passed to adapters and recorded in reports."""

    symbols: Optional[tuple[str, ...]] = None
    from_date: Optional[date] = None
    to_date: Optional[date] = None

    def __post_init__(self) -> None:
        if self.symbols is not None:
            cleaned = tuple(sorted({str(s).strip() for s in self.symbols if str(s).strip()}))
            object.__setattr__(self, "symbols", cleaned or None)
        if self.from_date is not None and not isinstance(self.from_date, date):
            object.__setattr__(self, "from_date", date.fromisoformat(str(self.from_date)))
        if self.to_date is not None and not isinstance(self.to_date, date):
            object.__setattr__(self, "to_date", date.fromisoformat(str(self.to_date)))
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise DatasetError("from_date must be <= to_date")

    def with_to_date(self, value: Optional[date]) -> "DatasetFilters":
        return DatasetFilters(self.symbols, self.from_date, value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbols": list(self.symbols) if self.symbols else None,
            "from_date": self.from_date.isoformat() if self.from_date else None,
            "to_date": self.to_date.isoformat() if self.to_date else None,
        }


@dataclass(frozen=True)
class RawBar:
    """One adapter-mapped observation before normalization.

    Adapters convert source timestamps into timezone-aware UTC datetimes for
    intraday bars or :class:`datetime.date` for daily bars. ``timestamp`` for
    daily bars may still be a timezone-aware datetime; the normalizer converts
    it to its IST exchange date. Numeric values are intentionally unvalidated so
    the normalizer can classify invalid prices, OHLC and volume consistently.
    """

    source_symbol: str
    timestamp: Any
    open: Any
    high: Any
    low: Any
    close: Any
    volume: Any = None
    unit: Optional[str] = None
    token: Optional[str] = None
    declared_date: Optional[date] = None
    isin: Optional[str] = None
    series: Optional[str] = None
    volume_unavailable: bool = False
    issue_kind: Optional[str] = None
    issue_message: str = ""


@dataclass(frozen=True)
class NormalizedBar:
    """A validated bar in integer paise plus source identity context."""

    candle: Candle
    session_date: date
    intraday: bool
    source_symbol: str
    instrument_type: str
    declared_unit: str
    volume_unavailable: bool = False
    isin: Optional[str] = None
    series: Optional[str] = None
    minute_index: Optional[int] = None

    @property
    def timestamp_key(self) -> str:
        return self.candle.trade_timestamp.isoformat()


@dataclass(frozen=True)
class InstrumentSpec:
    """Canonical instrument mapping for one source symbol."""

    source_symbol: str
    symbol: str
    token: str
    instrument_type: str = "equity"
    name: Optional[str] = None
    isin: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DatasetDescriptor:
    """Declared source/schema/rights metadata for an adapter."""

    provider_id: str
    dataset_id: str
    title: str
    source_url: str
    license_name: str
    license_url: str
    license_notes: str
    permission_status: str
    permission_notes: str
    adjustment_basis: str
    corporate_action_notes: str
    bar_interval: str  # "1m" or "1d"
    timestamp_convention: str  # minute_start | minute_end | exchange_date
    timestamp_zone: str
    price_unit: str  # rupees | paise | per_row
    volume_semantics: str
    source_label: str
    exchange: str = "NSE"
    survivorship_bias: bool = False
    source_revision: Optional[str] = None
    annotation: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DatasetDescriptor":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass(frozen=True)
class BarBatchResult:
    """Counts returned from writing one normalized batch."""

    stored: int
    updated: int = 0
    idempotent_existing: int = 0
    duplicates: int = 0
    conflicting_duplicates: int = 0
    revisions: int = 0
    revisions_applied: int = 0
    revisions_rejected: int = 0
    cross_source_conflicts: int = 0
    invalid: int = 0
    holdout_excluded: int = 0
