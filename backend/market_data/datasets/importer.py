"""Offline dataset importer into an isolated, provenance-tracked research DB.

The importer streams each selected file once through an adapter, normalizes and
validates each observation through the shared cache contract, and commits one
file atomically. Completed files are keyed by content hash so an interrupted or
repeated run resumes without duplicating data. Cross-source and adjustment-basis
mixing is rejected explicitly; historical revisions are logged and rejected by
default.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from backend.core.market_time import IST
from backend.market_data.cache import HOLDOUT_FROM
from backend.market_data.datasets.adapters import create_adapter, DatasetFile
from backend.market_data.datasets.identity import (
    expand_symbol_filters,
    normalize_symbol_map,
)
from backend.market_data.datasets.models import (
    AuthorizationError,
    DatasetDescriptor,
    DatasetError,
    DatasetFilters,
    HoldoutBoundaryError,
    InstrumentSpec,
    NormalizationError,
    ProvenanceConflictError,
)
from backend.market_data.datasets.normalize import normalize_raw_bar, validate_identity
from backend.market_data.datasets.quality import (
    FileQuality,
    build_per_symbol_report,
    parse_file_qualities,
    summarize_quality,
)
from backend.market_data.datasets.research_db import ResearchDatabase, utc_now_iso


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_import_id(
    descriptor: DatasetDescriptor, filters: DatasetFilters, source: Path | str
) -> str:
    payload = {
        "provider_id": descriptor.provider_id,
        "dataset_id": descriptor.dataset_id,
        "source_label": descriptor.source_label,
        "adjustment_basis": descriptor.adjustment_basis,
        "bar_interval": descriptor.bar_interval,
        "exchange": descriptor.exchange,
        "timestamp_convention": descriptor.timestamp_convention,
        "price_unit": descriptor.price_unit,
        "filters": filters.to_dict(),
        "source": str(Path(source).resolve()),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "ds-" + hashlib.sha256(encoded).hexdigest()[:16]


def _instrument_spec(spec: InstrumentSpec, raw_symbol: str) -> InstrumentSpec:
    return InstrumentSpec(
        source_symbol=raw_symbol,
        symbol=spec.symbol,
        token=spec.token,
        instrument_type=spec.instrument_type,
        name=spec.name,
        isin=spec.isin,
    )


def _note_instrument(
    database: ResearchDatabase,
    spec: InstrumentSpec,
    descriptor: DatasetDescriptor,
    import_id: str,
    *,
    isin: Optional[str],
    series: Optional[str],
    instrument_seen: dict[tuple[str, str, str], tuple[Optional[str], Optional[str]]],
) -> None:
    key = (spec.symbol, spec.token, spec.source_symbol)
    values = (isin or spec.isin, series)
    if instrument_seen.get(key) == values:
        return
    database.execute(
        """INSERT INTO dataset_instruments(
               symbol, token, source_symbol, instrument_type, name, isin, series,
               provider_id, source_label, adjustment_basis, import_id, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(symbol, token, source_symbol) DO UPDATE SET
               instrument_type=excluded.instrument_type,
               name=excluded.name, isin=excluded.isin, series=excluded.series,
               provider_id=excluded.provider_id, source_label=excluded.source_label,
               adjustment_basis=excluded.adjustment_basis,
               import_id=excluded.import_id, updated_at=excluded.updated_at""",
        (
            spec.symbol, spec.token, spec.source_symbol, spec.instrument_type,
            spec.name or spec.source_symbol, values[0], values[1],
            descriptor.provider_id, descriptor.source_label,
            descriptor.adjustment_basis, import_id, utc_now_iso(),
        ),
    )
    instrument_seen[key] = values


def _ensure_provenance(
    database: ResearchDatabase,
    spec: InstrumentSpec,
    descriptor: DatasetDescriptor,
    import_id: str,
) -> None:
    row = database.query_one(
        "SELECT * FROM dataset_symbol_provenance WHERE symbol=? AND token=?",
        (spec.symbol, spec.token),
    )
    if row is not None:
        mismatches = []
        if row["provider_id"] != descriptor.provider_id:
            mismatches.append(f"provider {row['provider_id']!r} != {descriptor.provider_id!r}")
        if row["source_label"] != descriptor.source_label:
            mismatches.append(
                f"source_label {row['source_label']!r} != {descriptor.source_label!r}"
            )
        if row["adjustment_basis"] != descriptor.adjustment_basis:
            mismatches.append(
                f"adjustment_basis {row['adjustment_basis']!r} != "
                f"{descriptor.adjustment_basis!r}"
            )
        if mismatches:
            raise ProvenanceConflictError(
                f"Refusing to mix incompatible provenance for {spec.symbol}/{spec.token}: "
                + "; ".join(mismatches)
            )
        return
    other = database.query_one(
        "SELECT symbol FROM dataset_symbol_provenance WHERE token=? AND symbol<>? LIMIT 1",
        (spec.token, spec.symbol),
    )
    if other is not None:
        raise ProvenanceConflictError(
            f"Instrument token {spec.token!r} is already assigned to {other['symbol']!r}; "
            f"refusing {spec.symbol!r}"
        )
    sources = database.query_all(
        "SELECT DISTINCT source FROM candles WHERE symbol=? AND token=? LIMIT 5",
        (spec.symbol, spec.token),
    )
    for source_row in sources:
        if source_row["source"] != descriptor.source_label:
            raise ProvenanceConflictError(
                f"Existing candles for {spec.symbol}/{spec.token} came from source "
                f"{source_row['source']!r}; refusing to mix {descriptor.source_label!r}"
            )
    database.execute(
        """INSERT INTO dataset_symbol_provenance(
               symbol, token, provider_id, dataset_id, source_label, adjustment_basis,
               import_id, updated_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (
            spec.symbol, spec.token, descriptor.provider_id, descriptor.dataset_id,
            descriptor.source_label, descriptor.adjustment_basis, import_id, utc_now_iso(),
        ),
    )


def _insert_candle(
    database: ResearchDatabase,
    bar,
    descriptor: DatasetDescriptor,
    import_id: str,
    file_key: str,
    fetched_at: str,
) -> None:
    candle = bar.candle
    database.execute(
        """INSERT INTO candles(symbol, token, trade_timestamp, trade_date, open, high, low,
                               close, volume, source, fetched_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            candle.symbol, candle.token, candle.trade_timestamp.isoformat(),
            candle.trade_date.isoformat(), candle.open, candle.high, candle.low,
            candle.close, candle.volume, descriptor.source_label, fetched_at,
        ),
    )
    database.execute(
        """INSERT INTO dataset_candle_origin(
               symbol, token, trade_timestamp, import_id, file_key)
           VALUES(?,?,?,?,?)
           ON CONFLICT(symbol, token, trade_timestamp) DO UPDATE SET
               import_id=excluded.import_id, file_key=excluded.file_key""",
        (
            candle.symbol, candle.token, candle.trade_timestamp.isoformat(),
            import_id, file_key,
        ),
    )


def _existing_candle(database: ResearchDatabase, symbol: str, token: str,
                     trade_timestamp: str):
    return database.query_one(
        """SELECT c.open, c.high, c.low, c.close, c.volume, c.source, c.fetched_at,
                  o.import_id AS origin_import_id, o.file_key AS origin_file_key
             FROM candles c
             LEFT JOIN dataset_candle_origin o
               ON o.symbol=c.symbol AND o.token=c.token
              AND o.trade_timestamp=c.trade_timestamp
            WHERE c.symbol=? AND c.token=? AND c.trade_timestamp=?""",
        (symbol, token, trade_timestamp),
    )


def _candle_values(row) -> dict[str, int]:
    return {key: int(row[key]) for key in ("open", "high", "low", "close", "volume")}


def _import_file(
    database: ResearchDatabase,
    adapter,
    descriptor: DatasetDescriptor,
    file: DatasetFile,
    import_id: str,
    symbol_map: dict[str, InstrumentSpec],
    descriptor_filters: DatasetFilters,
    adapter_filters: DatasetFilters,
    *,
    apply_revisions: bool,
    strict_symbols: bool,
    auto_csv_identity: bool,
    sha256: str,
    file_key: str,
) -> tuple[FileQuality, int, int]:
    """Import one file atomically. Returns (quality, rows_read, stored)."""
    started = utc_now_iso()
    started_tx = False
    # Record in-progress state in its own short transaction so an interrupted
    # process leaves a resumable marker while bars remain all-or-nothing.
    database.begin()
    try:
        database.execute(
            """INSERT INTO dataset_files(
                   import_id, file_key, relative_path, sha256, size_bytes, status,
                   started_at, completed_at, error, rows_read, quality_json)
               VALUES(?,?,?,?,?,'in_progress',?,NULL,'',0,NULL)
               ON CONFLICT(import_id, file_key) DO UPDATE SET
                   relative_path=excluded.relative_path, sha256=excluded.sha256,
                   size_bytes=excluded.size_bytes, status='in_progress',
                   started_at=excluded.started_at, completed_at=NULL, error=''""",
            (
                import_id, file_key, file.relative_path, sha256,
                file.path.stat().st_size, started,
            ),
        )
        database.commit()
    except Exception:
        database.rollback()
        raise
    try:
        database.begin()
        started_tx = True
        quality = FileQuality()
        instrument_seen: dict[tuple[str, str, str], tuple[Optional[str], Optional[str]]] = {}
        provenance_checked: set[tuple[str, str]] = set()
        stored = 0
        iterator = adapter.read_bars(file, adapter_filters)
        close_iterator = getattr(iterator, "close", None)
        try:
            for raw in iterator:
                quality.rows_read += 1
                raw_symbol = str(raw.source_symbol or "").strip()
                spec = symbol_map.get(raw.source_symbol)
                if spec is None:
                    spec = symbol_map.get(raw_symbol)
                if spec is None and auto_csv_identity:
                    token_value = str(raw.token or "").strip()
                    try:
                        validate_identity(raw_symbol, token_value)
                    except NormalizationError as exc:
                        quality.note_global(
                            "invalid_identity", raw.source_symbol,
                            detail=str(exc),
                        )
                        continue
                    spec = InstrumentSpec(
                        source_symbol=raw_symbol, symbol=raw_symbol,
                        token=token_value, instrument_type="equity",
                        name=raw_symbol,
                    )
                if spec is None:
                    quality.note_global(
                        "unmapped_symbol", raw.source_symbol,
                        detail=f"no mapping for source symbol {raw.source_symbol!r}",
                    )
                    database.execute(
                        """INSERT INTO dataset_unmapped_symbols(
                               import_id, source_symbol, rows, last_file)
                           VALUES(?,?,1,?)
                           ON CONFLICT(import_id, source_symbol) DO UPDATE SET
                               rows=rows+1, last_file=excluded.last_file""",
                        (import_id, raw.source_symbol, file.relative_path),
                    )
                    if strict_symbols:
                        raise DatasetError(
                            f"Unmapped source symbol {raw.source_symbol!r} in "
                            f"{file.relative_path}"
                        )
                    continue
                resolved = _instrument_spec(spec, raw_symbol)
                quality.ensure_symbol(resolved)
                _note_instrument(
                    database, resolved, descriptor, import_id,
                    isin=raw.isin, series=raw.series, instrument_seen=instrument_seen,
                )
                try:
                    bar = normalize_raw_bar(
                        raw, descriptor, symbol=resolved.symbol, token=resolved.token,
                        instrument_type=resolved.instrument_type,
                    )
                except NormalizationError as exc:
                    quality.record_invalid(resolved.symbol, exc, resolved.source_symbol)
                    continue
                if (descriptor_filters.from_date is not None
                        and bar.session_date < descriptor_filters.from_date):
                    quality.note_global(
                        "filtered_out_date", resolved.symbol,
                        detail=f"session {bar.session_date.isoformat()} before from_date",
                        session_date=bar.session_date,
                    )
                    continue
                if (descriptor_filters.to_date is not None
                        and bar.session_date > descriptor_filters.to_date):
                    quality.note_global(
                        "filtered_out_date", resolved.symbol,
                        detail=f"session {bar.session_date.isoformat()} after to_date",
                        session_date=bar.session_date,
                    )
                    continue

                provenance_key = (resolved.symbol, resolved.token)
                if provenance_key not in provenance_checked:
                    _ensure_provenance(database, resolved, descriptor, import_id)
                    provenance_checked.add(provenance_key)
                if bar.intraday:
                    slot = int(bar.minute_index or 0)
                else:
                    slot = 0
                timestamp_key = bar.candle.trade_timestamp.isoformat()
                existing = _existing_candle(
                    database, bar.candle.symbol, bar.candle.token, timestamp_key
                )
                if existing is None:
                    _insert_candle(
                        database, bar, descriptor, import_id, file_key, started
                    )
                    quality.accept(bar, slot, file.relative_path)
                    quality.record_symbol_counter(bar.candle.symbol, "stored")
                    stored += 1
                    continue

                incoming = {
                    "open": bar.candle.open,
                    "high": bar.candle.high,
                    "low": bar.candle.low,
                    "close": bar.candle.close,
                    "volume": bar.candle.volume,
                }
                existing_values = _candle_values(existing)
                quality.record_issue(
                    bar.candle.symbol, "duplicate_timestamps",
                    session_date=bar.session_date,
                    detail=f"duplicate timestamp {timestamp_key} in {file.relative_path}",
                )
                origin_file_key = existing["origin_file_key"]
                if existing_values == incoming:
                    if origin_file_key == file_key:
                        quality.record_issue(
                            bar.candle.symbol, "duplicate_same_file",
                            session_date=bar.session_date,
                            detail=f"identical duplicate timestamp within {file.relative_path}",
                        )
                    else:
                        quality.record_symbol_counter(
                            bar.candle.symbol, "idempotent_existing"
                        )
                    continue
                if origin_file_key == file_key:
                    quality.record_issue(
                        bar.candle.symbol, "conflicting_duplicates",
                        session_date=bar.session_date,
                        detail=(
                            f"conflicting duplicate timestamp {timestamp_key} within "
                            f"{file.relative_path}"
                        ),
                    )
                    continue
                # Same symbol from an already imported file: historical revision.
                action = "applied" if apply_revisions else "rejected"
                database.execute(
                    """INSERT INTO dataset_revisions(
                           import_id, file_key, symbol, token, trade_timestamp,
                           existing_json, incoming_json, action, logged_at)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        import_id, file_key, bar.candle.symbol, bar.candle.token,
                        timestamp_key, json.dumps(existing_values, sort_keys=True),
                        json.dumps(incoming, sort_keys=True), action, utc_now_iso(),
                    ),
                )
                quality.record_symbol_counter(bar.candle.symbol, "revisions")
                if not apply_revisions:
                    quality.record_symbol_counter(
                        bar.candle.symbol, "revisions_rejected"
                    )
                    continue
                fetched_at = utc_now_iso()
                database.execute(
                    """UPDATE candles
                          SET open=?, high=?, low=?, close=?, volume=?,
                              source=?, fetched_at=?
                        WHERE symbol=? AND token=? AND trade_timestamp=?""",
                    (
                        incoming["open"], incoming["high"], incoming["low"],
                        incoming["close"], incoming["volume"], descriptor.source_label,
                        fetched_at, bar.candle.symbol, bar.candle.token, timestamp_key,
                    ),
                )
                database.execute(
                    """UPDATE dataset_candle_origin
                          SET import_id=?, file_key=?
                        WHERE symbol=? AND token=? AND trade_timestamp=?""",
                    (
                        import_id, file_key, bar.candle.symbol, bar.candle.token,
                        timestamp_key,
                    ),
                )
                quality.mark_seen(bar, slot, file.relative_path)
                quality.record_symbol_counter(bar.candle.symbol, "updated")
                quality.record_symbol_counter(bar.candle.symbol, "revisions_applied")
        finally:
            if close_iterator is not None:
                try:
                    close_iterator()
                except Exception:
                    pass
        database.execute(
            """UPDATE dataset_files
                  SET status='completed', completed_at=?, error='',
                      rows_read=?, quality_json=?
                WHERE import_id=? AND file_key=?""",
            (
                utc_now_iso(), quality.rows_read, json.dumps(quality.to_dict()),
                import_id, file_key,
            ),
        )
        database.commit()
        started_tx = False
        return quality, quality.rows_read, stored
    except BaseException as exc:
        if started_tx:
            database.rollback()
        status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
        try:
            error_text = str(exc)[:1000]
            database.begin()
            database.execute(
                """INSERT INTO dataset_files(
                       import_id, file_key, relative_path, sha256, size_bytes, status,
                       started_at, completed_at, error, rows_read, quality_json)
                   VALUES(?,?,?,?,?,?,?,?,?,0,NULL)
                   ON CONFLICT(import_id, file_key) DO UPDATE SET
                       status=excluded.status, completed_at=excluded.completed_at,
                       error=excluded.error, rows_read=0, quality_json=NULL""",
                (
                    import_id, file_key, file.relative_path, sha256,
                    file.path.stat().st_size, status, started, utc_now_iso(),
                    error_text,
                ),
            )
            database.execute(
                """UPDATE dataset_imports SET status='failed', summary_json=?
                    WHERE import_id=?""",
                (
                    json.dumps({"error": str(exc)[:1000], "file": file.relative_path}),
                    import_id,
                ),
            )
            database.commit()
        except Exception:
            database.rollback()
        raise


def _load_specs(database: ResearchDatabase, import_id: str) -> dict[str, InstrumentSpec]:
    rows = database.query_all(
        """SELECT symbol, token, source_symbol, instrument_type, name, isin, series
             FROM dataset_instruments WHERE import_id=?
            ORDER BY symbol, source_symbol""",
        (import_id,),
    )
    specs: dict[str, InstrumentSpec] = {}
    for row in rows:
        symbol = row["symbol"]
        if symbol in specs:
            continue
        specs[symbol] = InstrumentSpec(
            source_symbol=row["source_symbol"],
            symbol=symbol,
            token=row["token"],
            instrument_type=row["instrument_type"],
            name=row["name"],
            isin=row["isin"],
        )
    return specs


def _store_corporate_actions(
    database: ResearchDatabase,
    import_id: str,
    actions: Optional[dict[str, Any]],
) -> None:
    database.execute(
        "DELETE FROM dataset_corporate_actions WHERE import_id=?", (import_id,)
    )
    if not isinstance(actions, dict):
        return
    by_symbol = actions.get("by_symbol")
    if not isinstance(by_symbol, dict):
        return
    for symbol, items in by_symbol.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            ex_date = str(item.get("ex_date") or "")
            action_type = str(item.get("type") or "")
            source_file = str(item.get("source_file") or "")
            database.execute(
                """INSERT OR REPLACE INTO dataset_corporate_actions(
                       import_id, symbol, ex_date, action_type, payload_json, source_file)
                   VALUES(?,?,?,?,?,?)""",
                (
                    import_id, str(symbol), ex_date, action_type,
                    json.dumps(item, sort_keys=True, default=str), source_file,
                ),
            )


def _finalize_import(
    database: ResearchDatabase,
    adapter,
    source: Path | str,
    descriptor: DatasetDescriptor,
    filters: DatasetFilters,
    adapter_filters: DatasetFilters,
    import_id: str,
    *,
    files_discovered: int,
    files_processed: int,
    files_skipped: int,
    stored_this_run: int,
) -> dict[str, Any]:
    rows = database.query_all(
        """SELECT quality_json FROM dataset_files
            WHERE import_id=? AND status='completed'
            ORDER BY relative_path, file_key""",
        (import_id,),
    )
    merged = parse_file_qualities(
        [{"quality_json": row["quality_json"]} for row in rows]
    )
    specs = _load_specs(database, import_id)
    actions: Optional[dict[str, Any]] = None
    actions_error = None
    try:
        actions = adapter.corporate_actions(source, adapter_filters)
    except DatasetError as exc:
        actions_error = str(exc)
        actions = {"by_symbol": {}, "files": [], "error": actions_error}
    reports = build_per_symbol_report(
        merged,
        descriptor=descriptor,
        filters=filters,
        specs=specs,
        import_id=import_id,
        corporate_actions=actions if isinstance(actions, dict) else None,
    )
    summary = summarize_quality(merged)
    summary.update({
        "import_id": import_id,
        "provider_id": descriptor.provider_id,
        "dataset_id": descriptor.dataset_id,
        "source_label": descriptor.source_label,
        "adjustment_basis": descriptor.adjustment_basis,
        "bar_interval": descriptor.bar_interval,
        "exchange": descriptor.exchange,
        "filters": filters.to_dict(),
        "holdout_from": HOLDOUT_FROM.isoformat(),
        "files_discovered": files_discovered,
        "files_processed": files_processed,
        "files_skipped": files_skipped,
        "stored_this_run": stored_this_run,
        "symbols": sorted(reports),
        "corporate_actions_error": actions_error,
    })
    unmapped_rows = database.query_all(
        """SELECT source_symbol, rows, last_file FROM dataset_unmapped_symbols
            WHERE import_id=? ORDER BY source_symbol""",
        (import_id,),
    )
    summary["unmapped_symbols"] = [
        {"source_symbol": row["source_symbol"], "rows": row["rows"],
         "last_file": row["last_file"]}
        for row in unmapped_rows
    ]

    now = utc_now_iso()
    database.begin()
    try:
        _store_corporate_actions(database, import_id, actions)
        database.execute(
            "DELETE FROM dataset_symbol_reports WHERE import_id=?", (import_id,)
        )
        for symbol, report in reports.items():
            database.execute(
                """INSERT INTO dataset_symbol_reports(
                       import_id, symbol, report_json, generated_at)
                   VALUES(?,?,?,?)""",
                (import_id, symbol, json.dumps(report, sort_keys=True, default=str), now),
            )
        database.execute(
            """UPDATE dataset_imports
                  SET status='completed', completed_at=?, summary_json=?,
                      corporate_actions_json=?
                WHERE import_id=?""",
            (
                now, json.dumps(summary, sort_keys=True, default=str),
                json.dumps(actions, sort_keys=True, default=str)
                if isinstance(actions, dict) else None,
                import_id,
            ),
        )
        database.execute(
            """INSERT INTO cache_meta(key, value) VALUES('data_version', ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (import_id,),
        )
        database.execute(
            """INSERT INTO cache_meta(key, value) VALUES('data_version_note', ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (
                json.dumps({
                    "provider_id": descriptor.provider_id,
                    "dataset_id": descriptor.dataset_id,
                    "source_label": descriptor.source_label,
                    "adjustment_basis": descriptor.adjustment_basis,
                    "filters": filters.to_dict(),
                }, sort_keys=True),
            ),
        )
        database.commit()
    except Exception:
        database.rollback()
        raise
    return {
        "import_id": import_id,
        "status": "completed",
        "database": str(database.path.resolve()),
        "provider_id": descriptor.provider_id,
        "dataset_id": descriptor.dataset_id,
        "source_label": descriptor.source_label,
        "adjustment_basis": descriptor.adjustment_basis,
        "bar_interval": descriptor.bar_interval,
        "exchange": descriptor.exchange,
        "filters": filters.to_dict(),
        "files_discovered": files_discovered,
        "files_processed": files_processed,
        "files_skipped": files_skipped,
        "stored": stored_this_run,
        "summary": summary,
        "symbols": reports,
        "holdout_from": HOLDOUT_FROM.isoformat(),
        "descriptor": descriptor.to_dict(),
    }


def import_dataset(
    source: Path | str,
    database: Path | str,
    *,
    provider: str = "authorized_csv",
    authorization_note: str,
    symbol_map: Optional[Any] = None,
    filters: Optional[DatasetFilters] = None,
    apply_revisions: bool = False,
    strict_symbols: bool = False,
    adapter_options: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Import a local dataset snapshot into an isolated research database."""
    if not isinstance(authorization_note, str) or not authorization_note.strip():
        raise AuthorizationError(
            "Provide a source/access and retention authorization note before importing."
        )
    if filters is None:
        filters = DatasetFilters()
    elif isinstance(filters, dict):
        filters = DatasetFilters(**filters)
    if filters.from_date is not None and filters.from_date >= HOLDOUT_FROM:
        raise HoldoutBoundaryError(
            f"from_date {filters.from_date.isoformat()} is at or after the protected "
            f"holdout boundary {HOLDOUT_FROM.isoformat()}"
        )
    adapter = create_adapter(provider, **(adapter_options or {}))
    descriptor = adapter.descriptor
    auto_csv_identity = symbol_map is None and descriptor.provider_id == "operator_csv"
    if auto_csv_identity:
        # Preserve the existing authorized-CSV contract: the row's symbol and
        # token define research identity unless an explicit symbol-map is given.
        normalized_map: dict[str, InstrumentSpec] = {}
        source_symbols = tuple(filters.symbols) if filters.symbols else None
    else:
        normalized_map = normalize_symbol_map(symbol_map)
        source_symbols = expand_symbol_filters(filters.symbols, normalized_map)
    adapter_filters = DatasetFilters(
        symbols=source_symbols, from_date=filters.from_date, to_date=filters.to_date
    )
    source_path = Path(source)
    files = adapter.discover(source_path, adapter_filters)
    import_id = compute_import_id(descriptor, filters, source_path)
    with ResearchDatabase(database) as research:
        now = utc_now_iso()
        existing = research.get_import(import_id)
        research.begin()
        try:
            if existing is None:
                research.execute(
                    """INSERT INTO dataset_imports(
                           import_id, provider_id, dataset_id, source_label,
                           adjustment_basis, descriptor_json, filters_json,
                           authorization_note, status, started_at, completed_at,
                           summary_json, corporate_actions_json)
                       VALUES(?,?,?,?,?,?,?,?,'in_progress',?,NULL,'{}',NULL)""",
                    (
                        import_id, descriptor.provider_id, descriptor.dataset_id,
                        descriptor.source_label, descriptor.adjustment_basis,
                        json.dumps(descriptor.to_dict(), sort_keys=True, default=str),
                        json.dumps(filters.to_dict(), sort_keys=True),
                        authorization_note.strip(), now,
                    ),
                )
            else:
                research.execute(
                    """UPDATE dataset_imports
                          SET status='in_progress', completed_at=NULL,
                              authorization_note=?, descriptor_json=?, filters_json=?,
                              summary_json='{}'
                        WHERE import_id=?""",
                    (
                        authorization_note.strip(),
                        json.dumps(descriptor.to_dict(), sort_keys=True, default=str),
                        json.dumps(filters.to_dict(), sort_keys=True), import_id,
                    ),
                )
            research.commit()
        except Exception:
            research.rollback()
            raise

        files_processed = 0
        files_skipped = 0
        stored_this_run = 0
        for file in files:
            sha256 = _sha256_file(file.path)
            file_key = f"{file.relative_path}@{sha256[:16]}"
            existing_file = research.query_one(
                "SELECT status FROM dataset_files WHERE import_id=? AND file_key=?",
                (import_id, file_key),
            )
            if existing_file is not None and existing_file["status"] == "completed":
                files_skipped += 1
                continue
            _quality, _rows, stored = _import_file(
                research, adapter, descriptor, file, import_id, normalized_map,
                filters, adapter_filters, apply_revisions=apply_revisions,
                strict_symbols=strict_symbols, auto_csv_identity=auto_csv_identity,
                sha256=sha256, file_key=file_key,
            )
            files_processed += 1
            stored_this_run += stored
        result = _finalize_import(
            research, adapter, source_path, descriptor, filters, adapter_filters,
            import_id, files_discovered=len(files), files_processed=files_processed,
            files_skipped=files_skipped, stored_this_run=stored_this_run,
        )
        return result


def build_research_report(
    database: Path | str, import_id: Optional[str] = None
) -> dict[str, Any]:
    """Build a JSON-serializable quality/provenance report from a research DB."""
    with ResearchDatabase(database, create=False) as research:
        if import_id is None:
            row = research.query_one(
                """SELECT import_id FROM dataset_imports
                    WHERE status='completed'
                    ORDER BY completed_at DESC, import_id DESC LIMIT 1"""
            )
            if row is None:
                raise DatasetError(f"No completed dataset import in {database}")
            import_id = row["import_id"]
        import_row = research.get_import(import_id)
        if import_row is None:
            raise DatasetError(f"Unknown import_id {import_id!r}")
        report_rows = research.query_all(
            """SELECT symbol, report_json FROM dataset_symbol_reports
                WHERE import_id=? ORDER BY symbol""",
            (import_id,),
        )
        symbols = {
            row["symbol"]: json.loads(row["report_json"]) for row in report_rows
        }
        files = [
            dict(row) for row in research.query_all(
                """SELECT relative_path, file_key, sha256, size_bytes, status,
                          rows_read, completed_at, error
                     FROM dataset_files WHERE import_id=?
                    ORDER BY relative_path, file_key""",
                (import_id,),
            )
        ]
        revisions = [
            dict(row) for row in research.query_all(
                """SELECT symbol, token, trade_timestamp, action, logged_at,
                          existing_json, incoming_json
                     FROM dataset_revisions WHERE import_id=?
                    ORDER BY id""",
                (import_id,),
            )
        ]
        for item in revisions:
            item["existing"] = json.loads(item.pop("existing_json"))
            item["incoming"] = json.loads(item.pop("incoming_json"))
        unmapped = [
            dict(row) for row in research.query_all(
                """SELECT source_symbol, rows, last_file FROM dataset_unmapped_symbols
                    WHERE import_id=? ORDER BY source_symbol""",
                (import_id,),
            )
        ]
        return {
            "generated_at": utc_now_iso(),
            "database": str(Path(database).resolve()),
            "import_id": import_id,
            "status": import_row["status"],
            "authorization_note": import_row["authorization_note"],
            "filters": import_row["filters_json"],
            "descriptor": import_row["descriptor_json"],
            "summary": import_row["summary_json"] or {},
            "symbols": symbols,
            "files": files,
            "revisions": revisions,
            "unmapped_symbols": unmapped,
            "holdout_from": HOLDOUT_FROM.isoformat(),
        }


def export_research_report(
    database: Path | str,
    output_path: Path | str,
    import_id: Optional[str] = None,
) -> dict[str, Any]:
    report = build_research_report(database, import_id)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return report
