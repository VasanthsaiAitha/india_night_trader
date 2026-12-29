"""SQLite schema for Breaking News Intelligence records.

All timestamps are UTC ISO-8601 strings. Both ``published_at`` and
``first_observed_at`` are preserved for every event so point-in-time research
can avoid look-ahead bias. Duplicate items are retained for provenance and
excluded from aggregates through ``is_duplicate`` / ``duplicate_of``.

Schema version 2 adds Phase 6.3 automation tables: scheduler state/settings/runs,
persisted provider permission reviews, dashboard alerts and preferences,
automated reports and human quality labels. Version 1 databases migrate in
place with ``CREATE TABLE IF NOT EXISTS`` and keep every existing row.
"""

SCHEMA_VERSION = 2

SCHEMA_V1 = """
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

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS news_scheduler_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    last_tick_at TEXT,
    last_tick_status TEXT,
    last_tick_duration_ms INTEGER NOT NULL DEFAULT 0,
    last_tick_summary_json TEXT NOT NULL DEFAULT '{}',
    last_refresh_attempt_at TEXT,
    last_error TEXT,
    activated_at TEXT,
    activated_by TEXT,
    paused_at TEXT,
    paused_by TEXT,
    pause_reason TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_scheduler_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_scheduler_runs (
    run_id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    trigger TEXT NOT NULL DEFAULT 'scheduler',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}',
    error TEXT
);
CREATE INDEX IF NOT EXISTS news_scheduler_runs_started_idx ON news_scheduler_runs(started_at);
CREATE INDEX IF NOT EXISTS news_scheduler_runs_task_idx ON news_scheduler_runs(task_type, started_at);
CREATE TABLE IF NOT EXISTS news_provider_permissions (
    provider_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    automated_collection TEXT NOT NULL,
    scheduled_archival TEXT NOT NULL,
    live_collection_allowed INTEGER NOT NULL DEFAULT 0,
    terms_url TEXT NOT NULL DEFAULT '',
    evidence_url TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    next_action TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_alerts (
    alert_id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unread',
    symbol TEXT,
    event_id TEXT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    source_name TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    acknowledged_at TEXT,
    dismissed_at TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS news_alerts_status_idx ON news_alerts(status, severity, last_seen_at);
CREATE INDEX IF NOT EXISTS news_alerts_event_idx ON news_alerts(event_id);
CREATE TABLE IF NOT EXISTS news_alert_preferences (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    preferences_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_reports (
    report_id TEXT PRIMARY KEY,
    report_type TEXT NOT NULL,
    session_date TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    as_of TEXT NOT NULL,
    trigger TEXT NOT NULL DEFAULT 'manual',
    title TEXT NOT NULL,
    symbols_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    markdown TEXT NOT NULL DEFAULT '',
    html TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS news_reports_type_idx ON news_reports(report_type, session_date, generated_at);
CREATE INDEX IF NOT EXISTS news_reports_generated_idx ON news_reports(generated_at);
CREATE TABLE IF NOT EXISTS news_quality_labels (
    label_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    labeler TEXT NOT NULL,
    labeled_at TEXT NOT NULL,
    human_sentiment TEXT NOT NULL,
    human_category TEXT NOT NULL,
    human_materiality REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    independent_confirmed INTEGER NOT NULL DEFAULT 0,
    ruleset TEXT NOT NULL DEFAULT '',
    score_method TEXT NOT NULL DEFAULT '',
    algorithm_sentiment TEXT NOT NULL,
    algorithm_category TEXT NOT NULL,
    algorithm_materiality REAL NOT NULL,
    algorithm_relevance REAL NOT NULL DEFAULT 0,
    algorithm_confidence REAL NOT NULL DEFAULT 0,
    algorithm_created_at TEXT NOT NULL DEFAULT '',
    UNIQUE(event_id, labeler),
    FOREIGN KEY (event_id) REFERENCES news_events(event_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS news_quality_labels_event_idx ON news_quality_labels(event_id);
CREATE INDEX IF NOT EXISTS news_quality_labels_labeler_idx ON news_quality_labels(labeler);
"""

SCHEMA = SCHEMA_V1 + SCHEMA_V2
