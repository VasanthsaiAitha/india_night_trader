export type NewsCatalog = {
  categories: string[];
  sentiments: string[];
  scopes: string[];
};

export type NewsCounts = {
  events: number;
  primary_events: number;
  duplicate_events: number;
  matched_primary_events: number;
  symbols_matched: number;
  primary_events_24h: number;
};

export type NewsProvider = {
  provider_id: string;
  name: string;
  source_name: string;
  url?: string;
  attribution?: string;
  terms_url?: string;
  verified_at?: string;
  verification_note?: string;
  min_interval_seconds?: number;
  max_items?: number;
  enabled: boolean;
  health: string;
  last_attempt_at?: string | null;
  last_success_at?: string | null;
  last_error?: string | null;
  last_status?: number | null;
  next_allowed_at?: string | null;
  cooldown_remaining_seconds?: number;
  consecutive_failures?: number;
  last_item_count?: number;
  last_rejected_count?: number;
  last_truncated_count?: number;
  last_run_id?: string | null;
  has_cached_validators?: boolean;
};

export type NewsRunProvider = {
  provider_id: string;
  name?: string;
  source_name?: string;
  status: string;
  status_code?: number | null;
  error_code?: string | null;
  error?: string | null;
  item_count?: number;
  inserted?: number;
  updated?: number;
  unchanged?: number;
  duplicate?: number;
  rejected?: number;
  rejected_total?: number;
  truncated?: number;
  next_allowed_at?: string | null;
  retry_after_seconds?: number | null;
  duration_ms?: number;
  not_modified?: boolean;
};

export type NewsRun = {
  run_id: string;
  started_at: string;
  finished_at: string;
  trigger?: string;
  status: string;
  providers?: NewsRunProvider[];
  fetched_count: number;
  inserted_count: number;
  updated_count: number;
  unchanged_count: number;
  duplicate_count: number;
  rejected_count: number;
  error_count: number;
  summary?: Record<string, unknown>;
};

export type NewsAiStatus = {
  enabled?: boolean;
  attempted?: boolean;
  accepted?: boolean;
  applied_to_scores?: boolean;
  provider?: string;
  model?: string;
  assessment?: NewsAiAssessment | null;
  rationale?: string;
  error?: string | null;
  config_error?: string;
  note?: string;
  loopback_only?: boolean;
  live_verified?: boolean;
};

export type NewsAiAssessment = {
  category?: string;
  sentiment?: string;
  materiality?: number;
  rationale?: string;
};

export type NewsStatus = {
  generated_at: string;
  schema_version?: number;
  ruleset?: string;
  score_method?: string;
  deterministic_only_capable?: boolean;
  calibrated_probability?: boolean;
  look_ahead_safe_research?: boolean;
  enabled_provider_ids?: string[];
  counts: NewsCounts;
  providers: NewsProvider[];
  cooldown?: {
    refresh_cooldown_seconds: number;
    next_refresh_allowed_at: string;
    remaining_seconds: number;
    in_progress: boolean;
  };
  last_run?: NewsRun | null;
  recent_runs?: NewsRun[];
  last_import?: Record<string, unknown> | null;
  settings?: Record<string, unknown>;
  catalog?: NewsCatalog;
  ai?: NewsAiStatus;
  scheduler?: NewsSchedulerStatus;
  permissions?: NewsPermissions;
  alerts?: {
    counts?: NewsAlertCounts;
    external_notifications?: string;
  };
  latest_reports?: Record<string, NewsReportSummary | null>;
  integrations?: Record<string, unknown>;
  disclosures?: string[];
  integration?: string;
};

export type NewsCollectionGate = {
  eligible: boolean;
  requested_provider_ids: string[];
  allowed_provider_ids: string[];
  blocked_providers: Array<{
    provider_id: string;
    name?: string;
    status?: string;
    reason?: string;
    terms_url?: string;
  }>;
  reason: string;
  next_action: string;
};

export type NewsPermissionRecord = {
  provider_id: string;
  name: string;
  status: string;
  automated_collection: string;
  scheduled_archival: string;
  live_collection_allowed: boolean;
  terms_url?: string;
  evidence_url?: string;
  checked_at?: string;
  notes?: string;
  next_action?: string;
};

export type NewsPermissions = {
  generated_at: string;
  read_only?: boolean;
  triggers_provider_requests?: boolean;
  checked_at?: string;
  builtin_provider_ids?: string[];
  enabled_provider_ids?: string[];
  providers: NewsPermissionRecord[];
  collection_gate: NewsCollectionGate;
  verified_live_collection_provider_ids?: string[];
  scheduled_collection_ready?: boolean;
  disclosure?: string;
};

export type NewsSchedulerSettings = {
  refresh_enabled: boolean;
  refresh_interval_minutes: number;
  alerts_enabled: boolean;
  alert_interval_minutes: number;
  generate_reports: boolean;
  premarket_enabled: boolean;
  premarket_time_ist: string;
  intraday_enabled: boolean;
  intraday_interval_minutes: number;
  eod_enabled: boolean;
  eod_time_ist: string;
  market_open_time_ist: string;
  market_close_time_ist: string;
  trading_day_only: boolean;
  audit_retention_days: number;
};

export type NewsSchedulerRun = {
  run_id: string;
  task_type: string;
  trigger: string;
  status: string;
  started_at: string;
  finished_at?: string | null;
  error?: string | null;
  summary?: Record<string, unknown>;
};

export type NewsSchedulerWorker = {
  worker_id?: string | null;
  this_worker_id: string;
  lease_expires_at?: string | null;
  heartbeat_at?: string | null;
  lease_active: boolean;
  owned_by_this_worker: boolean;
  heartbeat_age_seconds?: number | null;
  stale_lease_detected: boolean;
  health: string;
  poll_seconds: number;
  lease_seconds: number;
};

export type NewsSchedulerStatus = {
  generated_at: string;
  read_only?: boolean;
  triggers_provider_requests?: boolean;
  enabled: boolean;
  paused: boolean;
  active: boolean;
  health: string;
  state?: Record<string, unknown>;
  settings: NewsSchedulerSettings;
  worker: NewsSchedulerWorker;
  permission_gate: NewsCollectionGate;
  live_collection: {
    eligible: boolean;
    status: string;
    reason: string;
    next_action: string;
    requested_provider_ids: string[];
    blocked_providers: NewsCollectionGate['blocked_providers'];
  };
  schedule: {
    timezone: string;
    local_date: string;
    local_time_ist: string;
    trading_day_today: boolean;
    trading_day_only: boolean;
    refresh_due: boolean;
    next_refresh_at?: string | null;
    next_premarket_at?: string | null;
    next_intraday_at?: string | null;
    next_eod_at?: string | null;
    next_task_at?: string | null;
    latest_by_task: Record<string, NewsSchedulerRun>;
  };
  recent_runs: NewsSchedulerRun[];
  permissions?: NewsPermissionRecord[];
  alerts?: {
    counts?: NewsAlertCounts;
    external_notifications?: string;
  };
  external_notifications?: string;
  live_collection_gated_by_permissions?: boolean;
  disclosure?: string;
  control?: Record<string, unknown>;
};

export type NewsAlertCounts = {
  total: number;
  unread: number;
  acknowledged: number;
  dismissed: number;
  by_status?: Record<string, number>;
  by_severity?: Record<string, number>;
  unread_by_severity?: Record<string, number>;
};

export type NewsAlertPreferences = {
  enabled: boolean;
  event_alerts_enabled: boolean;
  conflict_alerts_enabled: boolean;
  provider_alerts_enabled: boolean;
  min_impact_score: number;
  high_severity_impact_score: number;
  min_materiality: number;
  negative_materiality_threshold: number;
  conflict_min_event_count: number;
  scan_window_hours: number;
  max_scan_events: number;
  max_alerts_per_scan: number;
  watched_symbols: string[];
  muted_symbols: string[];
};

export type NewsAlert = {
  alert_id: string;
  dedupe_key: string;
  alert_type: string;
  severity: string;
  status: string;
  symbol?: string | null;
  event_id?: string | null;
  title: string;
  message: string;
  source_name?: string;
  source_url?: string;
  evidence: Record<string, unknown>;
  created_at: string;
  first_seen_at?: string;
  last_seen_at?: string;
  updated_at?: string;
  acknowledged_at?: string | null;
  dismissed_at?: string | null;
  occurrence_count: number;
};

export type NewsAlertsResponse = {
  generated_at: string;
  read_only?: boolean;
  external_notifications?: string;
  counts: NewsAlertCounts;
  filters?: Record<string, unknown>;
  count: number;
  alerts: NewsAlert[];
  preferences: NewsAlertPreferences;
};

export type NewsReportPayload = {
  report_type: string;
  title: string;
  session_date: string;
  generated_at: string;
  as_of: string;
  trigger: string;
  window_start: string;
  window_end: string;
  window_hours: number;
  market_open_time_ist?: string;
  look_ahead_safe?: boolean;
  is_current_snapshot?: boolean;
  read_only_source?: boolean;
  triggers_provider_requests?: boolean;
  ruleset?: string;
  score_method?: string;
  calibrated_probability?: boolean;
  counts: {
    events: number;
    symbol_matched_events?: number;
    symbols_matched: number;
    positive: number;
    negative: number;
    neutral: number;
    mixed?: number;
    by_sentiment?: Record<string, number>;
    by_category?: Record<string, number>;
  };
  market?: Record<string, any>;
  symbols?: Array<Record<string, any>>;
  total_symbols?: number;
  conflicts?: Array<Record<string, any>>;
  top_events?: Array<Record<string, any>>;
  sources?: Array<Record<string, any>>;
  disclosures?: string[];
  look_ahead_guard?: string;
  integration?: string;
};

export type NewsReportSummary = {
  report_id: string;
  report_type: string;
  session_date: string;
  generated_at: string;
  as_of: string;
  trigger: string;
  title: string;
  symbols: string[];
  payload: NewsReportPayload;
  created_at?: string;
};

export type NewsReportDetail = NewsReportSummary & {
  markdown?: string;
  html?: string;
  persisted?: boolean;
  read_only?: boolean;
  triggers_provider_requests?: boolean;
};

export type NewsReportsResponse = {
  generated_at: string;
  read_only?: boolean;
  triggers_provider_requests?: boolean;
  report_types: string[];
  filters?: Record<string, unknown>;
  count: number;
  reports: NewsReportSummary[];
};

export type NewsClassificationMetrics = {
  label_count: number;
  accuracy: number;
  correct: number;
  macro_f1: number;
  macro_basis?: string;
  per_class: Record<string, {
    precision: number;
    recall: number;
    f1: number;
    support: number;
    predicted: number;
  }>;
  confusion_matrix: Record<string, Record<string, number>>;
};

export type NewsQualityEvaluation = {
  generated_at: string;
  metrics_available: boolean;
  eligible_label_count: number;
  stored_label_count?: number;
  excluded_non_independent_count?: number;
  distinct_labelers?: string[];
  small_sample_warning?: boolean;
  recommended_independent_labels?: number;
  metrics: null | {
    sentiment: NewsClassificationMetrics;
    category: NewsClassificationMetrics;
    materiality: {
      mae: number;
      max_absolute_error: number;
      within_0_2_count: number;
      within_0_2_rate: number;
    };
  };
  note?: string;
  disclosures?: string[];
};

export type NewsQualityQueueEvent = {
  event_id: string;
  provider_id: string;
  source_name: string;
  url?: string | null;
  source_url?: string | null;
  title: string;
  summary?: string;
  published_at: string;
  published_at_inferred?: boolean;
  published_at_clamped?: boolean;
  first_observed_at: string;
  fetched_via?: string;
};

export type NewsQualityQueueResponse = {
  generated_at: string;
  read_only?: boolean;
  labeler: string;
  algorithm_predictions_hidden: boolean;
  hidden_prediction_fields: string[];
  labeling_instructions?: string;
  pending_count: number;
  count: number;
  limit?: number;
  events: NewsQualityQueueEvent[];
};

export type NewsQualityLabel = {
  label_id: string;
  event_id: string;
  labeler: string;
  labeled_at: string;
  human_sentiment: string;
  human_category: string;
  human_materiality: number;
  notes?: string;
  independent_confirmed: boolean;
  algorithm_sentiment: string;
  algorithm_category: string;
  algorithm_materiality: number;
  algorithm_relevance?: number;
  algorithm_confidence?: number;
  [key: string]: unknown;
};

export type NewsQualityLabelResult = {
  generated_at: string;
  label: NewsQualityLabel;
  pending_count: number;
  algorithm_predictions_revealed: boolean;
  agreement: {
    sentiment_match: boolean;
    category_match: boolean;
    materiality_absolute_error: number;
  };
  trading_disclosure?: string;
  read_only?: boolean;
};

export type NewsTradingResearchEvent = {
  event_id: string;
  title: string;
  summary?: string;
  source_name?: string;
  url?: string | null;
  published_at: string;
  first_observed_at: string;
  effective_time: string;
  event_age_hours: number;
  category?: string;
  sentiment?: string;
  sentiment_score?: number;
  materiality?: number;
  relevance?: number;
  match_confidence?: number;
  heuristic_confidence?: number;
  review_required?: boolean;
  impact_score?: number;
  signed_score?: number;
  symbol_signed_score?: number;
  symbol_impact_score?: number;
  corrections_applied?: number;
  look_ahead_safe?: boolean;
};

export type NewsTradingResearchContext = {
  interface: string;
  phase: string;
  symbol: string;
  decision_time: string;
  window_start: string;
  window_hours: number;
  windows: {
    pre_entry_hours: number;
    during_position_hours: number;
    pre_exit_hours: number;
  };
  look_ahead_safe: boolean;
  read_only: boolean;
  triggers_provider_requests: boolean;
  advisory_context_only: boolean;
  connected_to_strategy_or_paper: boolean;
  paper_state_accessed: boolean;
  strategy_state_accessed: boolean;
  fixture_validated: boolean;
  event_count: number;
  events: NewsTradingResearchEvent[];
  events_truncated?: boolean;
  decision_context: {
    event_count: number;
    oldest_event_age_hours?: number | null;
    newest_event_age_hours?: number | null;
    mean_event_age_hours?: number | null;
    positive_event_count: number;
    negative_event_count: number;
    neutral_event_count: number;
    conflict_detected: boolean;
    net_signed_score: number;
    gross_impact_score: number;
    heuristic_confidence: number;
    calibrated_probability?: boolean;
  };
  aggregate?: Record<string, any>;
  score_method?: string;
  guard?: string;
  disclosures?: string[];
  integration?: string;
  generated_at?: string;
};

export type NewsSymbolScore = {
  symbol: string;
  match_type?: string;
  match_confidence?: number;
  matched_text?: string;
  signed_score: number;
  impact_score: number;
  heuristic_confidence: number;
  review_required?: boolean;
  components?: Record<string, number>;
};

export type NewsScoreInfo = {
  method?: string;
  calibrated_probability?: boolean;
  heuristic_only?: boolean;
  as_of?: string;
  effective_time?: string;
  visible_at_as_of?: boolean;
  age_hours?: number;
  recency_decay?: number;
  half_life_hours?: number;
  event: {
    signed_score: number;
    impact_score: number;
    sentiment_score?: number;
    materiality?: number;
    relevance?: number;
    classification_confidence?: number;
    visibility?: string;
    conflict?: boolean;
  };
  symbols?: NewsSymbolScore[];
  components?: Array<{ name: string; value: number; range?: string }>;
  formula?: Record<string, string>;
  disclaimer?: string;
};

export type NewsMatch = {
  symbol: string;
  confidence: number;
  match_type?: string;
  matched_text?: string;
  review_required?: boolean;
  explanation?: {
    rule?: string;
    context?: string;
    notes?: string[];
    matched_alias?: string;
    relationship?: string;
    ticker?: string;
    exchange?: string;
    ambiguous_symbol?: boolean;
    [key: string]: unknown;
  };
};

export type NewsEvent = {
  event_id: string;
  provider_id: string;
  source_name: string;
  source_url?: string | null;
  url?: string | null;
  title: string;
  summary?: string;
  published_at: string;
  published_at_ist?: string;
  published_at_inferred?: boolean;
  published_at_clamped?: boolean;
  first_observed_at: string;
  first_observed_at_ist?: string;
  effective_time?: string;
  effective_time_ist?: string;
  category: string;
  sentiment: string;
  sentiment_score: number;
  materiality: number;
  relevance: number;
  heuristic_confidence: number;
  review_required: boolean;
  primary_symbol?: string | null;
  sectors?: string[];
  scope?: string;
  is_duplicate: boolean;
  duplicate_of?: string | null;
  duplicate_reason?: string | null;
  symbols?: NewsMatch[];
  matches?: NewsMatch[];
  scores: NewsScoreInfo;
  explanations?: Record<string, any>;
  classification?: Record<string, unknown>;
  source_meta?: Record<string, unknown>;
  ai?: NewsAiStatus;
  fetched_via?: string;
  as_of?: string;
  visible_at_as_of?: boolean;
  corrections_applied?: number;
  look_ahead_safe?: boolean;
  score_disclaimer?: string;
};

export type NewsEventDetail = {
  as_of?: string;
  generated_at: string;
  event: NewsEvent;
  duplicates?: Array<{
    event_id: string;
    source_name: string;
    title: string;
    url?: string | null;
    published_at: string;
    first_observed_at: string;
  }>;
  corrections?: Array<{
    correction_id?: string;
    observed_at: string;
    source?: string;
    changes?: {
      changed_fields?: string[];
      [key: string]: unknown;
    };
  }>;
  duplicate_count?: number;
  correction_count?: number;
  disclosures?: string[];
};

export type NewsFeedResponse = {
  generated_at: string;
  as_of?: string;
  count: number;
  total: number;
  limit: number;
  offset: number;
  events: NewsEvent[];
  catalog?: NewsCatalog;
  score_method?: string;
  calibrated_probability?: boolean;
  disclosures?: string[];
};

export type NewsSymbolAggregate = {
  symbol: string;
  as_of?: string;
  event_count: number;
  positive_event_count: number;
  negative_event_count: number;
  neutral_event_count: number;
  raw_signed_score_sum: number;
  net_signed_score: number;
  gross_impact_score: number;
  conflict_detected: boolean;
  conflict_penalty_factor: number;
  heuristic_confidence: number;
  conflicting_event_ids?: string[];
  categories?: Record<string, number>;
  latest_event_at?: string | null;
  calibrated_probability?: boolean;
  contributions?: Array<Record<string, unknown>>;
  explanation?: Record<string, unknown>;
  disclaimer?: string;
  known_symbol?: boolean;
  [key: string]: unknown;
};

export type NewsSummaryResponse = {
  generated_at: string;
  as_of: string;
  window_hours: number;
  half_life_hours?: number;
  event_count: number;
  market?: Record<string, unknown>;
  symbols: NewsSymbolAggregate[];
  total_symbols?: number;
  conflicts?: Array<{
    symbol: string;
    net_signed_score: number;
    positive_event_count: number;
    negative_event_count: number;
    conflicting_event_ids?: string[];
  }>;
  focus?: NewsSymbolAggregate | null;
  known_symbols?: string[];
  score_method?: string;
  calibrated_probability?: boolean;
  disclosures?: string[];
};

export type NewsResearchResponse = {
  as_of: string;
  look_ahead_safe?: boolean;
  read_only?: boolean;
  triggers_provider_requests?: boolean;
  guard?: string;
  filters?: Record<string, unknown>;
  count: number;
  total_matching?: number;
  counts_by_symbol?: Record<string, number>;
  events: NewsEvent[];
  score_method?: string;
  calibrated_probability?: boolean;
  disclosure?: string;
  disclosures?: string[];
  integration?: string;
};

export type NewsImportResponse = {
  import: {
    import_id: string;
    imported_at: string;
    source_label: string;
    format: string;
    submitted_count: number;
    accepted_count: number;
    duplicate_count: number;
    rejected_count: number;
    summary?: Record<string, unknown>;
  };
  counts?: NewsCounts;
  disclosures?: string[];
};
