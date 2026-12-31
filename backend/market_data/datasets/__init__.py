"""Offline historical dataset research framework.

Local-file-only dataset adapters, normalization, quality reporting, isolated
research SQLite storage and backtest integration. No network or broker access.
"""

from backend.market_data.datasets.models import (
    AuthorizationError,
    DatasetDescriptor,
    DatasetError,
    DatasetFilters,
    DatasetFormatError,
    DependencyError,
    HoldoutBoundaryError,
    InstrumentSpec,
    NormalizationError,
    ProvenanceConflictError,
    UnsafeDatabaseError,
)

__all__ = [
    "AuthorizationError",
    "DatasetDescriptor",
    "DatasetError",
    "DatasetFilters",
    "DatasetFormatError",
    "DependencyError",
    "HoldoutBoundaryError",
    "InstrumentSpec",
    "NormalizationError",
    "ProvenanceConflictError",
    "UnsafeDatabaseError",
]
