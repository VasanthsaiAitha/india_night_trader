"""SQLite persistence for Breaking News Intelligence.

The news journal is an isolated research store. It never stores broker
credentials, account identifiers, tokens, order data or execution journals.
Events are idempotent by stable event id; content revisions append a correction
snapshot so point-in-time queries can reconstruct what was known at ``as_of``.
Duplicates are retained for provenance and excluded from primary aggregates.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from backend.core.paths import ROOT
from backend.news.text import canonical_json_sha256, iso_utc, parse_stored_utc
from backend.persistence.news_schema import SCHEMA, SCHEMA_VERSION

UTC = timezone.utc
DEFAULT_NEWS_DB = ROOT / "output" / "news" / "news.sqlite3"

EVENT_COLUMNS: tuple[str, ...] = (
    "event_id", "provider_id", "source_name", "source_url", "external_id", "url", "title",
    "summary", "published_at", "published_at_raw", "published_at_inferred", "published_at_clamped",
    "first_observed_at", "last_observed_at", "last_updated_at", "content_hash", "url_key",
    "title_key", "duplicate_of", "is_duplicate", "duplicate_reason", "scope", "category",
    "sentiment", "sentiment_score", "materiality", "relevance", "heuristic_confidence",
    "review_required", "primary_symbol", "sectors_json", "classification_json", "score_json",
    "explanations_json", "source_meta_json", "ai_json", "fetched_via", "created_at", "updated_at",
)

SNAPSHOT_FIELDS: tuple[str, ...] = (
    "title", "summary", "url", "source_name", "published_at", "published_at_raw",
    "published_at_inferred", "published_at_clamped", "scope", "category", "sentiment",
    "sentiment_score", "materiality", "relevance", "heuristic_confidence", "review_required",
    "primary_symbol", "sectors", "classification", "score", "explanations", "ai", "matches",
    "is_duplicate", "duplicate_of", "duplicate_reason",
)

_JSON_COLUMNS = {
    "sectors_json": "sectors",
    "classification_json": "classification",
    "score_json": "score",
    "explanations_json": "explanations",
    "source_meta_json": "source_meta",
}


def _dumps(value, default=None) -> str:
    return json.dumps(value if value is not None else default, sort_keys=True, ensure_ascii=False, default=str)


def _loads(value, default):
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _sha(value: Any) -> str:
    if isinstance(value, str):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
    return canonical_json_sha256(value)


def _bool(value) -> bool:
    return bool(value)


def _normalize_matches(matches: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in matches or []:
        if not isinstance(item, Mapping):
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        normalized.append({
            "symbol": symbol,
            "confidence": round(float(item.get("confidence") or 0.0), 4),
            "match_type": str(item.get("match_type") or "unknown"),
            "matched_text": str(item.get("matched_text") or ""),
            "review_required": bool(item.get("review_required")),
            "explanation": dict(item.get("explanation") or {}) if isinstance(item.get("explanation"), Mapping) else {},
        })
    return normalized


class NewsJournal:
    """Isolated SQLite store for news events, matches, provider state and imports."""

    def __init__(self, path=DEFAULT_NEWS_DB):
        self.path = Path(path)
        self._initialized = False
        self._init_lock = threading.Lock()

    # ----------------------------------------------------------- schema
    @contextmanager
    def connect(self, *, read_only: bool = False):
        if read_only:
            connection = sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10
            )
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            if not read_only and not self._initialized:
                with self._init_lock:
                    if not self._initialized:
                        self.ensure_schema(connection)
                        self._initialized = True
            yield connection
            if not read_only:
                connection.commit()
        except Exception:
            if not read_only:
                connection.rollback()
            raise
        finally:
            connection.close()

    def ensure_schema(self, connection=None) -> None:
        if connection is None:
            with self.connect() as db:
                return
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS news_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        existing = connection.execute(
            "SELECT value FROM news_meta WHERE key = 'schema_version'"
        ).fetchone()
        if existing is not None:
            try:
                version = int(existing["value"])
            except (TypeError, ValueError):
                raise RuntimeError("News database schema version is invalid.") from None
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"News database schema version {version} is newer than supported version {SCHEMA_VERSION}."
                )
        for statement in SCHEMA.split(";"):
            if statement.strip():
                connection.execute(statement)
        connection.execute(
            "INSERT INTO news_meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )
        connection.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
        connection.commit()

    def schema_version(self) -> int:
        with self.connect() as db:
            row = db.execute("SELECT value FROM news_meta WHERE key = 'schema_version'").fetchone()
            return int(row["value"]) if row else SCHEMA_VERSION

    # ----------------------------------------------------------- helpers
    @staticmethod
    def _build_event_row(
        payload: Mapping[str, Any],
        *,
        created_at: str,
        updated_at: str,
        last_observed_at: str,
        last_updated_at: str,
        first_observed_at: str,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "event_id": str(payload["event_id"]),
            "provider_id": str(payload.get("provider_id") or "unknown"),
            "source_name": str(payload.get("source_name") or ""),
            "source_url": str(payload.get("source_url") or ""),
            "external_id": str(payload.get("external_id") or ""),
            "url": str(payload.get("url") or ""),
            "title": str(payload.get("title") or ""),
            "summary": str(payload.get("summary") or ""),
            "published_at": str(payload["published_at"]),
            "published_at_raw": str(payload.get("published_at_raw") or ""),
            "published_at_inferred": int(bool(payload.get("published_at_inferred"))),
            "published_at_clamped": int(bool(payload.get("published_at_clamped"))),
            "first_observed_at": first_observed_at,
            "last_observed_at": last_observed_at,
            "last_updated_at": last_updated_at,
            "content_hash": str(payload.get("content_hash") or ""),
            "url_key": str(payload.get("url_key") or ""),
            "title_key": str(payload.get("title_key") or ""),
            "duplicate_of": payload.get("duplicate_of") or None,
            "is_duplicate": int(bool(payload.get("is_duplicate"))),
            "duplicate_reason": payload.get("duplicate_reason") or None,
            "scope": str(payload.get("scope") or "market"),
            "category": str(payload.get("category") or "general"),
            "sentiment": str(payload.get("sentiment") or "neutral"),
            "sentiment_score": float(payload.get("sentiment_score") or 0.0),
            "materiality": float(payload.get("materiality") or 0.0),
            "relevance": float(payload.get("relevance") or 0.0),
            "heuristic_confidence": float(payload.get("heuristic_confidence") or 0.0),
            "review_required": int(bool(payload.get("review_required"))),
            "primary_symbol": payload.get("primary_symbol") or None,
            "sectors_json": _dumps(payload.get("sectors") or [], []),
            "classification_json": _dumps(payload.get("classification") or {}, {}),
            "score_json": _dumps(payload.get("score") or {}, {}),
            "explanations_json": _dumps(payload.get("explanations") or {}, {}),
            "source_meta_json": _dumps(payload.get("source_meta") or {}, {}),
            "ai_json": None if payload.get("ai") is None else _dumps(payload.get("ai"), {}),
            "fetched_via": str(payload.get("fetched_via") or "provider"),
            "created_at": created_at,
            "updated_at": updated_at,
        }
        return row

    @staticmethod
    def _row_to_event(row, matches: list[dict[str, Any]]) -> dict[str, Any]:
        event = {
            "event_id": row["event_id"],
            "provider_id": row["provider_id"],
            "source_name": row["source_name"],
            "source_url": row["source_url"],
            "external_id": row["external_id"],
            "url": row["url"],
            "title": row["title"],
            "summary": row["summary"],
            "published_at": row["published_at"],
            "published_at_raw": row["published_at_raw"],
            "published_at_inferred": _bool(row["published_at_inferred"]),
            "published_at_clamped": _bool(row["published_at_clamped"]),
            "first_observed_at": row["first_observed_at"],
            "last_observed_at": row["last_observed_at"],
            "last_updated_at": row["last_updated_at"],
            "content_hash": row["content_hash"],
            "url_key": row["url_key"],
            "title_key": row["title_key"],
            "duplicate_of": row["duplicate_of"],
            "is_duplicate": _bool(row["is_duplicate"]),
            "duplicate_reason": row["duplicate_reason"],
            "scope": row["scope"],
            "category": row["category"],
            "sentiment": row["sentiment"],
            "sentiment_score": float(row["sentiment_score"] or 0.0),
            "materiality": float(row["materiality"] or 0.0),
            "relevance": float(row["relevance"] or 0.0),
            "heuristic_confidence": float(row["heuristic_confidence"] or 0.0),
            "review_required": _bool(row["review_required"]),
            "primary_symbol": row["primary_symbol"],
            "sectors": _loads(row["sectors_json"], []),
            "classification": _loads(row["classification_json"], {}),
            "score": _loads(row["score_json"], {}),
            "explanations": _loads(row["explanations_json"], {}),
            "source_meta": _loads(row["source_meta_json"], {}),
            "ai": _loads(row["ai_json"], None) if row["ai_json"] is not None else None,
            "fetched_via": row["fetched_via"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "matches": matches,
        }
        return event

    @staticmethod
    def _snapshot_from_row(row, matches: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "title": row["title"],
            "summary": row["summary"],
            "url": row["url"],
            "source_name": row["source_name"],
            "published_at": row["published_at"],
            "published_at_raw": row["published_at_raw"],
            "published_at_inferred": _bool(row["published_at_inferred"]),
            "published_at_clamped": _bool(row["published_at_clamped"]),
            "scope": row["scope"],
            "category": row["category"],
            "sentiment": row["sentiment"],
            "sentiment_score": float(row["sentiment_score"] or 0.0),
            "materiality": float(row["materiality"] or 0.0),
            "relevance": float(row["relevance"] or 0.0),
            "heuristic_confidence": float(row["heuristic_confidence"] or 0.0),
            "review_required": _bool(row["review_required"]),
            "primary_symbol": row["primary_symbol"],
            "sectors": _loads(row["sectors_json"], []),
            "classification": _loads(row["classification_json"], {}),
            "score": _loads(row["score_json"], {}),
            "explanations": _loads(row["explanations_json"], {}),
            "ai": _loads(row["ai_json"], None) if row["ai_json"] is not None else None,
            "matches": matches,
            "is_duplicate": _bool(row["is_duplicate"]),
            "duplicate_of": row["duplicate_of"],
            "duplicate_reason": row["duplicate_reason"],
        }

    @staticmethod
    def _snapshot_from_payload(payload: Mapping[str, Any], matches: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "title": str(payload.get("title") or ""),
            "summary": str(payload.get("summary") or ""),
            "url": str(payload.get("url") or ""),
            "source_name": str(payload.get("source_name") or ""),
            "published_at": str(payload.get("published_at") or ""),
            "published_at_raw": str(payload.get("published_at_raw") or ""),
            "published_at_inferred": bool(payload.get("published_at_inferred")),
            "published_at_clamped": bool(payload.get("published_at_clamped")),
            "scope": str(payload.get("scope") or "market"),
            "category": str(payload.get("category") or "general"),
            "sentiment": str(payload.get("sentiment") or "neutral"),
            "sentiment_score": round(float(payload.get("sentiment_score") or 0.0), 6),
            "materiality": round(float(payload.get("materiality") or 0.0), 6),
            "relevance": round(float(payload.get("relevance") or 0.0), 6),
            "heuristic_confidence": round(float(payload.get("heuristic_confidence") or 0.0), 6),
            "review_required": bool(payload.get("review_required")),
            "primary_symbol": payload.get("primary_symbol") or None,
            "sectors": list(payload.get("sectors") or []),
            "classification": dict(payload.get("classification") or {}),
            "score": dict(payload.get("score") or {}),
            "explanations": dict(payload.get("explanations") or {}),
            "ai": payload.get("ai"),
            "matches": matches,
            "is_duplicate": bool(payload.get("is_duplicate")),
            "duplicate_of": payload.get("duplicate_of") or None,
            "duplicate_reason": payload.get("duplicate_reason") or None,
        }

    @staticmethod
    def _matches_for(db, event_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        ids = [str(event_id) for event_id in event_ids]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = db.execute(
            f"""SELECT event_id, symbol, confidence, match_type, matched_text,
                       review_required, explanation_json
                FROM news_symbol_matches
                WHERE event_id IN ({placeholders})
                ORDER BY event_id ASC, confidence DESC, symbol ASC""",
            ids,
        ).fetchall()
        result: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            result.setdefault(row["event_id"], []).append({
                "symbol": row["symbol"],
                "confidence": float(row["confidence"] or 0.0),
                "match_type": row["match_type"],
                "matched_text": row["matched_text"],
                "review_required": _bool(row["review_required"]),
                "explanation": _loads(row["explanation_json"], {}),
            })
        return result

    @staticmethod
    def _insert_matches(db, event_id: str, matches: list[dict[str, Any]]) -> None:
        if not matches:
            return
        db.executemany(
            """INSERT OR REPLACE INTO news_symbol_matches
               (event_id, symbol, confidence, match_type, matched_text, review_required, explanation_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    event_id,
                    match["symbol"],
                    float(match["confidence"]),
                    match["match_type"],
                    match["matched_text"],
                    int(bool(match["review_required"])),
                    _dumps(match.get("explanation") or {}, {}),
                )
                for match in matches
            ],
        )

    # ----------------------------------------------------------- event writes
    def save_event(
        self,
        payload: Mapping[str, Any],
        matches: Iterable[Mapping[str, Any]] | None = None,
        *,
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        event_id = str(payload["event_id"])
        normalized_matches = _normalize_matches(matches)
        observed = str(observed_at or payload.get("first_observed_at") or iso_utc(datetime.now(UTC)))
        with self.connect() as db:
            existing = db.execute(
                "SELECT * FROM news_events WHERE event_id = ?", (event_id,)
            ).fetchone()
            if existing is None:
                created = observed
                row = self._build_event_row(
                    payload,
                    created_at=created,
                    updated_at=observed,
                    last_observed_at=observed,
                    last_updated_at=observed,
                    first_observed_at=str(payload.get("first_observed_at") or observed),
                )
                columns = ", ".join(EVENT_COLUMNS)
                placeholders = ", ".join("?" for _ in EVENT_COLUMNS)
                db.execute(
                    f"INSERT INTO news_events ({columns}) VALUES ({placeholders})",
                    [row[column] for column in EVENT_COLUMNS],
                )
                self._insert_matches(db, event_id, normalized_matches)
                return {
                    "action": "inserted",
                    "event_id": event_id,
                    "is_duplicate": bool(row["is_duplicate"]),
                    "duplicate_of": row["duplicate_of"],
                    "corrected": False,
                }

            existing_matches = self._matches_for(db, [event_id]).get(event_id, [])
            new_hash = str(payload.get("content_hash") or "")
            if existing["content_hash"] == new_hash:
                db.execute(
                    "UPDATE news_events SET last_observed_at = ?, updated_at = ? WHERE event_id = ?",
                    (observed, observed, event_id),
                )
                return {
                    "action": "unchanged",
                    "event_id": event_id,
                    "is_duplicate": bool(existing["is_duplicate"]),
                    "duplicate_of": existing["duplicate_of"],
                    "corrected": False,
                }

            before = self._snapshot_from_row(existing, existing_matches)
            after = self._snapshot_from_payload(payload, normalized_matches)
            changed_fields = [
                field for field in SNAPSHOT_FIELDS
                if before.get(field) != after.get(field)
            ]
            row = self._build_event_row(
                payload,
                created_at=existing["created_at"],
                updated_at=observed,
                last_observed_at=observed,
                last_updated_at=observed,
                first_observed_at=existing["first_observed_at"],
            )
            update_columns = [column for column in EVENT_COLUMNS if column not in ("event_id", "created_at")]
            assignments = ", ".join(f"{column} = ?" for column in update_columns)
            db.execute(
                f"UPDATE news_events SET {assignments} WHERE event_id = ?",
                [row[column] for column in update_columns] + [event_id],
            )
            db.execute("DELETE FROM news_symbol_matches WHERE event_id = ?", (event_id,))
            self._insert_matches(db, event_id, normalized_matches)
            previous_hash = str(existing["content_hash"])
            correction_id = "nc_" + _sha({
                "event_id": event_id,
                "observed_at": observed,
                "previous_hash": previous_hash,
                "new_hash": new_hash,
            })[:24]
            changes = {
                "changed_fields": changed_fields,
                "before": before,
                "after": after,
            }
            db.execute(
                """INSERT OR REPLACE INTO news_corrections
                   (correction_id, event_id, observed_at, previous_hash, new_hash, changes_json, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    correction_id, event_id, observed, previous_hash, new_hash,
                    _dumps(changes, {}), str(payload.get("fetched_via") or "provider"),
                ),
            )
            return {
                "action": "updated",
                "event_id": event_id,
                "is_duplicate": bool(row["is_duplicate"]),
                "duplicate_of": row["duplicate_of"],
                "corrected": True,
                "correction_id": correction_id,
                "changed_fields": changed_fields,
                "previous_hash": previous_hash,
                "new_hash": new_hash,
            }

    # ----------------------------------------------------------- dedupe lookups
    def find_duplicate_candidates(
        self,
        title_key: str,
        url_key: str,
        *,
        exclude_event_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if title_key:
            clauses.append("title_key = ?")
            params.append(title_key)
        if url_key:
            clauses.append("url_key = ?")
            params.append(url_key)
        if not clauses:
            return []
        sql = (
            "SELECT event_id, title, title_key, url_key, first_observed_at, published_at "
            "FROM news_events WHERE is_duplicate = 0 AND (" + " OR ".join(clauses) + ")"
        )
        if exclude_event_id:
            sql += " AND event_id != ?"
            params.append(exclude_event_id)
        sql += " ORDER BY first_observed_at ASC, event_id ASC LIMIT ?"
        params.append(max(1, min(int(limit), 50)))
        with self.connect() as db:
            rows = db.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def recent_primary_events(self, *, since: str, limit: int = 1000) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT event_id, title, summary, category, primary_symbol, provider_id, first_observed_at, published_at
                   FROM news_events
                   WHERE is_duplicate = 0 AND (published_at >= ? OR first_observed_at >= ?)
                   ORDER BY first_observed_at DESC, event_id ASC LIMIT ?""",
                (since, since, max(1, min(int(limit), 5000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def event_for_source(self, provider_id: str, external_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_events WHERE provider_id = ? AND external_id = ? "
                "ORDER BY first_observed_at ASC LIMIT 1",
                (provider_id, external_id),
            ).fetchone()
            if row is None:
                return None
            matches = self._matches_for(db, [row["event_id"]]).get(row["event_id"], [])
            return self._row_to_event(row, matches)

    # ----------------------------------------------------------- reads
    def get_event(
        self,
        event_id: str,
        *,
        include_duplicates: bool = True,
        include_corrections: bool = True,
    ) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM news_events WHERE event_id = ?", (event_id,)).fetchone()
            if row is None:
                return None
            matches = self._matches_for(db, [event_id]).get(event_id, [])
            event = self._row_to_event(row, matches)
            if include_duplicates:
                group_id = row["duplicate_of"] or event_id
                duplicate_rows = db.execute(
                    """SELECT event_id, provider_id, source_name, url, title, published_at,
                              first_observed_at, duplicate_reason
                       FROM news_events
                       WHERE (event_id = ? OR duplicate_of = ?) AND event_id != ?
                       ORDER BY first_observed_at ASC, event_id ASC""",
                    (group_id, group_id, event_id),
                ).fetchall()
                event["duplicates"] = [dict(item) for item in duplicate_rows]
            if include_corrections:
                corrections = db.execute(
                    """SELECT correction_id, observed_at, previous_hash, new_hash, changes_json, source
                       FROM news_corrections WHERE event_id = ?
                       ORDER BY observed_at ASC, correction_id ASC""",
                    (event_id,),
                ).fetchall()
                event["corrections"] = [
                    {
                        "correction_id": item["correction_id"],
                        "observed_at": item["observed_at"],
                        "previous_hash": item["previous_hash"],
                        "new_hash": item["new_hash"],
                        "source": item["source"],
                        "changes": _loads(item["changes_json"], {}),
                    }
                    for item in corrections
                ]
        return event

    def query_events(
        self,
        *,
        symbol: str | None = None,
        category: str | None = None,
        sentiment: str | None = None,
        provider_id: str | None = None,
        scope: str | None = None,
        include_duplicates: bool = False,
        since: str | None = None,
        until: str | None = None,
        as_of: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        where: list[str] = []
        params: list[Any] = []
        if not include_duplicates:
            where.append("e.is_duplicate = 0")
        if symbol:
            where.append(
                "EXISTS (SELECT 1 FROM news_symbol_matches m WHERE m.event_id = e.event_id AND m.symbol = ?)"
            )
            params.append(symbol)
        if category:
            where.append("e.category = ?")
            params.append(category)
        if sentiment:
            where.append("e.sentiment = ?")
            params.append(sentiment)
        if provider_id:
            where.append("e.provider_id = ?")
            params.append(provider_id)
        if scope:
            where.append("e.scope = ?")
            params.append(scope)
        if since:
            where.append("e.published_at >= ?")
            params.append(since)
        if until:
            where.append("e.published_at <= ?")
            params.append(until)
        if as_of:
            where.append("e.published_at <= ? AND e.first_observed_at <= ?")
            params.extend([as_of, as_of])
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        bounded_limit = max(1, min(int(limit), 1000))
        bounded_offset = max(0, int(offset))
        with self.connect() as db:
            total = db.execute(
                f"SELECT COUNT(*) AS count FROM news_events e{clause}", params
            ).fetchone()["count"]
            rows = db.execute(
                f"""SELECT e.* FROM news_events e{clause}
                    ORDER BY e.published_at DESC, e.first_observed_at DESC, e.event_id ASC
                    LIMIT ? OFFSET ?""",
                params + [bounded_limit, bounded_offset],
            ).fetchall()
            matches = self._matches_for(db, [row["event_id"] for row in rows])
            events = [self._row_to_event(row, matches.get(row["event_id"], [])) for row in rows]
        return {
            "events": events,
            "total": int(total or 0),
            "limit": bounded_limit,
            "offset": bounded_offset,
        }

    def research_events(
        self,
        *,
        as_of: str,
        include_duplicates: bool = False,
        limit: int = 20_000,
    ) -> list[dict[str, Any]]:
        """Return events first observed by ``as_of`` with later corrections attached.

        Publication time, category and symbol matches can all be revised by a
        correction. To avoid leaking those later revisions into visibility or
        filtering decisions, this query only filters on immutable
        ``first_observed_at`` and lets the research layer reconstruct and filter
        each event at ``as_of``.
        """
        # Duplicate status can change through a later correction, so it is
        # filtered by the research layer after reconstruction at ``as_of``.
        where = ["e.first_observed_at <= ?"]
        params: list[Any] = [as_of]
        effective = "(CASE WHEN e.published_at > e.first_observed_at THEN e.published_at ELSE e.first_observed_at END)"
        bounded_limit = max(1, min(int(limit), 50_000))
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT e.* FROM news_events e
                    WHERE {' AND '.join(where)}
                    ORDER BY {effective} DESC, e.event_id ASC
                    LIMIT ?""",
                params + [bounded_limit],
            ).fetchall()
            event_ids = [row["event_id"] for row in rows]
            matches = self._matches_for(db, event_ids)
            # Legacy provider rows recorded the refresh start. Use the run
            # completion as a conservative availability bound when it is known.
            legacy_cutoffs = {
                row["started_at"]: row["finished_at"]
                for row in db.execute(
                    "SELECT started_at, finished_at FROM news_ingest_runs "
                    "WHERE started_at <= ? AND finished_at > ?",
                    (as_of, as_of),
                )
            }
            future_corrections: dict[str, list[dict[str, Any]]] = {}
            if event_ids:
                placeholders = ",".join("?" for _ in event_ids)
                correction_rows = db.execute(
                    f"""SELECT event_id, correction_id, observed_at, changes_json
                        FROM news_corrections
                        WHERE event_id IN ({placeholders}) AND (
                            observed_at > ? OR observed_at IN (
                                SELECT started_at FROM news_ingest_runs WHERE started_at <= ? AND finished_at > ?
                            )
                        )
                        ORDER BY observed_at ASC, correction_id ASC""",
                    event_ids + [as_of, as_of, as_of],
                ).fetchall()
                for item in correction_rows:
                    future_corrections.setdefault(item["event_id"], []).append({
                        "correction_id": item["correction_id"],
                        "observed_at": legacy_cutoffs.get(item["observed_at"], item["observed_at"]),
                        "changes": _loads(item["changes_json"], {}),
                    })
            events: list[dict[str, Any]] = []
            for row in rows:
                event = self._row_to_event(row, matches.get(row["event_id"], []))
                if event["fetched_via"] == "provider" and row["first_observed_at"] in legacy_cutoffs:
                    continue
                event["future_corrections"] = future_corrections.get(row["event_id"], [])
                events.append(event)
        return events

    def summary_candidates(
        self,
        *,
        as_of: str,
        window_start: str,
        include_duplicates: bool = False,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """Current-truth primary events visible at ``as_of`` within a window."""
        where = ["e.published_at <= ?", "e.first_observed_at <= ?"]
        params: list[Any] = [as_of, as_of]
        if not include_duplicates:
            where.append("e.is_duplicate = 0")
        effective = "(CASE WHEN e.published_at > e.first_observed_at THEN e.published_at ELSE e.first_observed_at END)"
        where.append(f"{effective} >= ?")
        params.append(window_start)
        bounded_limit = max(1, min(int(limit), 50_000))
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT e.* FROM news_events e
                    WHERE {' AND '.join(where)}
                    ORDER BY {effective} DESC, e.event_id ASC
                    LIMIT ?""",
                params + [bounded_limit],
            ).fetchall()
            matches = self._matches_for(db, [row["event_id"] for row in rows])
            return [
                self._row_to_event(row, matches.get(row["event_id"], []))
                for row in rows
            ]

    def counts(self, *, now_iso: str | None = None) -> dict[str, int]:
        with self.connect() as db:
            total = db.execute("SELECT COUNT(*) AS c FROM news_events").fetchone()["c"]
            primary = db.execute(
                "SELECT COUNT(*) AS c FROM news_events WHERE is_duplicate = 0"
            ).fetchone()["c"]
            duplicates = db.execute(
                "SELECT COUNT(*) AS c FROM news_events WHERE is_duplicate = 1"
            ).fetchone()["c"]
            matched_primary = db.execute(
                """SELECT COUNT(*) AS c FROM news_events e
                   WHERE e.is_duplicate = 0
                     AND EXISTS (SELECT 1 FROM news_symbol_matches m WHERE m.event_id = e.event_id)"""
            ).fetchone()["c"]
            symbols = db.execute(
                """SELECT COUNT(DISTINCT m.symbol) AS c
                   FROM news_symbol_matches m
                   JOIN news_events e ON e.event_id = m.event_id
                   WHERE e.is_duplicate = 0"""
            ).fetchone()["c"]
            events_24h = 0
            if now_iso:
                try:
                    reference = parse_stored_utc(now_iso)
                    since = iso_utc(reference - timedelta(hours=24))
                    events_24h = db.execute(
                        """SELECT COUNT(*) AS c FROM news_events
                           WHERE is_duplicate = 0 AND published_at >= ? AND published_at <= ?""",
                        (since, now_iso),
                    ).fetchone()["c"]
                except ValueError:
                    events_24h = 0
        return {
            "events": int(total or 0),
            "primary_events": int(primary or 0),
            "duplicate_events": int(duplicates or 0),
            "matched_primary_events": int(matched_primary or 0),
            "symbols_matched": int(symbols or 0),
            "primary_events_24h": int(events_24h or 0),
        }

    def prune_events(self, *, cutoff_iso: str) -> int:
        with self.connect() as db:
            cursor = db.execute(
                """DELETE FROM news_events AS event WHERE first_observed_at < ?
                   AND NOT EXISTS (
                       SELECT 1 FROM news_events AS member
                       WHERE member.duplicate_of = event.event_id AND member.first_observed_at >= ?
                   )""", (cutoff_iso, cutoff_iso)
            )
            return int(cursor.rowcount or 0)

    # ----------------------------------------------------------- provider state
    def provider_state(self, provider_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_providers WHERE provider_id = ?", (provider_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def provider_states(self) -> dict[str, dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM news_providers").fetchall()
        return {row["provider_id"]: dict(row) for row in rows}

    def record_provider_success(
        self,
        provider_id: str,
        *,
        at: str,
        http_status: int,
        etag: str | None,
        last_modified: str | None,
        next_allowed_at: str | None,
        item_count: int,
        rejected_count: int,
        truncated_count: int,
        run_id: str | None,
        preserve_cache_headers: bool = False,
    ) -> None:
        with self.connect() as db:
            existing = db.execute(
                "SELECT etag, last_modified FROM news_providers WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
            if preserve_cache_headers and existing is not None:
                final_etag = etag if etag is not None else existing["etag"]
                final_modified = last_modified if last_modified is not None else existing["last_modified"]
            else:
                final_etag = etag
                final_modified = last_modified
            db.execute(
                """INSERT INTO news_providers
                   (provider_id, last_attempt_at, last_success_at, last_error, last_status, etag,
                    last_modified, next_allowed_at, consecutive_failures, last_item_count,
                    last_rejected_count, last_truncated_count, last_run_id, updated_at)
                   VALUES (?, ?, ?, NULL, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                   ON CONFLICT(provider_id) DO UPDATE SET
                       last_attempt_at = excluded.last_attempt_at,
                       last_success_at = excluded.last_success_at,
                       last_error = NULL,
                       last_status = excluded.last_status,
                       etag = excluded.etag,
                       last_modified = excluded.last_modified,
                       next_allowed_at = excluded.next_allowed_at,
                       consecutive_failures = 0,
                       last_item_count = excluded.last_item_count,
                       last_rejected_count = excluded.last_rejected_count,
                       last_truncated_count = excluded.last_truncated_count,
                       last_run_id = excluded.last_run_id,
                       updated_at = excluded.updated_at""",
                (
                    provider_id, at, at, int(http_status), final_etag, final_modified,
                    next_allowed_at, int(item_count), int(rejected_count), int(truncated_count),
                    run_id, at,
                ),
            )

    def record_provider_failure(
        self,
        provider_id: str,
        *,
        at: str,
        status_code: int | None,
        error: str,
        next_allowed_at: str | None,
        run_id: str | None,
    ) -> None:
        with self.connect() as db:
            existing = db.execute(
                "SELECT consecutive_failures FROM news_providers WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
            failures = (int(existing["consecutive_failures"] or 0) if existing is not None else 0) + 1
            db.execute(
                """INSERT INTO news_providers
                   (provider_id, last_attempt_at, last_success_at, last_error, last_status, etag,
                    last_modified, next_allowed_at, consecutive_failures, last_item_count,
                    last_rejected_count, last_truncated_count, last_run_id, updated_at)
                   VALUES (?, ?, NULL, ?, ?, NULL, NULL, ?, ?, 0, 0, 0, ?, ?)
                   ON CONFLICT(provider_id) DO UPDATE SET
                       last_attempt_at = excluded.last_attempt_at,
                       last_error = excluded.last_error,
                       last_status = excluded.last_status,
                       next_allowed_at = excluded.next_allowed_at,
                       consecutive_failures = excluded.consecutive_failures,
                       last_run_id = excluded.last_run_id,
                       updated_at = excluded.updated_at""",
                (
                    provider_id, at, error, status_code, next_allowed_at, failures, run_id, at,
                ),
            )

    # ----------------------------------------------------------- runs/imports
    def record_ingest_run(self, run: Mapping[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_ingest_runs
                   (run_id, started_at, finished_at, trigger, status, providers_json, fetched_count,
                    inserted_count, updated_count, unchanged_count, duplicate_count, rejected_count,
                    error_count, summary_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(run["run_id"]), str(run["started_at"]), str(run["finished_at"]),
                    str(run.get("trigger") or "dashboard"), str(run.get("status") or "ok"),
                    _dumps(run.get("providers") or [], []),
                    int(run.get("fetched_count") or 0), int(run.get("inserted_count") or 0),
                    int(run.get("updated_count") or 0), int(run.get("unchanged_count") or 0),
                    int(run.get("duplicate_count") or 0), int(run.get("rejected_count") or 0),
                    int(run.get("error_count") or 0), _dumps(run.get("summary") or {}, {}),
                ),
            )

    @staticmethod
    def _run_row(row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "trigger": row["trigger"],
            "status": row["status"],
            "providers": _loads(row["providers_json"], []),
            "fetched_count": row["fetched_count"],
            "inserted_count": row["inserted_count"],
            "updated_count": row["updated_count"],
            "unchanged_count": row["unchanged_count"],
            "duplicate_count": row["duplicate_count"],
            "rejected_count": row["rejected_count"],
            "error_count": row["error_count"],
            "summary": _loads(row["summary_json"], {}),
        }

    def latest_ingest_run(self) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_ingest_runs ORDER BY started_at DESC, run_id DESC LIMIT 1"
            ).fetchone()
        return self._run_row(row) if row is not None else None

    def list_ingest_runs(self, *, limit: int = 10) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 100))
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM news_ingest_runs ORDER BY started_at DESC, run_id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [self._run_row(row) for row in rows]

    def record_import(self, record: Mapping[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_imports
                   (import_id, imported_at, source_label, authorization_note, format,
                    content_sha256, submitted_count, accepted_count, duplicate_count,
                    rejected_count, summary_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(record["import_id"]), str(record["imported_at"]),
                    str(record["source_label"]), str(record["authorization_note"]),
                    str(record["format"]), str(record["content_sha256"]),
                    int(record.get("submitted_count") or 0),
                    int(record.get("accepted_count") or 0),
                    int(record.get("duplicate_count") or 0),
                    int(record.get("rejected_count") or 0),
                    _dumps(record.get("summary") or {}, {}),
                ),
            )

    def list_imports(self, *, limit: int = 10) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 100))
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM news_imports ORDER BY imported_at DESC, import_id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [
            {
                "import_id": row["import_id"],
                "imported_at": row["imported_at"],
                "source_label": row["source_label"],
                "authorization_note": row["authorization_note"],
                "format": row["format"],
                "content_sha256": row["content_sha256"],
                "submitted_count": row["submitted_count"],
                "accepted_count": row["accepted_count"],
                "duplicate_count": row["duplicate_count"],
                "rejected_count": row["rejected_count"],
                "summary": _loads(row["summary_json"], {}),
            }
            for row in rows
        ]

    # ----------------------------------------------------------- scheduler
    SCHEDULER_STATE_FIELDS: tuple[str, ...] = (
        "enabled", "paused", "worker_id", "lease_expires_at", "heartbeat_at",
        "last_tick_at", "last_tick_status", "last_tick_duration_ms",
        "last_tick_summary_json", "last_refresh_attempt_at", "last_error",
        "activated_at", "activated_by", "paused_at", "paused_by", "pause_reason",
        "updated_at",
    )

    @staticmethod
    def _scheduler_state_from_row(row) -> dict[str, Any]:
        if row is None:
            return {
                "enabled": False,
                "paused": False,
                "worker_id": None,
                "lease_expires_at": None,
                "heartbeat_at": None,
                "last_tick_at": None,
                "last_tick_status": None,
                "last_tick_duration_ms": 0,
                "last_tick_summary": {},
                "last_refresh_attempt_at": None,
                "last_error": None,
                "activated_at": None,
                "activated_by": None,
                "paused_at": None,
                "paused_by": None,
                "pause_reason": None,
                "updated_at": None,
            }
        return {
            "enabled": _bool(row["enabled"]),
            "paused": _bool(row["paused"]),
            "worker_id": row["worker_id"],
            "lease_expires_at": row["lease_expires_at"],
            "heartbeat_at": row["heartbeat_at"],
            "last_tick_at": row["last_tick_at"],
            "last_tick_status": row["last_tick_status"],
            "last_tick_duration_ms": int(row["last_tick_duration_ms"] or 0),
            "last_tick_summary": _loads(row["last_tick_summary_json"], {}),
            "last_refresh_attempt_at": row["last_refresh_attempt_at"],
            "last_error": row["last_error"],
            "activated_at": row["activated_at"],
            "activated_by": row["activated_by"],
            "paused_at": row["paused_at"],
            "paused_by": row["paused_by"],
            "pause_reason": row["pause_reason"],
            "updated_at": row["updated_at"],
        }

    def scheduler_state(self) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_scheduler_state WHERE singleton = 1"
            ).fetchone()
        return self._scheduler_state_from_row(row)

    def update_scheduler_state(self, *, updated_at: str | None = None, **fields: Any) -> dict[str, Any]:
        allowed = set(self.SCHEDULER_STATE_FIELDS)
        values: dict[str, Any] = {}
        for key, value in fields.items():
            if key == "last_tick_summary":
                key = "last_tick_summary_json"
                value = _dumps(value or {}, {})
            if key not in allowed:
                continue
            if key in ("enabled", "paused"):
                value = int(bool(value))
            elif key == "last_tick_duration_ms":
                value = int(value or 0)
            values[key] = value
        values["updated_at"] = str(updated_at or iso_utc(datetime.now(UTC)))
        columns = list(values)
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_scheduler_state(singleton, updated_at)
                   VALUES (1, ?) ON CONFLICT(singleton) DO NOTHING""",
                (values["updated_at"],),
            )
            assignments = ", ".join(f"{column} = ?" for column in columns)
            db.execute(
                f"UPDATE news_scheduler_state SET {assignments} WHERE singleton = 1",
                [values[column] for column in columns],
            )
            row = db.execute(
                "SELECT * FROM news_scheduler_state WHERE singleton = 1"
            ).fetchone()
        return self._scheduler_state_from_row(row)

    def acquire_scheduler_lease(
        self,
        worker_id: str,
        *,
        now: str,
        lease_expires_at: str,
    ) -> dict[str, Any]:
        """Acquire or renew the single-worker lease atomically."""
        with self.connect() as db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM news_scheduler_state WHERE singleton = 1"
            ).fetchone()
            if row is None or not row["enabled"] or row["paused"]:
                return {
                    "acquired": False,
                    "reason": "paused" if row is not None and row["paused"] else "disabled",
                    "state": self._scheduler_state_from_row(row),
                }
            if row is not None and row["lease_expires_at"] and row["worker_id"] != worker_id:
                active = False
                try:
                    active = parse_stored_utc(row["lease_expires_at"]) > parse_stored_utc(now)
                except (TypeError, ValueError):
                    active = False
                if active:
                    return {"acquired": False, "state": self._scheduler_state_from_row(row)}
            db.execute(
                """INSERT INTO news_scheduler_state
                   (singleton, worker_id, lease_expires_at, heartbeat_at, updated_at)
                   VALUES (1, ?, ?, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                       worker_id = excluded.worker_id,
                       lease_expires_at = excluded.lease_expires_at,
                       heartbeat_at = excluded.heartbeat_at,
                       updated_at = excluded.updated_at""",
                (str(worker_id), str(lease_expires_at), str(now), str(now)),
            )
            updated = db.execute(
                "SELECT * FROM news_scheduler_state WHERE singleton = 1"
            ).fetchone()
        return {"acquired": True, "state": self._scheduler_state_from_row(updated)}

    def renew_scheduler_lease(self, worker_id: str, *, now: str, expires_at: str) -> bool:
        with self.connect() as db:
            updated = db.execute(
                """UPDATE news_scheduler_state
                   SET lease_expires_at = ?, heartbeat_at = ?
                   WHERE singleton = 1 AND worker_id = ? AND lease_expires_at > ?""",
                (expires_at, now, worker_id, now),
            )
            return updated.rowcount == 1

    def release_scheduler_lease(self, worker_id: str, *, released_at: str) -> None:
        with self.connect() as db:
            db.execute(
                """UPDATE news_scheduler_state
                   SET worker_id = NULL, lease_expires_at = NULL, heartbeat_at = ?, updated_at = ?
                   WHERE singleton = 1 AND worker_id = ?""",
                (str(released_at), str(released_at), str(worker_id)),
            )

    def scheduler_settings(self) -> dict[str, Any]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT key, value_json FROM news_scheduler_settings ORDER BY key ASC"
            ).fetchall()
        return {row["key"]: _loads(row["value_json"], None) for row in rows}

    def save_scheduler_settings(self, settings: Mapping[str, Any], *, updated_at: str) -> None:
        with self.connect() as db:
            for key, value in settings.items():
                db.execute(
                    """INSERT INTO news_scheduler_settings(key, value_json, updated_at)
                       VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET
                           value_json = excluded.value_json,
                           updated_at = excluded.updated_at""",
                    (str(key), _dumps(value, None), str(updated_at)),
                )

    @staticmethod
    def _scheduler_run_row(row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "task_type": row["task_type"],
            "trigger": row["trigger"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "status": row["status"],
            "summary": _loads(row["summary_json"], {}),
            "error": row["error"],
        }

    def scheduler_run_exists(self, run_id: str) -> bool:
        with self.connect() as db:
            row = db.execute(
                "SELECT 1 FROM news_scheduler_runs WHERE run_id = ?", (str(run_id),)
            ).fetchone()
        return row is not None

    def start_scheduler_run(
        self,
        *,
        run_id: str,
        task_type: str,
        trigger: str,
        started_at: str,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_scheduler_runs
                   (run_id, task_type, trigger, started_at, status, summary_json)
                   VALUES (?, ?, ?, ?, 'running', '{}')""",
                (str(run_id), str(task_type), str(trigger), str(started_at)),
            )

    def finish_scheduler_run(
        self,
        run_id: str,
        *,
        finished_at: str,
        status: str,
        summary: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """UPDATE news_scheduler_runs
                   SET finished_at = ?, status = ?, summary_json = ?, error = ?
                   WHERE run_id = ?""",
                (
                    str(finished_at), str(status), _dumps(summary or {}, {}),
                    error, str(run_id),
                ),
            )

    def list_scheduler_runs(
        self,
        *,
        task_type: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 100))
        where = " WHERE task_type = ?" if task_type else ""
        params: list[Any] = [str(task_type)] if task_type else []
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT * FROM news_scheduler_runs{where}
                    ORDER BY started_at DESC, run_id DESC LIMIT ?""",
                params + [bounded],
            ).fetchall()
        return [self._scheduler_run_row(row) for row in rows]

    def latest_scheduler_run(self, task_type: str) -> dict[str, Any] | None:
        runs = self.list_scheduler_runs(task_type=task_type, limit=1)
        return runs[0] if runs else None

    def abandon_stale_scheduler_runs(self, *, cutoff_iso: str, finished_at: str) -> int:
        with self.connect() as db:
            cursor = db.execute(
                """UPDATE news_scheduler_runs
                   SET finished_at = ?, status = 'abandoned',
                       error = 'Worker lease was lost before the task completed.'
                   WHERE finished_at IS NULL AND started_at < ?""",
                (str(finished_at), str(cutoff_iso)),
            )
            return int(cursor.rowcount or 0)

    def prune_scheduler_runs(self, *, cutoff_iso: str) -> int:
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM news_scheduler_runs WHERE started_at < ? AND status != 'running'",
                (cutoff_iso,),
            )
            return int(cursor.rowcount or 0)

    # ----------------------------------------------------------- permissions
    def sync_provider_permissions(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        updated_at: str,
    ) -> int:
        count = 0
        with self.connect() as db:
            for record in records:
                db.execute(
                    """INSERT INTO news_provider_permissions
                       (provider_id, name, status, automated_collection, scheduled_archival,
                        live_collection_allowed, terms_url, evidence_url, checked_at, notes,
                        next_action, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(provider_id) DO UPDATE SET
                           name = excluded.name,
                           status = excluded.status,
                           automated_collection = excluded.automated_collection,
                           scheduled_archival = excluded.scheduled_archival,
                           live_collection_allowed = excluded.live_collection_allowed,
                           terms_url = excluded.terms_url,
                           evidence_url = excluded.evidence_url,
                           checked_at = excluded.checked_at,
                           notes = excluded.notes,
                           next_action = excluded.next_action,
                           updated_at = excluded.updated_at""",
                    (
                        str(record["provider_id"]), str(record.get("name") or ""),
                        str(record.get("status") or "unverified"),
                        str(record.get("automated_collection") or "unverified"),
                        str(record.get("scheduled_archival") or "unverified"),
                        int(bool(record.get("live_collection_allowed"))),
                        str(record.get("terms_url") or ""),
                        str(record.get("evidence_url") or ""),
                        str(record.get("checked_at") or ""),
                        str(record.get("notes") or ""),
                        str(record.get("next_action") or ""),
                        str(updated_at),
                    ),
                )
                count += 1
        return count

    def list_provider_permissions(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM news_provider_permissions ORDER BY provider_id ASC"
            ).fetchall()
        return [
            {
                "provider_id": row["provider_id"],
                "name": row["name"],
                "status": row["status"],
                "automated_collection": row["automated_collection"],
                "scheduled_archival": row["scheduled_archival"],
                "live_collection_allowed": _bool(row["live_collection_allowed"]),
                "terms_url": row["terms_url"],
                "evidence_url": row["evidence_url"],
                "checked_at": row["checked_at"],
                "notes": row["notes"],
                "next_action": row["next_action"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    # ----------------------------------------------------------- alerts
    def alert_preferences(self) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT preferences_json FROM news_alert_preferences WHERE singleton = 1"
            ).fetchone()
        if row is None:
            return None
        return _loads(row["preferences_json"], {})

    def save_alert_preferences(self, preferences: Mapping[str, Any], *, updated_at: str) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_alert_preferences(singleton, preferences_json, updated_at)
                   VALUES (1, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                       preferences_json = excluded.preferences_json,
                       updated_at = excluded.updated_at""",
                (_dumps(dict(preferences), {}), str(updated_at)),
            )

    @staticmethod
    def _alert_row(row) -> dict[str, Any]:
        return {
            "alert_id": row["alert_id"],
            "dedupe_key": row["dedupe_key"],
            "alert_type": row["alert_type"],
            "severity": row["severity"],
            "status": row["status"],
            "symbol": row["symbol"],
            "event_id": row["event_id"],
            "title": row["title"],
            "message": row["message"],
            "source_name": row["source_name"],
            "source_url": row["source_url"],
            "evidence": _loads(row["evidence_json"], {}),
            "created_at": row["created_at"],
            "first_seen_at": row["first_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "updated_at": row["updated_at"],
            "acknowledged_at": row["acknowledged_at"],
            "dismissed_at": row["dismissed_at"],
            "occurrence_count": int(row["occurrence_count"] or 1),
        }

    def upsert_alert(self, draft: Mapping[str, Any], *, now: str) -> dict[str, Any]:
        """Insert a new alert or suppress a duplicate by dedupe_key."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM news_alerts WHERE dedupe_key = ?",
                (str(draft["dedupe_key"]),),
            ).fetchone()
            if existing is None:
                alert_id = str(draft.get("alert_id") or f"na_{_sha(str(draft['dedupe_key']))[:20]}")
                db.execute(
                    """INSERT INTO news_alerts
                       (alert_id, dedupe_key, alert_type, severity, status, symbol, event_id,
                        title, message, source_name, source_url, evidence_json, created_at,
                        first_seen_at, last_seen_at, updated_at, acknowledged_at, dismissed_at,
                        occurrence_count)
                       VALUES (?, ?, ?, ?, 'unread', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 1)""",
                    (
                        alert_id, str(draft["dedupe_key"]), str(draft["alert_type"]),
                        str(draft.get("severity") or "medium"), draft.get("symbol"),
                        draft.get("event_id"), str(draft.get("title") or ""),
                        str(draft.get("message") or ""), str(draft.get("source_name") or ""),
                        str(draft.get("source_url") or ""),
                        _dumps(draft.get("evidence") or {}, {}), str(now), str(now),
                        str(now), str(now),
                    ),
                )
                row = db.execute(
                    "SELECT * FROM news_alerts WHERE alert_id = ?", (alert_id,)
                ).fetchone()
                result = self._alert_row(row)
                result["created"] = True
                return result
            # Duplicate suppression: refresh evidence/time/count, preserve workflow state.
            db.execute(
                """UPDATE news_alerts
                   SET severity = ?, title = ?, message = ?, symbol = ?, event_id = ?,
                       source_name = ?, source_url = ?, evidence_json = ?, last_seen_at = ?,
                       updated_at = ?, occurrence_count = occurrence_count + 1
                   WHERE alert_id = ?""",
                (
                    str(draft.get("severity") or existing["severity"]),
                    str(draft.get("title") or existing["title"]),
                    str(draft.get("message") or existing["message"]),
                    draft.get("symbol") if draft.get("symbol") is not None else existing["symbol"],
                    draft.get("event_id") if draft.get("event_id") is not None else existing["event_id"],
                    str(draft.get("source_name") or existing["source_name"]),
                    str(draft.get("source_url") or existing["source_url"]),
                    _dumps(draft.get("evidence") or {}, {}),
                    str(now), str(now), existing["alert_id"],
                ),
            )
            row = db.execute(
                "SELECT * FROM news_alerts WHERE alert_id = ?", (existing["alert_id"],)
            ).fetchone()
            result = self._alert_row(row)
            result["created"] = False
            return result

    def get_alert(self, alert_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_alerts WHERE alert_id = ?", (str(alert_id),)
            ).fetchone()
        return self._alert_row(row) if row is not None else None

    def list_alerts(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        alert_type: str | None = None,
        symbol: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if severity:
            where.append("severity = ?")
            params.append(severity)
        if alert_type:
            where.append("alert_type = ?")
            params.append(alert_type)
        if symbol:
            where.append("symbol = ?")
            params.append(symbol)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        bounded = max(1, min(int(limit), 500))
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT * FROM news_alerts{clause}
                    ORDER BY CASE status WHEN 'unread' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END,
                             last_seen_at DESC, alert_id ASC
                    LIMIT ?""",
                params + [bounded],
            ).fetchall()
        return [self._alert_row(row) for row in rows]

    def alert_counts(self) -> dict[str, Any]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT status, severity, COUNT(*) AS c FROM news_alerts GROUP BY status, severity"
            ).fetchall()
        by_status: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        unread_by_severity: dict[str, int] = {}
        total = 0
        for row in rows:
            count = int(row["c"] or 0)
            total += count
            by_status[row["status"]] = by_status.get(row["status"], 0) + count
            by_severity[row["severity"]] = by_severity.get(row["severity"], 0) + count
            if row["status"] == "unread":
                unread_by_severity[row["severity"]] = (
                    unread_by_severity.get(row["severity"], 0) + count
                )
        return {
            "total": total,
            "unread": by_status.get("unread", 0),
            "acknowledged": by_status.get("acknowledged", 0),
            "dismissed": by_status.get("dismissed", 0),
            "by_status": by_status,
            "by_severity": by_severity,
            "unread_by_severity": unread_by_severity,
        }

    def update_alert_status(self, alert_id: str, status: str, *, at: str) -> dict[str, Any] | None:
        if status not in ("unread", "acknowledged", "dismissed"):
            raise ValueError("Alert status must be unread, acknowledged or dismissed.")
        with self.connect() as db:
            existing = db.execute(
                "SELECT * FROM news_alerts WHERE alert_id = ?", (str(alert_id),)
            ).fetchone()
            if existing is None:
                return None
            if status == "acknowledged":
                db.execute(
                    """UPDATE news_alerts
                       SET status = 'acknowledged', acknowledged_at = ?, updated_at = ?
                       WHERE alert_id = ?""",
                    (str(at), str(at), existing["alert_id"]),
                )
            elif status == "dismissed":
                db.execute(
                    """UPDATE news_alerts
                       SET status = 'dismissed', dismissed_at = ?, updated_at = ?
                       WHERE alert_id = ?""",
                    (str(at), str(at), existing["alert_id"]),
                )
            else:
                db.execute(
                    """UPDATE news_alerts
                       SET status = 'unread', acknowledged_at = NULL, dismissed_at = NULL,
                           updated_at = ?
                       WHERE alert_id = ?""",
                    (str(at), existing["alert_id"]),
                )
            row = db.execute(
                "SELECT * FROM news_alerts WHERE alert_id = ?", (existing["alert_id"],)
            ).fetchone()
        return self._alert_row(row)

    def prune_alerts(self, *, cutoff_iso: str) -> int:
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM news_alerts WHERE last_seen_at < ?", (cutoff_iso,)
            )
            return int(cursor.rowcount or 0)

    # ----------------------------------------------------------- reports
    @staticmethod
    def _report_row(row, *, include_content: bool = True) -> dict[str, Any]:
        result = {
            "report_id": row["report_id"],
            "report_type": row["report_type"],
            "session_date": row["session_date"],
            "generated_at": row["generated_at"],
            "as_of": row["as_of"],
            "trigger": row["trigger"],
            "title": row["title"],
            "symbols": _loads(row["symbols_json"], []),
            "payload": _loads(row["payload_json"], {}),
            "created_at": row["created_at"],
        }
        if include_content:
            result["markdown"] = row["markdown"]
            result["html"] = row["html"]
        return result

    def save_report(self, record: Mapping[str, Any]) -> dict[str, Any]:
        with self.connect() as db:
            db.execute(
                """INSERT INTO news_reports
                   (report_id, report_type, session_date, generated_at, as_of, trigger, title,
                    symbols_json, payload_json, markdown, html, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(record["report_id"]), str(record["report_type"]),
                    str(record["session_date"]), str(record["generated_at"]),
                    str(record["as_of"]), str(record.get("trigger") or "manual"),
                    str(record.get("title") or ""),
                    _dumps(record.get("symbols") or [], []),
                    _dumps(record.get("payload") or {}, {}),
                    str(record.get("markdown") or ""), str(record.get("html") or ""),
                    str(record["created_at"]),
                ),
            )
        report = self.get_report(str(record["report_id"]))
        if report is None:
            raise RuntimeError("Report could not be stored.")
        return report

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM news_reports WHERE report_id = ?", (str(report_id),)
            ).fetchone()
        return self._report_row(row) if row is not None else None

    def list_reports(
        self,
        *,
        report_type: str | None = None,
        session_date: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if report_type:
            where.append("report_type = ?")
            params.append(report_type)
        if session_date:
            where.append("session_date = ?")
            params.append(session_date)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        bounded = max(1, min(int(limit), 100))
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT * FROM news_reports{clause}
                    ORDER BY generated_at DESC, report_id DESC LIMIT ?""",
                params + [bounded],
            ).fetchall()
        return [self._report_row(row, include_content=False) for row in rows]

    def prune_reports(self, *, cutoff_iso: str) -> int:
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM news_reports WHERE generated_at < ?", (cutoff_iso,)
            )
            return int(cursor.rowcount or 0)

    # ----------------------------------------------------------- quality labels
    def quality_label_queue(
        self,
        *,
        labeler: str,
        limit: int = 20,
        include_duplicates: bool = False,
    ) -> list[dict[str, Any]]:
        """Return unlabelled events without any algorithm prediction fields."""
        bounded = max(1, min(int(limit), 100))
        duplicate_clause = "" if include_duplicates else "AND e.is_duplicate = 0"
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT e.event_id, e.provider_id, e.source_name, e.url, e.source_url,
                           e.title, e.summary, e.published_at, e.published_at_inferred,
                           e.published_at_clamped, e.first_observed_at, e.fetched_via
                    FROM news_events e
                    WHERE NOT EXISTS (
                        SELECT 1 FROM news_quality_labels l
                        WHERE l.event_id = e.event_id AND l.labeler = ?
                    ) {duplicate_clause}
                    ORDER BY e.published_at DESC, e.first_observed_at DESC, e.event_id ASC
                    LIMIT ?""",
                (str(labeler), bounded),
            ).fetchall()
        return [dict(row) for row in rows]

    def quality_label_pending_count(self, *, labeler: str) -> int:
        with self.connect() as db:
            row = db.execute(
                """SELECT COUNT(*) AS c FROM news_events e
                   WHERE e.is_duplicate = 0 AND NOT EXISTS (
                       SELECT 1 FROM news_quality_labels l
                       WHERE l.event_id = e.event_id AND l.labeler = ?
                   )""",
                (str(labeler),),
            ).fetchone()
        return int(row["c"] or 0) if row is not None else 0

    @staticmethod
    def _label_row(row) -> dict[str, Any]:
        return {
            "label_id": row["label_id"],
            "event_id": row["event_id"],
            "labeler": row["labeler"],
            "labeled_at": row["labeled_at"],
            "human_sentiment": row["human_sentiment"],
            "human_category": row["human_category"],
            "human_materiality": float(row["human_materiality"] or 0.0),
            "notes": row["notes"],
            "independent_confirmed": _bool(row["independent_confirmed"]),
            "ruleset": row["ruleset"],
            "score_method": row["score_method"],
            "algorithm_sentiment": row["algorithm_sentiment"],
            "algorithm_category": row["algorithm_category"],
            "algorithm_materiality": float(row["algorithm_materiality"] or 0.0),
            "algorithm_relevance": float(row["algorithm_relevance"] or 0.0),
            "algorithm_confidence": float(row["algorithm_confidence"] or 0.0),
            "algorithm_created_at": row["algorithm_created_at"],
        }

    def save_quality_label(self, record: Mapping[str, Any]) -> dict[str, Any]:
        with self.connect() as db:
            existing = db.execute(
                "SELECT * FROM news_quality_labels WHERE event_id = ? AND labeler = ?",
                (str(record["event_id"]), str(record["labeler"])),
            ).fetchone()
            if existing is None:
                label_id = str(record.get("label_id") or f"nq_{_sha(str(record['event_id']) + '\x00' + str(record['labeler']))[:20]}")
                db.execute(
                    """INSERT INTO news_quality_labels
                       (label_id, event_id, labeler, labeled_at, human_sentiment, human_category,
                        human_materiality, notes, independent_confirmed, ruleset, score_method,
                        algorithm_sentiment, algorithm_category, algorithm_materiality,
                        algorithm_relevance, algorithm_confidence, algorithm_created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        label_id, str(record["event_id"]), str(record["labeler"]),
                        str(record["labeled_at"]), str(record["human_sentiment"]),
                        str(record["human_category"]), float(record["human_materiality"]),
                        str(record.get("notes") or ""),
                        int(bool(record.get("independent_confirmed"))),
                        str(record.get("ruleset") or ""), str(record.get("score_method") or ""),
                        str(record.get("algorithm_sentiment") or ""),
                        str(record.get("algorithm_category") or ""),
                        float(record.get("algorithm_materiality") or 0.0),
                        float(record.get("algorithm_relevance") or 0.0),
                        float(record.get("algorithm_confidence") or 0.0),
                        str(record.get("algorithm_created_at") or ""),
                    ),
                )
            else:
                # Preserve the original algorithm snapshot; update only human fields.
                db.execute(
                    """UPDATE news_quality_labels
                       SET labeled_at = ?, human_sentiment = ?, human_category = ?,
                           human_materiality = ?, notes = ?, independent_confirmed = ?
                       WHERE event_id = ? AND labeler = ?""",
                    (
                        str(record["labeled_at"]), str(record["human_sentiment"]),
                        str(record["human_category"]), float(record["human_materiality"]),
                        str(record.get("notes") or ""),
                        int(bool(record.get("independent_confirmed"))),
                        str(record["event_id"]), str(record["labeler"]),
                    ),
                )
            row = db.execute(
                "SELECT * FROM news_quality_labels WHERE event_id = ? AND labeler = ?",
                (str(record["event_id"]), str(record["labeler"])),
            ).fetchone()
        return self._label_row(row)

    def list_quality_labels(
        self,
        *,
        independent_only: bool = False,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        clause = " WHERE independent_confirmed = 1" if independent_only else ""
        bounded = max(1, min(int(limit), 5000))
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT * FROM news_quality_labels{clause}
                    ORDER BY labeled_at ASC, label_id ASC LIMIT ?""",
                (bounded,),
            ).fetchall()
        return [self._label_row(row) for row in rows]
