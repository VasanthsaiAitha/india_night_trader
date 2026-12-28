"""SQLite schema for Breaking News Intelligence records.

All timestamps are UTC ISO-8601 strings. Both ``published_at`` and
``first_observed_at`` are preserved for every event so point-in-time research
can avoid look-ahead bias. Duplicate items are retained for provenance and
excluded from aggregates through ``is_duplicate`` / ``duplicate_of``.
"""

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_events (
    event_id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    published_at_raw TEXT NOT NULL DEFAULT '',
    published_at_inferred INTEGER NOT NULL DEFAULT 0,
    published_at_clamped INTEGER NOT NULL DEFAULT 0,
    first_observed_at TEXT NOT NULL,
    last_observed_at TEXT NOT NULL,
    last_updated_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    url_key TEXT NOT NULL DEFAULT '',
    title_key TEXT NOT NULL DEFAULT '',
    duplicate_of TEXT,
    is_duplicate INTEGER NOT NULL DEFAULT 0,
    duplicate_reason TEXT,
    scope TEXT NOT NULL DEFAULT 'market',
    category TEXT NOT NULL DEFAULT 'general',
    sentiment TEXT NOT NULL DEFAULT 'neutral',
    sentiment_score REAL NOT NULL DEFAULT 0,
    materiality REAL NOT NULL DEFAULT 0,
    relevance REAL NOT NULL DEFAULT 0,
    heuristic_confidence REAL NOT NULL DEFAULT 0,
    review_required INTEGER NOT NULL DEFAULT 0,
    primary_symbol TEXT,
    sectors_json TEXT NOT NULL DEFAULT '[]',
    classification_json TEXT NOT NULL DEFAULT '{}',
    score_json TEXT NOT NULL DEFAULT '{}',
    explanations_json TEXT NOT NULL DEFAULT '{}',
    source_meta_json TEXT NOT NULL DEFAULT '{}',
    ai_json TEXT,
    fetched_via TEXT NOT NULL DEFAULT 'provider',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (duplicate_of) REFERENCES news_events(event_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS news_events_published_idx ON news_events(published_at, first_observed_at);
CREATE INDEX IF NOT EXISTS news_events_primary_idx ON news_events(is_duplicate, published_at);
CREATE INDEX IF NOT EXISTS news_events_source_idx ON news_events(provider_id, external_id);
CREATE INDEX IF NOT EXISTS news_events_title_key_idx ON news_events(title_key);
CREATE INDEX IF NOT EXISTS news_events_url_key_idx ON news_events(url_key);
CREATE INDEX IF NOT EXISTS news_events_duplicate_idx ON news_events(duplicate_of);
CREATE TABLE IF NOT EXISTS news_symbol_matches (
    event_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0,
    match_type TEXT NOT NULL,
    matched_text TEXT NOT NULL,
    review_required INTEGER NOT NULL DEFAULT 0,
    explanation_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (event_id, symbol),
    FOREIGN KEY (event_id) REFERENCES news_events(event_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS news_symbol_matches_symbol_idx ON news_symbol_matches(symbol);
CREATE TABLE IF NOT EXISTS news_corrections (
    correction_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    previous_hash TEXT NOT NULL,
    new_hash TEXT NOT NULL,
    changes_json TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'provider',
    FOREIGN KEY (event_id) REFERENCES news_events(event_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS news_corrections_event_idx ON news_corrections(event_id, observed_at);
CREATE TABLE IF NOT EXISTS news_providers (
    provider_id TEXT PRIMARY KEY,
    last_attempt_at TEXT,
    last_success_at TEXT,
    last_error TEXT,
    last_status INTEGER,
    etag TEXT,
    last_modified TEXT,
    next_allowed_at TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_item_count INTEGER NOT NULL DEFAULT 0,
    last_rejected_count INTEGER NOT NULL DEFAULT 0,
    last_truncated_count INTEGER NOT NULL DEFAULT 0,
    last_run_id TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_ingest_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    providers_json TEXT NOT NULL DEFAULT '[]',
    fetched_count INTEGER NOT NULL DEFAULT 0,
    inserted_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS news_ingest_runs_started_idx ON news_ingest_runs(started_at);
CREATE TABLE IF NOT EXISTS news_imports (
    import_id TEXT PRIMARY KEY,
    imported_at TEXT NOT NULL,
    source_label TEXT NOT NULL,
    authorization_note TEXT NOT NULL,
    format TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    submitted_count INTEGER NOT NULL DEFAULT 0,
    accepted_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS news_imports_imported_idx ON news_imports(imported_at);
"""
