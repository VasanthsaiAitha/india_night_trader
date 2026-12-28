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
  disclosures?: string[];
  integration?: string;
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
