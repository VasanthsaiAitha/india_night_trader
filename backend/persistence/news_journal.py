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
