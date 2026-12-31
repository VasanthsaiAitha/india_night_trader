# Breaking News Intelligence (Phase 6)

## Phase 6.3 monitoring

The FastAPI lifespan polls the scheduler in a worker thread and waits for an in-flight tick on shutdown before releasing its SQLite lease. A heartbeat renews the lease during long ticks. Pause and disable preserve lease ownership until shutdown or expiry, so a rapid resume cannot start a second worker while the first is finishing. Tasks consult persisted controls at task start. A stale lease permits takeover and old unfinished runs are marked abandoned. Daily reports can retry a failed run within the scheduling window. Late premarket reports cap their data cutoff at the configured market open.

The scheduler uses the code-owned provider permission gate before refresh. Its dashboard status distinguishes permission blocks from disabled or paused operation. Reports reconstruct stored events at the requested cutoff. Bounded candidate selection orders by immutable first observation. Research reads the event rows, matches and correction history from a single SQLite snapshot. Quality labels are operator-provided and the labeling queue omits the model's classification. Trading research reads from the news database and accepts a decision time and window. News has no strategy or execution integration.

The Phase 6.3 routes use the existing same-origin loopback dashboard control and return `Cache-Control: no-store`.

| Route group under `/api/news` | Purpose |
| --- | --- |
| `/permissions` | Read the code-owned permission gate and evidence |
| `/scheduler` | Read health and recent runs. POST settings, activate, pause, resume, disable or tick under this path |
| `/alerts` | List and filter alerts, inspect counts, edit preferences and acknowledge, dismiss or reopen |
| `/reports` | List, generate and read saved premarket, intraday and end-of-day reports |
| `/quality` | Get the blind queue, submit a label and review agreement |
| `/trading-research/context` | Query a read-only symbol decision window at an explicit time |

See the [operator runbook](../guides/news-monitoring-runbook.md) and [provider permission matrix](../guides/news-provider-permissions.md).

Implemented and offline-tested on branch `feature/news-intelligence` (December 28, 2026). News intelligence is **research context only**. It never imports strategy, broker, order or execution modules, its scores are deterministic heuristics (not validated probabilities) and no news score can affect PAPER signals, entry/exit rules, risk limits or order placement. PAPER remains the default and `LIVE_AUTO` remains disabled. The deterministic engine works with no AI and no paid, authenticated or cloud dependency.

## Boundaries and modules

`backend/news/` depends only on the standard library, `httpx` and shared core helpers (`backend.core.market_time`, `backend.core.paths`). `backend/persistence/news_journal.py` and `news_schema.py` own a separate SQLite database. `backend/api/routes/news.py` reuses the existing dashboard loopback/header/origin checks. The architecture suite enforces that `backend.news` does not import trading or HTTP layers and that trading packages never import `backend.news`.

| Module | Responsibility |
| --- | --- |
| `backend/news/__init__.py` | Constants `RULESET_VERSION = "news-rules-v2"`, `SCORE_METHOD = "deterministic_heuristic_v1"`. |
| `backend/news/config.py` | `NewsSettings.from_env()` environment configuration with bounded numeric parsing. |
| `backend/news/providers.py` | Four verified free RSS providers, conditional HTTP fetcher (`NewsHTTPFetcher`), bounded RSS/Atom parser (`parse_feed`), `Retry-After` parsing and sanitized `ProviderFetchError`. |
| `backend/news/text.py` | Plain-text sanitization (HTML stripping, entity handling, length caps), URL normalization and dedupe keys, title tokenization/`titles_near_duplicate`, timezone-aware timestamp parsing and UTC ISO helpers. |
| `backend/news/grouping.py` | Contract announcement identity, amount normalization and conservative cross-provider grouping. |
| `backend/news/matching.py` | `DEFAULT_UNIVERSE` (81 NSE symbol profiles), `SymbolMatcher`, `match_symbols()`, ambiguity guards, `known_symbols()`. |
| `backend/news/classification.py` | Deterministic category/sentiment/materiality/scope/sector ruleset `classify_event()` with evidence-bearing explanations and negation handling. |
| `backend/news/scoring.py` | `compute_scores()`, `recency_decay()`, `event_effective_time()`, `event_visible_at()`, `aggregate_events_for_symbol()`, `aggregate_market()`. |
| `backend/news/ai.py` | Optional `NewsAnalyzer` abstraction: default `NullAnalyzer`, loopback-only `LocalHTTPAnalyzer`, strict schema validation and sanitized prompt payload. |
| `backend/news/formatting.py` | Shared event serialization, heuristic disclosures and `LOOK_AHEAD_GUARD`. |
| `backend/news/research.py` | `ResearchService`, `normalize_symbol()`, `reconstruct_event_at()`: read-only point-in-time event and symbol queries. |
| `backend/news/service.py` | `NewsService`: refresh orchestration, cooldowns, ingestion, dedupe, corrections, authorized imports, status/feed/detail/summary and research access. |
| `backend/persistence/news_schema.py` | SQLite schema version 1 for news tables and indexes. |
| `backend/persistence/news_journal.py` | `NewsJournal`: read-only and writable connections, transactional writes, corrections, provider/run/import audit, research and summary candidates, retention pruning. |
| `backend/api/routes/news.py` | Authenticated loopback HTTP routes under `/api/news/*`, error mapping and `Cache-Control: no-store`. |
| `dashboard/src/features/news-intelligence/` | `NEWS INTELLIGENCE` dashboard section (`NewsIntelligence.tsx`, `types.ts`, `news-intelligence.css`). |

## Data flow

```mermaid
flowchart LR
  RSS["Public RSS feeds (ET, Mint, CNBC-TV18, RBI)"] --> FETCH["NewsHTTPFetcher"]
  IMPORT["Explicit POST /api/news/import"] --> SERVICE["NewsService"]
  FETCH --> SERVICE
  SERVICE --> SANITIZE["Sanitize + dedupe + corrections"]
  SANITIZE --> MATCH["SymbolMatcher"]
  SANITIZE --> CLASSIFY["Deterministic classification"]
  CLASSIFY --> SCORE["Heuristic scoring + decay"]
  MATCH --> STORE[("output/news/news.sqlite3")]
  SCORE --> STORE
  SERVICE -. optional loopback .-> AI["LocalHTTPAnalyzer (disabled by default)"]
  STORE --> API["Read-only /api/news/* + research interface"]
  API --> UI["NEWS INTELLIGENCE dashboard"]
```

## Providers

Only public, free feeds verified live on December 28, 2026 are registered. Built-ins use headlines and excerpts only with attribution and source link-out. No paywall bypass, authenticated scraping or automated NSE collection exists.

| ID | Name / source | Feed URL | Min interval | Max items | Notes |
| --- | --- | --- | --- | --- | --- |
| `et_markets` | Economic Times Markets | `https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms` | 300 s | 100 | Live HTTP 200 XML; 50 items observed. ET RSS page permits personal feed use; attribution and link-out. |
| `mint_markets` | Mint Markets (LiveMint) | `https://www.livemint.com/rss/markets` | 180 s | 80 | Live HTTP 200 XML; 35 items observed with localized (French-locale) `pubDate`. `robots.txt` permits feed paths. |
| `cnbc_markets` | CNBC-TV18 Markets | `https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml` | 180 s | 150 | Live HTTP 200 XML; feed returned 200 items, parser capped at 150 with `truncated_count`. `robots.txt` permits the feed path. |
| `rbi_press` | RBI Press Releases | `https://www.rbi.org.in/pressreleases_rss.xml` | 180 s | 50 | Live HTTP 200 XML; 10 items observed. Naive timestamps are interpreted as IST. |

Excluded sources: Business Standard and Moneycontrol returned HTTP 403 during live checks; NSE terms prohibit systematic/automated collection; the PIB RSS URL redirected to a Hindi feed and was not registered.

All enabled providers are fetched on an explicit `POST /api/news/refresh`. Fetch safeguards:

- Fixed identifying user agent and RSS/Atom `Accept` header; timeouts and maximum response bytes from settings; redirects are not followed; DNS/connection failures are sanitized.
- Feed parsing strips HTML to plain text, bounds title/summary/label/URL lengths, rejects `DOCTYPE`/`ENTITY` declarations, accepts RSS and Atom link forms, caps items per provider and records rejected/truncated counts.
- Conditional GET stores `ETag`/`Last-Modified`; HTTP 304 preserves cached validators, counts as provider success (`not_modified`) and starts the normal minimum interval.
- Provider minimum intervals prevent repeated requests. Failure backoff is `max(60, min_interval) * 2 ** min(consecutive_failures_before, 4)` capped at 3600 s; a bounded `Retry-After` (maximum 86,400 s) overrides it. Provider cooldown skips (`skipped_cooldown`) do not fail the run.
- A global refresh cooldown (default 60 s) applies after runs that actually touched the network (`ok`, `not_modified` or `error` provider status). An in-process lock rejects concurrent refreshes with 409; an active cooldown returns 429 with `Retry-After`.
- Retention pruning removes events older than `retention_days` (default 120) on each refresh.

## Storage

SQLite database path defaults to `output/news/news.sqlite3` and is isolated from PAPER state, dashboard settings, research and the live journal. Schema version is stored in `news_meta`; all timestamps are UTC ISO-8601 strings.

| Table | Contents |
| --- | --- |
| `news_meta` | Schema version and metadata key/values. |
| `news_events` | One row per provider item (`event_id = "nw_" + sha256(provider_id + "\x00" + external_id)[:24]`). Stores source, sanitized title/summary/url, `published_at`, `published_at_raw`, `published_at_inferred`, `published_at_clamped`, `first_observed_at`, `last_observed_at`, `last_updated_at`, `content_hash`, `url_key`, `title_key`, dedupe fields (`is_duplicate`, `duplicate_of`, `duplicate_reason`), classification fields, `classification_json`, `score_json`, `explanations_json`, `source_meta_json`, supplementary `ai_json` and `fetched_via`. |
| `news_symbol_matches` | Primary key `(event_id, symbol)` with match confidence, type, matched text, `review_required` and explanation JSON. |
| `news_corrections` | Append-only change history: `correction_id`, `event_id`, `observed_at`, `previous_hash`, `new_hash`, `changes_json` (before/after snapshots) and source. |
| `news_providers` | Per-provider health: last attempt/success/error/status, cached ETag/Last-Modified, `next_allowed_at`, consecutive failures, last item/rejected/truncated counts and run ID. |
| `news_ingest_runs` | Run audit: timestamps, trigger, status (`ok`, `partial`, `error`, `cooldown`, `no_providers`), per-provider report JSON and aggregate counts. |
| `news_imports` | Operator-authorized import audit: `import_id`, `imported_at`, `source_label`, `authorization_note`, format, content SHA-256, submitted/accepted/duplicate/rejected counts and summary. |

Timestamps and revisions:

- `published_at` comes from the feed/import when present. If no publication time exists, it is set to observation time with `published_at_inferred = true`. A publication time later than the observation time is clamped to observation time with `published_at_clamped = true`.
- Same-source unchanged refetch (same `content_hash`) only advances `last_observed_at` (counted `unchanged`). Changed title/summary/url/source/publication writes a `news_corrections` row with before/after snapshots before updating the event (counted `updated`).
- Cross-source duplicates: exact normalized title key, exact normalized URL key, or near-duplicate title (token Jaccard similarity ≥ 0.9 within the configurable 14-day window) stores the row with `is_duplicate = 1`, `duplicate_of = <primary event_id>` and `duplicate_reason` (`same_title_key`, `same_url_key`, `near_duplicate_title`). Duplicate rows are kept for provenance and excluded from feed defaults, summary aggregates and symbol scoring. Version 2 also groups cross-provider contract awards using publication proximity, issuer identity, comparable amounts and shared descriptions. Near-title matches are restricted for structured events, and exact-title matches require proximity. No database schema migration is required. Existing rows and corrections keep their saved labels. The canonical source remains while retained sources depend on it.

## Symbol matching

`SymbolMatcher` uses a curated 81-profile NSE universe (`DEFAULT_UNIVERSE`) covering large caps, operators and watchlist names, with aliases/ticker aliases. Examples: `RELIANCE` (Reliance Industries, RIL), `IDEA` (Vodafone Idea, flagged ambiguous), `ITC` (ITC Limited, flagged ambiguous), `LT` (Larsen & Toubro, L&T), `YESBANK` (Yes Bank, alias YES, flagged ambiguous), `M&M` (Mahindra & Mahindra). Short plain-word aliases under 4 alphanumeric characters are skipped, while punctuation aliases such as `L&T` are retained.

Rules, strongest first (confidence is deterministic rule strength, never a probability):

| Rule | Match type | Confidence | Review |
| --- | --- | --- | --- |
| Exchange-qualified ticker (`NSE: RELIANCE`, `$RELIANCE`, `RELIANCE.NS`/`.BO`) | `exchange_qualified_ticker`, `cashtag_ticker`, `exchange_suffix_ticker` | 0.95 | No |
| Company name / alias phrase (case-insensitive) | `company_phrase` | 0.92 | No |
| Uppercase standalone ticker token | `uppercase_ticker_token` | 0.86 normal | No |

Ambiguous uppercase-token policy:

| Token | Confidence | `review_required` |
| --- | --- | --- |
| `ITC` | 0.80 | No |
| `LT` | 0.68 | Yes |
| `IDEA` | 0.66 | Yes |
| `YES` | 0.64 | Yes |
| Any other uppercase ticker of a profile marked `ambiguous` | 0.68 | Yes |

Lowercase/title-case or mixed-case guarded tokens (`itc`, `Idea`, `yes`, `lt`) are never assigned; they are returned as unassigned `guarded_mentions` with reason `ambiguous_short_ticker_weak_context` and required context, and set the event `review_required` flag. Title position and surrounding language supply relationship context. Roles include primary and secondary subject, parent, subsidiary, counterparty, sector exposure and uncertain. A vetted two-word affiliate alias can supply a parent relationship without attributing the article to the parent's symbol score. Stored relationship evidence is in the match explanation JSON. Contextual title-case brand matching requires local equity language. Named affiliate and publisher-disclosure contexts are guarded. All assigned matches are stored in `news_symbol_matches`.

## Deterministic classification and scoring

`classify_event()` runs keyword/taxonomy rules with ruleset `news-rules-v2` and no AI dependency. Categories: `earnings`, `capital_action`, `orders_contracts`, `mna_stake`, `regulatory_legal`, `management_board`, `analyst_rating`, `product_operations`, `macro_policy`, `market_commentary`, `general`. Sentiments: `positive`, `negative`, `neutral`, `mixed`. Scopes: `company` when a symbol matched, otherwise `sector` when sector keywords matched, otherwise `market`.

- **Category:** title hits weigh double summary hits; highest score wins with fixed category tie-break order; evidence hits and scores are stored in explanations.
- **Sentiment:** business-specific terms carry positive or negative weights. The engine records separate price-direction evidence, contextual risk and tentative language. Evidence within negated, historical or tentative clauses contributes no weight. Specific event terms handle contract awards and cancellations, loss reduction, earnings comparisons, reported cyber incidents and management changes. Ordinary capital actions retain their category without an automatic positive label. The score is `(positive_weight - negative_weight) / (positive_weight + negative_weight + 2.0)`, with a mixed label for strong balanced evidence. The API surfaces the ruleset and stored term evidence.
- **Materiality:** `category_base + min(0.25, keyword boosts) + min(0.12, |sentiment_score| * 0.18)`, clamped to `[0.02, 1.0]`. Numeric percentages add a 0.05 boost if not already present.
- **Heuristic confidence:** `0.5 * category_confidence + 0.5 * sentiment_confidence`, in `[0, 0.90]`; stored as `heuristic_confidence` for ranking/explanation only (`calibrated_probability: false`).
- **Relevance:** max symbol match confidence when matched; otherwise 0.50 for sector scope and 0.35 for market scope.

Scoring (`deterministic_heuristic_v1`):

- Effective time is `max(published_at, first_observed_at)`; recency decay is `0.5 ** (age_hours / 24.0)` (half-life 24 hours, `0` before effective time).
- Event signed score: `round(100 * sentiment_score * materiality * relevance * recency_decay, 2)`; impact is `abs(signed)`.
- Per-symbol signed score: `round(100 * sentiment_score * materiality * match_confidence * recency_decay, 2)`; per-symbol heuristic confidence is `classification_confidence * match_confidence`.
- Symbol aggregate over a window (default 72 hours, 1–720): sums decayed per-symbol signed scores of primary visible events visible at `as_of`; if at least one strong positive and one strong negative event coexist (`|sentiment_score| >= 0.15` and `materiality >= 0.25`), conflict is flagged and the net signed score is dampened by `0.5`. Contributions and formula explanations are included.
- Market aggregate applies the same conflict dampening across visible primary events and reports counts/signed sums by category and sentiment.
- `compute_scores()` uses an explicit event `relevance` when present, otherwise the maximum match confidence (with the scope fallback above). Scores, labels and formulas are returned with `calibrated_probability: false` and a disclaimer. They are heuristics for research prioritization, not validated probabilities, expected returns or trading signals.

## Optional local AI analysis

AI is disabled by default (`NullAnalyzer`). When `NIGHT_TRADER_NEWS_AI_ENABLED` is true, `LocalHTTPAnalyzer` accepts only a loopback HTTP(S) URL (`127.0.0.1`, `localhost` or `::1`; no credentials in URL; explicit path) and a configured model name, using an Ollama-compatible `POST /api/generate` JSON payload. Configuration errors fall back to `NullAnalyzer` with the error shown in status.

- The prompt contains only sanitized title, summary, source name and publication time (`clean_title`/`clean_summary`/`clean_label`); no credentials, account data, journals, positions or environment values are sent. Instructions treat article text as untrusted data.
- Responses are size-capped and must parse to a JSON object with exactly `category`, `sentiment`, `materiality` (finite 0–1 number, not boolean) and `rationale` (plain text, max 500 chars). Any shape/schema/network/timeout error is recorded as a failure and deterministic heuristics remain authoritative.
- AI runs at most `ai_max_items_per_refresh` items per ingest (default 8; duplicates and exhausted budget are skipped with a recorded note). The result is stored as supplementary `ai` evidence with `applied_to_scores: false` and never overwrites deterministic fields.
- The local HTTP analyzer is mock-tested only; a live local model endpoint has not been verified. `status` reports `live_verified: false`.

## Point-in-time research interface

`ResearchService` and `backend/api/routes/news.py` provide read-only, look-ahead-safe research queries. They never trigger provider network requests and are not connected to strategies, backtests or execution. An `as_of` timestamp with an explicit UTC offset (for example `2026-12-28T16:00:00Z` or `+05:30`) is required; naive timestamps are rejected with 422.

- Visibility requires `published_at <= as_of AND first_observed_at <= as_of`. Effective time is `max(published_at, first_observed_at)`. The HTTP fetcher captures the receipt clock after reading the response body and before parsing. Provider minimum intervals and failure backoff use response timing. For legacy provider rows where observation equals a recorded refresh start, queries within that run wait until its recorded finish. This upper bound preserves the raw timestamps and also guards legacy corrections within the run. Missing run logs cannot recover receipt time.
- Corrections observed after `as_of` are reverted to their stored before snapshots (`reconstruct_event_at()`); `corrections_applied` counts reverted corrections. Duplicate status is re-evaluated after reconstruction.
- Stored symbol matches are used without applying a later instrument universe or later quotes; filtering by symbol/category/horizon is applied on the reconstructed event.
- Horizon filtering uses effective time within `as_of - horizon_hours`; symbol summaries use the same visibility/reconstruction rules and conflict dampening. Imported records use import time as `first_observed_at`.
- Research responses omit post-`as_of` metadata (`external_id`, `source_meta`, `published_at_raw`) and include `look_ahead_safe: true`, `read_only: true`, `triggers_provider_requests: false`, the guard text and disclosures.

## HTTP API

All routes call `require_dashboard` (loopback client/host, `X-Night-Trader-Dashboard: 1`, same-origin POST) and return `Cache-Control: no-store`. Every GET route is read-only and never contacts providers. Errors: `NewsNotFound` → 404; `NewsCooldownError` → 429 with `Retry-After`; `NewsConflictError` → 409; `NewsAuthorizationError` → 403; `ValueError`/`TypeError`/`KeyError` → 422 with the validation message; SQLite/OS errors → 503 `"News storage is temporarily unavailable."`; unexpected errors are logged server-side and return a generic 503.

| Method and path | Behavior |
| --- | --- |
| GET `/api/news/status` | Schema/ruleset/score method, counts, provider health/config, refresh cooldown, last/recent runs, last/recent imports, settings, catalog, AI policy and disclosures. |
| GET `/api/news/feed` | Stored events with `symbol`, `category`, `sentiment`, `provider_id`, `scope`, `include_duplicates`, `since`/`until` (filter on `published_at`), `limit` (1–500) and `offset`; returns `filters`, top-level `limit`/`offset`, `count`, `total`, formatted events, catalog and disclosures. |
| GET `/api/news/events/{event_id}` | Full event with explanation evidence, duplicate rows linked to it and recorded corrections; 404 when unknown. |
| GET `/api/news/summary` | Current snapshot aggregate for `window_hours` (default 72, 1–720): market aggregate, scored symbol aggregates sorted by score, conflicts, optional `symbol` focus and known symbols. |
| POST `/api/news/refresh` | Runs the explicit refresh across enabled providers; returns the run report plus updated status. Cooldown → 429; concurrent refresh → 409. |
| POST `/api/news/import` | Operator-authorized import (`authorized: true`, `source_label`, `authorization_note`, `records`/`csv`/`content`, max 500 records). Imports use provider ID `authorized_import`, count as their own audit record and create no ingest run. |
| GET `/api/news/research/events` | Look-ahead-safe visible events at `as_of` with optional `symbol`, `category`, `horizon_hours` (0–8760), `include_duplicates` and `limit`. |
| GET `/api/news/research/symbols/{symbol}` | Look-ahead-safe point-in-time symbol aggregate and events at `as_of` with `window_hours` (1–720) and `event_limit`. |

## Dashboard

The dashboard adds a **News Intelligence** navigation view rendering `NEWS INTELLIGENCE` (`dashboard/src/features/news-intelligence/NewsIntelligence.tsx`). It reuses existing React components/CSS conventions and adds no dependencies. Sections:

- **News Intelligence overview:** persistent disclosures, deterministic ruleset/score method/calibrated-probability status, AI policy, refresh cooldown, counts (primary events, 24h events, symbol-matched, symbols covered, duplicates, all stored rows), explicit **Refresh news feeds** button and status/error alert.
- **Provider health:** enabled providers with attribution, verification note, source/terms links (`rel="noopener noreferrer"`), health/status, item counts, cached validator indicator, cooldown/failure info, plus the latest refresh run's per-provider results.
- **Symbol summary and conflicts:** window selector (24/72/168 hours), window event count, market net signed score and conflict, conflict alerts, and a per-symbol table (net score, conflict with dampening, positive/negative counts, heuristic confidence, latest event); selecting a symbol focuses it.
- **News feed:** filters for symbol, category, sentiment, provider, scope and include-duplicates, count display, attribution header, and a table of events with source link-out, timestamps/flags (`time inferred`, `future clamped`, `review`, `duplicate`), category/sentiment, symbols, heuristic score and an **Explain event** button.
- **Event explanation:** selected event detail with classification evidence (category scores/hits, sentiment formula/hits/negation rule, materiality, confidence, scope/sectors), symbol matching evidence and guarded ambiguous mentions, score formula/components, optional AI record, dedupe/correction provenance and disclosures.
- **Point-in-time news research:** as-of local input converted to explicit UTC, symbol/category/horizon filters, guard text, visible events table and symbol aggregate metrics; client-side validation and explicit API alerts, with no provider requests.

The Playwright harness (`dashboard/playwright.config.ts`) starts the backend with an isolated research state and sets `NIGHT_TRADER_NEWS_ROOT` under the test state and `NIGHT_TRADER_NEWS_PROVIDERS=none`, so browser tests never touch live feeds or production journals.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `NIGHT_TRADER_NEWS_ROOT` | repository `output/news` | Directory containing `news.sqlite3`. |
| `NIGHT_TRADER_NEWS_PROVIDERS` | all four built-ins | Comma-separated built-in provider IDs; empty means defaults; `none` disables all providers. Unknown IDs are ignored. |
| `NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS` | `60` | Global refresh cooldown (0–86400). |
| `NIGHT_TRADER_NEWS_TIMEOUT_SECONDS` | `10` | Provider/HTTP timeout (2–60). |
| `NIGHT_TRADER_NEWS_MAX_FEED_BYTES` | `2500000` | Maximum feed response bytes (10000–20000000). |
| `NIGHT_TRADER_NEWS_RETENTION_DAYS` | `120` | Event retention pruning window (1–3650). |
| `NIGHT_TRADER_NEWS_DEDUPE_NEAR_WINDOW_DAYS` | `14` | Near-duplicate comparison window (1–90). |
| `NIGHT_TRADER_NEWS_AI_ENABLED` | `0` | Enables the optional loopback analyzer. |
| `NIGHT_TRADER_NEWS_AI_URL` | `http://127.0.0.1:11434/api/generate` | Loopback-only analyzer endpoint. |
| `NIGHT_TRADER_NEWS_AI_MODEL` | empty | Required model name when AI is enabled. |
| `NIGHT_TRADER_NEWS_AI_TIMEOUT_SECONDS` | `20` | AI request timeout (1–120). |
| `NIGHT_TRADER_NEWS_AI_MAX_ITEMS_PER_REFRESH` | `8` | AI item budget per ingest (0–50). |

## Verification and limitations

- Deterministic classification, matching, scoring, persistence, service orchestration, research reconstruction, API validation/authorization/errors, architecture isolation and the dashboard are covered by offline tests with fake fetchers/analyzers and temporary SQLite databases; see [test results](../testing/test-results.md) for exact counts.
- Live Phase 6.1 verification recovered the four-provider browser refresh, journal, research API results and dashboard screenshots. Phase 6.2 was exercised offline on the saved feeds and synthetic fixtures. No live local AI endpoint was verified; `LocalHTTPAnalyzer` is mock-tested only.
- Scheduled refresh is permission-blocked for every built-in provider. Manual refresh remains an explicit operator action with cooldown and backoff.
- Symbol matching uses a curated 81-symbol NSE universe, not the full listed universe. Ambiguous tokens/flags should be reviewed in the explanation panel.
- Heuristic sentiment/materiality labels are keyword-based and not calibrated or validated against returns; news content is untrusted external input and may be incomplete, duplicated or corrected by sources (corrections are preserved as append-only history).
- Imported records require explicit operator authorization and are attributed to `authorized_import`; no external news text is executed or interpreted as instructions.

## Integration with Strategy Research

The dashboard exposes separate Strategy Research and News Intelligence views. The application lifespan starts the news worker with its own SQLite journal. On a fresh journal, disabled scheduler polls perform no provider collection. The scheduler checks the code-owned permission matrix before automated retrieval. The earlier operator-initiated refresh path uses its own provider configuration. For offline startup, set `NIGHT_TRADER_NEWS_PROVIDERS=none` and use an isolated `NIGHT_TRADER_NEWS_ROOT`.

Architecture tests prevent trading packages from importing news and prevent the news domain from importing trading or HTTP layers. The News Intelligence research results flow through the news API and dashboard. Independent PAPER books, strategy evaluation and broker authorization use their existing data paths.
# Post-session evaluation boundary

The shadow evaluator consumes completed PAPER report files and queries the existing point-in-time news research service using their entry timestamps. The dependency is one-way. The PAPER engine neither calls the evaluator nor reads its reports. The dashboard reads derived JSON locally. See the [evaluation runbook](../guides/news-shadow-evaluation.md) for scope and prerequisites.
