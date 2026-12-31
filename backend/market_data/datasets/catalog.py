"""Code-owned metadata and Phase 1 verification records for offline datasets.

These records are built from metadata-only review of dataset cards, READMEs,
small manifest/quality files and API tree listings. No snapshot data was
downloaded and no usage right is granted by this module. Dataset licenses are
kept separate from underlying exchange/broker rights.
"""

from __future__ import annotations

from typing import Any

WATCHLIST_SYMBOLS: tuple[str, ...] = (
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN",
    "BHARTIARTL", "ITC", "LT", "AXISBANK", "KOTAKBANK", "HINDUNILVR",
    "SUNPHARMA", "MARUTI",
)
INDEX_SYMBOLS: tuple[str, ...] = ("NIFTY", "BANKNIFTY")

# Metadata-only verdicts. None of these constitute legal or written permission.
DATASET_CATALOG: dict[str, dict[str, Any]] = {
    "hf_bsakash137": {
        "provider_id": "huggingface_bsakash137",
        "dataset_id": "bsakash137/indian-stock-market-minute-data",
        "title": "Indian Stock Market Data (NSE) - Minute & Daily",
        "source_url": "https://huggingface.co/datasets/bsakash137/indian-stock-market-minute-data",
        "revision": "metadata-reviewed-2026-12-31",
        "license_name": "MIT",
        "license_url": "https://huggingface.co/datasets/bsakash137/indian-stock-market-minute-data",
        "license_notes": (
            "Dataset compilation card declares MIT. Upstox/NSE terms for the underlying "
            "prices may apply independently."
        ),
        "underlying_rights": (
            "Prices originate from NSE via Upstox's historical candle API. No express "
            "written permission for local retention, recurring archival, backtesting or "
            "AI/ML dataset creation was verified."
        ),
        "permission_status": "CONDITIONAL_GO_PENDING_UPSTOX_TERMS",
        "permission_flags": {
            "local_retention_confirmed": False,
            "backtesting_confirmed": False,
            "redistribution_confirmed": False,
        },
        "license_summary": (
            "MIT compilation license; underlying Upstox/NSE access and usage terms still "
            "require operator confirmation before a real-data pilot."
        ),
        "schema": {
            "minute": "minute/*.parquet (10 shards); symbol, timestamp(µs UTC), "
                      "open/high/low/close float32, volume int64, oi int64",
            "daily": "day/train-00000.parquet; same columns; daily bars stamped 00:00 IST "
                     "(18:30 UTC previous day)",
            "price_unit": "rupees",
            "timestamp_convention": "minute_start UTC for minute; daily timestamp is 00:00 IST",
            "volume": "shares; 0 for indices",
        },
        "coverage": {
            "minute": "2022-01-03 to 2026-11-14 (as of metadata review)",
            "daily": "2000-01-03 to 2026-11-13 (as of metadata review)",
            "symbols": "3,182 NSE stocks, ETFs and indices; survivorship bias acknowledged",
        },
        "adjustment_basis": "split_bonus_adjusted",
        "corporate_action_notes": (
            "Split and bonus adjusted as of the latest update; not dividend adjusted. "
            "adjustments.csv lists symbols whose history was replaced and the old/new factor."
        ),
        "watchlist_verified": True,
        "index_verified": True,
        "watchlist_notes": (
            "Metadata review of symbols.csv found all 14 watchlist symbols plus NIFTY and "
            "BANKNIFTY (symbol 'NIFTY BANK') present."
        ),
    },
    "msx_india": {
        "provider_id": "huggingface_msx_india",
        "dataset_id": "Juhimishra/msx-india-nifty50",
        "title": "MSX India: NIFTY 50 one-minute bars, 2015-2026",
        "source_url": "https://huggingface.co/datasets/Juhimishra/msx-india-nifty50",
        "revision": "metadata-reviewed-2026-12-31",
        "license_name": "CC0-1.0",
        "license_url": "https://huggingface.co/datasets/Juhimishra/msx-india-nifty50",
        "license_notes": (
            "Dataset card declares CC0; minute bars are cleaned from a Kaggle CC0 dataset "
            "and traded factors are derived from NSE public daily equity files."
        ),
        "underlying_rights": (
            "Kaggle source is CC0; NSE-derived traded factor files and exchange data terms "
            "were not independently confirmed for this workflow."
        ),
        "permission_status": "CONDITIONAL_GO_PENDING_KAGGLE_NSE_FACTOR_TERMS",
        "permission_flags": {
            "local_retention_confirmed": False,
            "backtesting_confirmed": False,
            "redistribution_confirmed": False,
        },
        "license_summary": (
            "CC0 compilation; verify Kaggle/NSE-derived factor usage and exchange terms "
            "before a real-data pilot."
        ),
        "schema": {
            "files": "days/YYYY/YYYY-MM-DD.csv.gz: symbol,time,open,high,low,close,volume",
            "price_unit": "paise (integer)",
            "timestamp_convention": "minute_start IST (traded minutes only; no gap fill)",
            "sidecars": "manifest.json, quality.json, traded/YYYY.json factors (x1,000,000)",
        },
        "coverage": {
            "days": "2015-01-09 to 2026-05-15 (stocks through 2026-04-08; metadata review)",
            "symbols": "52 symbols: 49 NIFTY 50 stocks plus NIFTY 50, NIFTY BANK, INDIA VIX; "
                       "Diwali Muhurat sessions included; removals documented in quality.json",
        },
        "adjustment_basis": "adjusted",
        "corporate_action_notes": (
            "Minute bars adjusted for later splits, bonuses and dividends. traded/YYYY.json "
            "factors describe the actual on-screen price/volume that day."
        ),
        "watchlist_verified": True,
        "index_verified": True,
        "watchlist_notes": (
            "Metadata review of manifest found all 14 watchlist symbols plus NIFTY 50 and "
            "NIFTY BANK indices present."
        ),
    },
    "tejhq": {
        "provider_id": "huggingface_tejhq",
        "dataset_id": "tejhq/indian-markets",
        "title": "TejHQ Indian Markets",
        "source_url": "https://huggingface.co/datasets/tejhq/indian-markets",
        "revision": "metadata-reviewed-2026-12-31",
        "license_name": "other (exchange-public-data)",
        "license_url": "https://tejhq.dev/data-terms",
        "license_notes": (
            "Dataset card uses license 'other' named exchange-public-data, built from NSE/BSE "
            "official bhavcopy. TejHQ terms permit personal/research use but not redistribution "
            "or commercial use; exchange terms apply independently."
        ),
        "underlying_rights": (
            "NSE/BSE bhavcopy-derived end-of-day data. No express permission for local "
            "retention, recurring archival, backtesting or dataset creation was verified. "
            "No intraday bars and no index rows are published in this dataset."
        ),
        "permission_status": "CONDITIONAL_GO_EOD_ONLY_PENDING_NSE_BSE_TERMS",
        "permission_flags": {
            "local_retention_confirmed": False,
            "backtesting_confirmed": False,
            "redistribution_confirmed": False,
        },
        "license_summary": (
            "Personal/research compilation terms and independent NSE/BSE terms require "
            "operator confirmation; end-of-day data only."
        ),
        "schema": {
            "raw": "nse/year=YYYY/nse_YYYY.parquet and bse/year=YYYY/bse_YYYY.parquet; "
                   "date, symbol, series, isin, name, open/high/low/close float64 INR, last, "
                   "prev_close, volume int64, turnover, trades",
            "adjusted": "prices_adjusted/{ex}_YYYY.parquet adds adj_factor_cumulative and "
                        "adj_close; raw OHLC columns remain in the tree",
            "corporate_actions": "actions/{ex}_YYYY.parquet; symbol_history/*.parquet maps "
                                 "ISIN/name intervals; demerger_factors/*.parquet",
            "price_unit": "rupees",
            "timestamp_convention": "exchange_date",
        },
        "coverage": {
            "nse": "2010-01-04 to end of month before last (metadata review)",
            "bse": "2024-07-08 onward (CMTS cutover)",
            "symbols": "NSE/BSE listed equities; delisted universe kept; indices are not "
                       "published because bhavcopy is an equity file",
        },
        "adjustment_basis": "split_bonus_dividend_demerger_adjusted",
        "corporate_action_notes": (
            "Raw tree is unadjusted. prices_adjusted supplies adj_factor_cumulative and "
            "adj_close for splits, bonuses, dividends and selected demergers. The adapter "
            "scales OHLC by the published factor for adjusted imports and labels that derivation."
        ),
        "watchlist_verified": False,
        "index_verified": False,
        "watchlist_notes": (
            "Metadata confirms an NSE/BSE exchange bhavcopy equity universe with symbol_history; "
            "per-symbol presence of the 14 watchlist stocks is to be confirmed on an authorized "
            "snapshot. NIFTY and BANKNIFTY are not available in this equity-only dataset."
        ),
    },
    "authorized_csv": {
        "provider_id": "operator_csv",
        "dataset_id": "authorized-local-csv",
        "title": "Operator-authorized local CSV",
        "source_url": "",
        "revision": None,
        "license_name": "operator-declared authorization",
        "license_url": "",
        "license_notes": "No dataset license is assumed; each file requires an explicit "
                         "authorization note covering source, access and retention.",
        "underlying_rights": "Operator must confirm the file's source and intended usage rights.",
        "permission_status": "PER_FILE_OPERATOR_AUTHORIZATION_REQUIRED",
        "permission_flags": {
            "local_retention_confirmed": False,
            "backtesting_confirmed": False,
            "redistribution_confirmed": False,
        },
        "license_summary": "Local operator import only; no automated collection or network access.",
        "schema": {
            "columns": "symbol,token,timestamp,unit,open,high,low,close,volume (+ optional date)",
            "timestamp_convention": "minute_start with timezone offset",
            "unit": "explicit per-row 'rupees' or 'paise'",
        },
        "coverage": {"scope": "supplied file only"},
        "adjustment_basis": "operator-declared",
        "corporate_action_notes": "Adjustment basis is declared by the operator per import.",
        "watchlist_verified": False,
        "index_verified": False,
        "watchlist_notes": "Depends on the supplied file.",
    },
}


def catalog_record(key: str) -> dict[str, Any]:
    """Return a copy of one dataset metadata record."""
    return dict(DATASET_CATALOG[key])


def phase1_summary() -> dict[str, Any]:
    """Return metadata-only Phase 1 verification summary with explicit limits."""
    return {
        "verified_on": "2026-12-31",
        "method": "metadata-only review of Hugging Face cards, READMEs, manifests and small "
                  "symbol/quality metadata; no snapshot bulk download and no network use by code",
        "datasets": {
            key: {
                "dataset_id": record["dataset_id"],
                "license_name": record["license_name"],
                "license_notes": record["license_notes"],
                "underlying_rights": record["underlying_rights"],
                "permission_status": record["permission_status"],
                "permission_flags": record["permission_flags"],
                "watchlist_verified": record["watchlist_verified"],
                "index_verified": record["index_verified"],
                "watchlist_notes": record["watchlist_notes"],
                "coverage": record["coverage"],
                "adjustment_basis": record["adjustment_basis"],
            }
            for key, record in DATASET_CATALOG.items()
        },
    }
