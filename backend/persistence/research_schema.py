"""SQLite schema for PAPER strategy research records.

Research records are append/update-only snapshots keyed by a stable session id.
They store simulated PAPER evidence only: no broker credentials, tokens or
real order identifiers. Dedupe keys prevent repeated report writes from
creating duplicate trades, fills, signals, rejections, equity points or
market-data rows.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_sessions (
    session_id TEXT PRIMARY KEY,
    first_recorded_at TEXT NOT NULL,
    last_recorded_at TEXT NOT NULL,
    last_report_sha256 TEXT NOT NULL,
    source TEXT NOT NULL,
    classification TEXT NOT NULL,
    data_label TEXT,
    evaluation_mode TEXT,
    signal_mode TEXT,
    session_date TEXT,
    signal_date TEXT,
    outcome_status TEXT,
    outcome_detail TEXT,
    completion_status TEXT NOT NULL,
    config_hash TEXT,
    is_synthetic INTEGER NOT NULL DEFAULT 0,
    is_live_paper INTEGER NOT NULL DEFAULT 0,
    is_incomplete INTEGER NOT NULL DEFAULT 1,
    strategies_json TEXT NOT NULL DEFAULT '[]',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    report_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_reports_seen (
    report_sha256 TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_portfolios (
    session_id TEXT NOT NULL,
    strategy TEXT NOT NULL,
    portfolio_label TEXT,
    starting_capital_paise INTEGER NOT NULL DEFAULT 0,
    cash_paise INTEGER NOT NULL DEFAULT 0,
    realized_pnl_paise INTEGER NOT NULL DEFAULT 0,
    fees_paid_paise INTEGER NOT NULL DEFAULT 0,
    equity_paise INTEGER NOT NULL DEFAULT 0,
    peak_equity_paise INTEGER NOT NULL DEFAULT 0,
    max_drawdown_paise INTEGER NOT NULL DEFAULT 0,
    unrealized_pnl_paise INTEGER,
    open_positions INTEGER NOT NULL DEFAULT 0,
    closed_trades INTEGER NOT NULL DEFAULT 0,
    settings_json TEXT NOT NULL DEFAULT '{}',
    engine_status_json TEXT NOT NULL DEFAULT '{}',
    performance_json TEXT NOT NULL DEFAULT '{}',
    analytics_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY(session_id, strategy)
);
CREATE TABLE IF NOT EXISTS research_trades (
    trade_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    portfolio TEXT NOT NULL,
    strategy TEXT NOT NULL,
    symbol TEXT NOT NULL,
    token TEXT,
    side TEXT NOT NULL DEFAULT 'BUY',
    quantity INTEGER NOT NULL,
    entry_price_paise INTEGER NOT NULL,
    exit_price_paise INTEGER NOT NULL,
    entry_date TEXT,
    exit_date TEXT,
    entry_fee_paise INTEGER NOT NULL DEFAULT 0,
    exit_fee_paise INTEGER NOT NULL DEFAULT 0,
    gross_pnl_paise INTEGER NOT NULL DEFAULT 0,
    net_pnl_paise INTEGER NOT NULL DEFAULT 0,
    exit_reason TEXT,
    signal_confidence REAL,
    entry_at TEXT,
    exit_at TEXT,
    planned_risk_paise INTEGER
);
CREATE INDEX IF NOT EXISTS research_trades_session ON research_trades(session_id, portfolio, exit_date);
CREATE TABLE IF NOT EXISTS research_fills (
    fill_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    portfolio TEXT NOT NULL,
    strategy TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    price_paise INTEGER NOT NULL,
    fee_paise INTEGER NOT NULL DEFAULT 0,
    pnl_paise INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL,
    reason TEXT,
    exit_reason TEXT
);
CREATE INDEX IF NOT EXISTS research_fills_session ON research_fills(session_id, portfolio, at);
CREATE TABLE IF NOT EXISTS research_signals (
    signal_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    strategy TEXT NOT NULL,
    symbol TEXT NOT NULL,
    token TEXT,
    side TEXT NOT NULL,
    confidence REAL,
    entry_paise INTEGER,
    stop_paise INTEGER,
    target_paise INTEGER,
    reason TEXT,
    as_of TEXT,
    observed_at TEXT,
    data_source TEXT,
    selection_rank INTEGER,
    selection_score REAL
);
CREATE INDEX IF NOT EXISTS research_signals_session ON research_signals(session_id, strategy, symbol);
CREATE TABLE IF NOT EXISTS research_rejections (
    rejection_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    strategy TEXT,
    symbol TEXT,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TEXT
);
CREATE INDEX IF NOT EXISTS research_rejections_session ON research_rejections(session_id, category);
CREATE TABLE IF NOT EXISTS research_equity (
    session_id TEXT NOT NULL,
    portfolio TEXT NOT NULL,
    at TEXT NOT NULL,
    equity_paise INTEGER NOT NULL,
    PRIMARY KEY(session_id, portfolio, at)
);
CREATE TABLE IF NOT EXISTS research_market_data (
    session_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    source TEXT,
    observed_at TEXT,
    bar_count INTEGER,
    first_bar_at TEXT,
    last_bar_at TEXT,
    skipped_rows INTEGER,
    rejected_provider_bars INTEGER,
    cache_written INTEGER NOT NULL DEFAULT 0,
    holdout_touched INTEGER NOT NULL DEFAULT 0,
    rejection_reason TEXT,
    error TEXT,
    PRIMARY KEY(session_id, symbol)
);
CREATE TABLE IF NOT EXISTS morning_report_exports (
    export_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    session_date TEXT,
    classification TEXT,
    completion_status TEXT,
    report_sha256 TEXT NOT NULL,
    json_path TEXT NOT NULL,
    csv_path TEXT NOT NULL,
    html_path TEXT NOT NULL,
    sections INTEGER NOT NULL,
    formats TEXT NOT NULL DEFAULT 'json,csv,html'
);
CREATE INDEX IF NOT EXISTS morning_report_exports_session ON morning_report_exports(session_id, generated_at);
"""
