export type PortfolioSettings = {
  strategy: string;
  starting_capital_inr: number;
  max_position_inr: number;
  risk_per_entry_inr: number;
  daily_loss_inr: number;
  max_entries_per_day: number;
  max_concurrent_positions: number;
  source?: string;
};

export type ResearchConfig = {
  enabled: boolean;
  saved: boolean;
  source: string;
  evaluation_mode: string;
  default_evaluation_mode: string;
  available_evaluation_modes: string[];
  signal_mode: string;
  strategies: string[];
  max_concurrent_positions: number;
  live_symbols: string[];
  portfolios: Record<string, PortfolioSettings>;
  portfolio_overrides: Record<string, Record<string, number>>;
  defaults: Record<string, number>;
  portfolios_active: boolean;
  paper_only: boolean;
  live_auto_enabled: boolean;
  disclosures: string[];
};

export type PerformanceMetrics = {
  total_trades?: number;
  winning_trades?: number;
  losing_trades?: number;
  breakeven_trades?: number;
  win_rate?: number | null;
  gross_pnl_inr?: number | null;
  fees_inr?: number | null;
  net_pnl_inr?: number | null;
  gross_pnl_paise?: number | null;
  fees_paise?: number | null;
  net_pnl_paise?: number | null;
  average_win_inr?: number | null;
  average_loss_inr?: number | null;
  profit_factor?: number | null;
  expectancy_inr?: number | null;
  average_holding_seconds?: number | null;
  average_realized_r?: number | null;
  max_consecutive_wins?: number | null;
  max_consecutive_losses?: number | null;
  capital_utilization_pct?: number | null;
  daily_loss_limit_utilization_pct?: number | null;
  return_pct?: number | null;
  max_drawdown_inr?: number | null;
  max_drawdown_pct?: number | null;
  exit_reasons?: Record<string, number>;
  open_positions?: number;
  starting_capital_inr?: number | null;
  fees_paid_inr?: number | null;
  realized_pnl_inr?: number | null;
  unrealized_pnl_inr?: number | null;
  insufficient_evidence?: boolean;
  evidence_level?: string | null;
  unavailable_metrics?: Record<string, string>;
  formulas?: Record<string, string>;
  accounting?: string | null;
};

export type PortfolioMonitorRecord = {
  strategy: string;
  portfolio: string;
  session_id?: string | null;
  source?: string;
  live?: boolean;
  settings?: Record<string, unknown>;
  starting_capital_inr?: number | null;
  cash_inr?: number | null;
  equity_inr?: number | null;
  realized_pnl_inr?: number | null;
  unrealized_pnl_inr?: number | null;
  fees_paid_inr?: number | null;
  peak_equity_paise?: number | null;
  max_drawdown_paise?: number | null;
  metrics_available?: boolean;
  open_positions?: number | null;
  closed_trades?: number | null;
  metrics?: PerformanceMetrics;
  status?: Record<string, unknown>;
  engine?: Record<string, unknown>;
  performance?: Record<string, unknown>;
  updated_at?: string | null;
};

export type ResearchStatus = {
  system_health?: {
    status: string;
    message: string;
    session_id?: string | null;
    portfolios: string[];
    open_positions?: number | null;
    worker_active: boolean;
    sqlite_status: string;
    seconds_since_accepted_quote?: number | null;
    last_accepted_quote_at?: string | null;
    last_completed_candle_bar_at?: string | null;
    last_strategy_evaluation_at?: string | null;
    last_database_write_at?: string | null;
    last_checkpoint_at?: string | null;
    last_report_at?: string | null;
    cutoff_at?: string | null;
    seconds_until_cutoff?: number | null;
    market_data_source?: string | null;
    maximum_quote_gap_seconds?: number | null;
    quote_processing_ms?: number | null;
    max_poll_wake_delay_ms?: number | null;
    positions_awaiting_quotes?: string[];
    rest_fallback_active?: boolean;
    rest_requests_started?: number | null;
    rest_spacing?: { request_intervals_measured?: number; minimum_request_interval_seconds?: number | null };
    stream?: {
      state: string;
      subscribed: string[];
      reconnects: number;
      quote_age_by_symbol: Record<string, number>;
      quote_interval_percentiles: Record<string, number | null>;
      maximum_quote_gap_seconds?: number | null;
    } | null;
    rate_limit?: { cooldown_seconds_remaining?: number; rate_limit_occurrences?: number };
    feed_recoveries?: number;
    recent_feed_events?: { at: string; level: string; message: string }[];
    process?: { cpu_percent?: number | null; memory_bytes?: number | null; peak_memory_bytes?: number | null };
  } | null;
  enabled: boolean;
  state: string;
  paused: boolean;
  error?: string | null;
  evaluation_mode: string;
  signal_mode: string;
  session_id?: string | null;
  strategies: string[];
  live: boolean;
  outcome?: { status?: string; detail?: string } | Record<string, unknown>;
  scan?: Record<string, unknown> | null;
  scan_error?: string | null;
  quote_source?: string | null;
  data_source?: string | null;
  rejections_count?: number;
  portfolios: PortfolioMonitorRecord[];
  latest_session_id?: string | null;
  journal_session_count?: number;
  accounting_note?: string | null;
  disclosures?: string[];
};

export type ComparisonRow = {
  strategy: string;
  eligible?: boolean;
  insufficient_evidence?: boolean;
  evidence_reasons?: string[];
  total_trades?: number;
  winning_trades?: number;
  losing_trades?: number;
  win_rate?: number | null;
  gross_pnl_inr?: number | null;
  fees_inr?: number | null;
  net_pnl_inr?: number | null;
  profit_factor?: number | null;
  expectancy_inr?: number | null;
  return_pct?: number | null;
  max_drawdown_inr?: number | null;
  open_positions?: number;
};

export type Comparison = {
  session_id?: string | null;
  comparison_status: string;
  comparison_note: string;
  insufficient_portfolios: string[];
  min_trades_for_evidence: number;
  portfolios: ComparisonRow[];
  ranking: string[];
  ranking_withheld: boolean;
  promotion: string;
  auto_promoted: boolean;
  disclosures?: string[];
};

export type MetricsResponse = {
  session_id?: string | null;
  metrics: Record<string, PerformanceMetrics>;
  comparison: Comparison;
  accounting?: string;
  notes?: string[];
};

export type EquityPoint = {
  at: string;
  equity_paise: number;
  equity_inr?: number;
};

export type EquityHistory = {
  session_id?: string | null;
  portfolios: Record<string, EquityPoint[]>;
};

export type TradeRecord = {
  trade_key: string;
  session_id: string;
  portfolio: string;
  strategy: string;
  symbol: string;
  token?: string | null;
  side?: string;
  quantity: number;
  entry_price_paise: number;
  exit_price_paise: number;
  entry_date?: string | null;
  exit_date?: string | null;
  entry_fee_paise?: number;
  exit_fee_paise?: number;
  gross_pnl_paise?: number;
  net_pnl_paise?: number;
  exit_reason?: string | null;
  signal_confidence?: number | null;
  entry_at?: string | null;
  exit_at?: string | null;
  net_pnl_inr?: number | null;
  gross_pnl_inr?: number | null;
  fees_inr?: number | null;
  entry_price_inr?: number | null;
  exit_price_inr?: number | null;
};

export type TradesResponse = {
  session_id?: string | null;
  count: number;
  trades: TradeRecord[];
};

export type SignalRecord = {
  signal_key: string;
  session_id: string;
  strategy: string;
  symbol: string;
  token?: string | null;
  side?: string;
  confidence?: number | null;
  entry_paise?: number | null;
  stop_paise?: number | null;
  target_paise?: number | null;
  reason?: string | null;
  as_of?: string | null;
  observed_at?: string | null;
  data_source?: string | null;
};

export type FillRecord = {
  fill_key: string;
  session_id: string;
  portfolio: string;
  strategy: string;
  symbol: string;
  side: string;
  quantity: number;
  price_paise: number;
  fee_paise?: number;
  pnl_paise?: number;
  at: string;
  reason?: string | null;
  exit_reason?: string | null;
};

export type RejectionRecord = {
  rejection_key: string;
  session_id: string;
  strategy?: string | null;
  symbol?: string | null;
  category: string;
  reason: string;
  recorded_at?: string | null;
};

export type TradeExplanation = {
  session_id: string;
  trade_key: string;
  trade: TradeRecord;
  portfolio: PortfolioMonitorRecord;
  metrics: PerformanceMetrics;
  signal?: SignalRecord | null;
  signals?: SignalRecord[];
  fills?: FillRecord[];
  related_rejections?: RejectionRecord[];
  portfolio_settings?: Record<string, unknown>;
  accounting?: Record<string, unknown>;
  entry_explanation: string;
  exit_explanation: string;
  provenance?: Record<string, unknown>;
  metrics_snapshot?: Record<string, unknown>;
  disclosures?: string[];
  investment_advice?: boolean;
};

export type PortfolioRecord = {
  session_id: string;
  strategy: string;
  portfolio: string;
  starting_capital_inr?: number;
  cash_inr?: number;
  realized_pnl_inr?: number;
  fees_paid_inr?: number;
  equity_inr?: number;
  unrealized_pnl_inr?: number | null;
  metrics_available?: boolean;
  open_positions?: number | null;
  closed_trades?: number | null;
  settings?: Record<string, unknown>;
  analytics?: PerformanceMetrics;
  updated_at?: string;
};

export type SessionSummary = {
  session_id: string;
  recorded_at: string;
  first_recorded_at: string;
  report_sha256: string;
  source: string;
  classification: string;
  data_label?: string | null;
  evaluation_mode?: string | null;
  signal_mode?: string | null;
  session_date?: string | null;
  signal_date?: string | null;
  outcome_status?: string | null;
  outcome_detail?: string | null;
  completion_status: string;
  is_complete: boolean;
  is_incomplete: boolean;
  is_synthetic: boolean;
  is_live_paper: boolean;
  config_hash?: string | null;
  strategies: string[];
  provenance?: Record<string, unknown>;
};

export type SessionsResponse = {
  count: number;
  sessions: SessionSummary[];
};

export type SessionDetail = SessionSummary & {
  portfolios?: PortfolioRecord[];
  equity?: EquityHistory;
  market_data?: MarketDataHealth;
  rejections_summary?: {
    total?: number;
    by_category?: Record<string, number>;
    by_strategy?: Record<string, number>;
    top_reasons?: { reason: string; count: number }[];
  };
  report?: Record<string, unknown> | null;
};

export type SymbolHealth = {
  symbol: string;
  source?: string | null;
  observed_at?: string | null;
  bar_count?: number | null;
  first_bar_at?: string | null;
  last_bar_at?: string | null;
  skipped_rows?: number | null;
  rejected_provider_bars?: number | null;
  cache_written?: boolean;
  holdout_touched?: boolean;
  rejection_reason?: string | null;
  error?: string | null;
};

export type MarketDataHealth = {
  session_id?: string | null;
  signal_mode?: string | null;
  evaluation_mode?: string | null;
  data_source?: string | null;
  quote_source?: string | null;
  scan_error?: string | null;
  symbols: SymbolHealth[];
  counts: {
    symbols?: number;
    with_bars?: number;
    with_errors?: number;
    cache_written?: boolean;
    holdout_touched?: boolean;
  };
  disclosures?: string[];
};

export type ExportRecord = {
  export_id: string;
  session_id: string;
  generated_at: string;
  session_date?: string | null;
  classification?: string | null;
  completion_status?: string | null;
  report_sha256: string;
  json_path: string;
  csv_path: string;
  html_path: string;
  sections: number;
  formats: string;
};

export type ExportsResponse = {
  count: number;
  exports: ExportRecord[];
};

export type ExportResult = {
  export: ExportRecord;
  section_count?: number;
  sections?: { order?: number; section_id?: string; title?: string; status?: string; summary?: string }[];
  downloads?: Record<string, string>;
  morning_report?: Record<string, unknown> | null;
};

export const STRATEGY_LABELS: Record<string, string> = {
  opening_range: 'Opening range (ORB)',
  momentum: 'Momentum (EMA/RSI)',
  vwap: 'VWAP reversion',
};

export const STRATEGIES = ['opening_range', 'momentum', 'vwap'];

export const PORTFOLIO_FIELD_LABELS: { key: keyof PortfolioSettings; label: string; whole?: boolean }[] = [
  { key: 'starting_capital_inr', label: 'Starting capital (INR)' },
  { key: 'max_position_inr', label: 'Max position (INR)' },
  { key: 'risk_per_entry_inr', label: 'Risk per entry (INR)' },
  { key: 'daily_loss_inr', label: 'Daily loss limit (INR)' },
  { key: 'max_entries_per_day', label: 'Max entries/day', whole: true },
  { key: 'max_concurrent_positions', label: 'Max concurrent positions', whole: true },
];
