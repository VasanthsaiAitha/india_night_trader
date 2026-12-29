# Strategy research platform (Phase 5)

The [dated PAPER launcher](../testing/dec-29-pre-merge.md) shares one read-only provider across portfolios and stores the SQLite journal beside the session outputs.

Implemented and offline-tested on December 24, 2026, with further independent
verification on December 25–26, 2026. It is PAPER-only research infrastructure:
no broker SDK or order endpoint is reachable from the research, analytics,
reporting or independent PAPER modules, and no strategy is automatically
promoted from research to live trading or to another portfolio. Live-market
verification of an independent-mode PAPER session and contract-note charges
remain pending; recorded sessions, exports, setup inputs and process-restart
recovery have real-backend offline browser coverage.

## Evaluation modes and configuration

`strategy.evaluation_mode` is `shared` (default) or `independent`.

- **`shared`** preserves the existing automated PAPER behavior: one
  `DecisionEngine` book for all selected strategies under the legacy paper
  budget (`starting_cash`, `max_position`, `risk_per_entry`,
  `max_daily_loss`, `max_entries_per_day`, `max_concurrent_positions`).
  Shared mode rejects `strategy.portfolios` overrides.
- **`independent`** creates one isolated `DecisionEngine` book per selected
  strategy. Each book has its own virtual cash, open positions, simulated
  orders/fills, daily entry counter, daily realized P&L, loss halt, reserved
  capital, peak equity and maximum drawdown. Same-symbol positions may coexist
  across strategy books; books never share or pool virtual accounts.

Experimental independent defaults (`backend/execution/paper/independent.py`,
`INDEPENDENT_PORTFOLIO_DEFAULTS`) apply to each strategy unless overridden:

| Field | Default |
|---|---|
| `starting_capital_inr` | 100000.00 |
| `max_position_inr` | 25000.00 |
| `risk_per_entry_inr` | 1000.00 |
| `daily_loss_inr` | 2000.00 |
| `max_entries_per_day` | 5 |
| `max_concurrent_positions` | 2 |

Optional per-strategy overrides are `strategy.portfolios.<strategy>` with only
those six fields, positive finite INR amounts and integer counters 1–100.
Unknown fields, non-enabled strategies, shared-mode overrides and booleans in
money fields are rejected. Existing cutoffs (entry window 09:15–14:30 IST,
15:05 IST MIS cutoff, 15:15 IST close), adverse slippage and estimated charge
models are unchanged.

The dashboard `POST /api/strategy-research/config` path updates only the
`strategy` block of the saved PAPER setup through `DashboardPaper.update_strategy()`
and `validate_strategy_config()`. It is rejected with 409 while a paper session
is running/stopping and refuses to change an unsaved setup. No broker write path
exists.

## Isolated PAPER execution

`backend/execution/paper/independent_session.py` (`IndependentPaperSession`)
coordinates the per-strategy books and exposes the same `run_scan`,
`process_quotes`, `equity_paise`, `all_fills`, `all_closed_trades` and
`observe_equities` surface the controller needs. `StrategyPaperSessionController`
(`backend/execution/paper/controller.py`) selects the coordinator from
`strategy.evaluation_mode` and `resolve_portfolios()`.

Per update:

1. The controller fetches market data once (legacy synth/external or explicit
   read-only live provider; 6.5 s live pacing and HTTP 429/rate-limit cooldown
   are unchanged). There is no per-strategy market-data request.
2. `process_quotes()` freezes the validated quote mapping into an immutable
   snapshot (`MappingProxyType`) shared read-only by every strategy book.
   Shared mode also freezes its snapshot. Malformed/missing quotes are skipped
   and no price is fabricated. A fully rejected quote batch clears previously
   held marks so reports never mark positions using superseded bids.
3. For each strategy book in isolation: exit checks (stop, target, scheduled
   exit, MIS cutoff, strategy SELL) using current bids, then same-strategy BUY
   entries using current asks and that book's settings/counters, then equity
   observation. One scan (`run_scan`) is shared across all books; a signal
   action is evaluated at most once per scan generation per strategy/symbol/side.
4. Equity marking (`DecisionEngine.marked_equity_paise`) values open positions
   from the bid after modeled exit slippage and estimated exit fee; positions
   with no usable quote are carried at cost basis and never marked with an
   invented price. `unrealized_pnl_paise()` uses the same rule.
5. The report written by the controller and served by `/api/session` includes
   `strategy.evaluation_mode` and `strategy.portfolios.<strategy>` with
   isolated settings, cash, positions, performance, analytics/equity curve,
   open-position counts and a side-by-side comparison. Top-level cash/equity in
   independent reports are explicitly display-only sums, not a combined
   account. In shared mode the legacy report shape (`strategy.performance`,
   shared book as `portfolios.shared`) is preserved.

## Market-data health and provenance

One scan per update still reads completed candles (cached historical bars or
explicit live read-only 1-minute bars); no look-ahead or holdout access is
added. Market-data provenance recorded per session/symbol includes data source,
observation time, bar count, first/last bar timestamp, skipped/rejected rows,
cache-written/holdout-touched flags, rejection reason and error
(`research_market_data` table and `market_data` in reports/API). Missing or
invalid data stays explicit and produces rejections instead of fills.

## Decimal analytics (`backend/analytics/strategy_research.py`)

All monetary analytics convert integer paise with `decimal.Decimal`; no binary
float arithmetic is used for P&L, fees or capital. Completed closed round trips
are the unit of realized performance:

| Metric | Definition |
|---|---|
| `gross_pnl_inr` | Σ `(exit_price - entry_price) * quantity` over closed trades (embedded slippage is already in fill prices). |
| `fees_inr` | Σ `entry_fee + exit_fee` over closed trades, each counted once. |
| `net_pnl_inr` | Σ `gross_pnl - entry_fee - exit_fee`; slippage is never subtracted again. |
| `win_rate` | `winning_trades / total_trades` (net > 0 wins, net < 0 losses, net = 0 breakeven). |
| `average_win_inr` / `average_loss_inr` | Mean net P&L of winning / losing closed trades. |
| `profit_factor` | Σ winning net P&L / abs(Σ losing net P&L); unavailable without losing trades. |
| `expectancy_inr` | `net_pnl / total_trades`. |
| `return_pct` | `net_pnl / starting_capital * 100`. |
| `max_drawdown_inr` / `max_drawdown_pct` | Maximum peak-to-current decline across observed equity points, seeded with starting capital; requires at least two observations. |
| `fees_paid_inr`, `realized_pnl_inr`, `unrealized_pnl_inr` | Reported separately from closed-trade metrics when supplied from the book (including fees on still-open entries). |

Unavailable metrics are `null` with an explanatory entry in
`unavailable_metrics` (for example zero trades, no wins, no losses, zero
starting capital, fewer than two equity observations). `insufficient_evidence`
is true when there are no closed trades; `evidence_level` is `none`,
`limited` or `sufficient`.

`compare_portfolios()` compares each portfolio independently: no accounts are
combined and `promotion` is always `research_only_not_promoted`,
`auto_promoted` is false. If any portfolio lacks closed-trade evidence,
`ranking_withheld` is true and `ranking` is empty
(`comparison_status` is `no_portfolios`, `insufficient_evidence`,
`partial_insufficient_evidence` or `available`). A ranking, when available, is
ordering only and never promotes a strategy.

## Persistence (`backend/persistence/research_journal.py`)

Default database: `output/research/research.sqlite3` (separate from PAPER run
state, dashboard settings and the live journal). `ResearchJournal` is created
in `backend/main.py` lifespan and passed to `DashboardPaper` and the strategy
controller; each completed report snapshot is recorded automatically.

| Table | Contents / dedupe |
|---|---|
| `research_sessions` | One row per stable session id; classification, provenance, modes, outcome/completion status, config hash, strategies JSON and latest report JSON. |
| `research_reports_seen` | SHA-256 of canonical report payload; repeated identical reports dedupe without duplicating child rows. |
| `research_portfolios` | Per-session/strategy snapshot: settings, paise cash/realized/fees/equity/peak/drawdown, open positions, closed trades, performance/analytics JSON. |
| `research_trades` | Closed round trips keyed by deterministic `trade_key` (session, portfolio, strategy, symbol, dates, prices, quantity, exit reason). |
| `research_fills` | Simulated fills keyed by deterministic `fill_key` (session, portfolio, strategy, symbol, side, quantity, price, fee, timestamp). |
| `research_signals` | Observed signals keyed by deterministic `signal_key`, including side, confidence, entry/stop/target paise, reason, as-of/observed times, provenance and selection rank/score. |
| `research_rejections` | Deduped rejection/blocker records keyed by `rejection_key` with strategy, symbol, category and reason. |
| `research_equity` | Equity points keyed by `(session_id, portfolio, at)` in paise. |
| `research_market_data` | Per-session/symbol market-data provenance and health row. |
| `morning_report_exports` | Export metadata: export id, session, generated time, classification/completion, report SHA-256, JSON/CSV/HTML paths, section count and formats. |

Classification (`classify_report()`) distinguishes `synthetic_paper`,
`live_paper` (explicit live signal mode with strategy block),
`historical_cache_paper` and `historical_replay` (legacy report without a
strategy block). Completion is `running`, `complete`, `incomplete` or
`unknown`; anything other than `complete` is flagged incomplete. Repeated
writes to the same session update the snapshot but preserve previously
recorded trades/fills; distinct sessions are preserved and filterable. The
schema stores no credentials, tokens or real broker order identifiers. Read
methods tolerate a missing/empty database and never write.

## API (`/api/strategy-research/*`)

`backend/api/routes/strategy_research.py` is registered in `backend/main.py`
and accepts only the existing dashboard access controls (`require_dashboard`
for reads; `dashboard_json` same-origin + size-limited JSON for POSTs). All
responses set `Cache-Control: no-store`; typed Pydantic models live in
`backend/research/models.py`, logic in `backend/research/service.py`.
Errors map to 404 (unknown session/trade/export), 409 (session conflict),
422 (validation) and 503 (journal/storage failure) without leaking internals.

| Method and route | Purpose |
|---|---|
| GET `/api/strategy-research/config` | Effective strategy/evaluation configuration, defaults, per-strategy resolved settings and disclosures. |
| POST `/api/strategy-research/config` | Validate and update the saved PAPER strategy configuration (including `evaluation_mode` and `portfolios`). |
| GET `/api/strategy-research/status` | Live/saved session monitor: state, mode, scan, quote/data source, rejections count and per-strategy portfolios. |
| GET `/api/strategy-research/portfolios` | Persisted isolated portfolios for a session (latest by default). |
| GET `/api/strategy-research/portfolios/{strategy}` | One portfolio with metrics, trades, fills, equity curve and comparison row. |
| GET `/api/strategy-research/metrics` | Decimal metrics per portfolio plus comparison summary. |
| GET `/api/strategy-research/comparison` | Side-by-side comparison with insufficient-evidence handling and ranking withheld when evidence is insufficient. |
| GET `/api/strategy-research/equity-history` | Per-portfolio equity points. |
| GET `/api/strategy-research/trades` | Closed-trade explorer with strategy/symbol/exit-reason filters and limit. |
| GET `/api/strategy-research/trades/{trade_key}/explain` | "Why this trade?" explanation: matched signal, fills, related rejections, accounting formula, portfolio settings and disclosures. |
| GET `/api/strategy-research/signals` | Observed signals with filters. |
| GET `/api/strategy-research/rejections` | Rejection/blocker analysis by category, strategy and reason. |
| GET `/api/strategy-research/sessions` | Historical session list with classification/completion/live filters. |
| GET `/api/strategy-research/sessions/{session_id}` | Session detail with portfolios, equity, market data, rejection summary and optional report. |
| GET `/api/strategy-research/market-data` | Per-symbol market-data health and provenance. |
| POST `/api/strategy-research/reports/export` | Build the 15-section report and write new JSON/CSV/HTML files without overwriting prior exports. |
| GET `/api/strategy-research/reports` | Persisted export list. |
| GET `/api/strategy-research/reports/{export_id}` | One export record and download links. |
| GET `/api/strategy-research/reports/{export_id}/download/{fmt}` | Attachment download for `json`, `csv` or `html`. |

17 paths / 19 operations are added; no existing operation or path changed
semantics.

## Morning reports (`backend/reporting/strategy_morning.py`)

`build_morning_report()` produces `schema_version
strategy-research-morning-report-v1` with exactly 15 ordered sections:

1. `report_metadata` — metadata and provenance
2. `executive_summary` — session outcome, completion/incomplete reason
3. `session_configuration` — mode, signal mode, config and portfolio settings
4. `market_data_health` — per-symbol provenance/health
5. `selection_scan` — universe/screened/shortlisted/evaluated/rejected
6. `portfolio_configuration` — isolated per-strategy settings
7. `performance_metrics` — Decimal metrics and unavailable reasons
8. `strategy_comparison` — side-by-side comparison and disclosures
9. `open_positions` — positions by portfolio
10. `closed_trades` — completed round trips/trade ledger
11. `simulated_fills` — simulated order fills
12. `observed_signals` — strategy signals
13. `rejection_analysis` — rejections/blockers
14. `equity_and_drawdown` — equity curves and drawdown
15. `accounting_and_disclosures` — estimated charges, accounting policy, provenance, disclosures

JSON, CSV (15 section rows) and self-contained HTML include estimated charges,
provenance, PAPER-only/LIVE_AUTO-disabled disclosures and an explicit empty
`investment_recommendations` list. Incomplete sessions carry an explicit
banner/reason; missing data is marked unavailable and never fabricated.
`write_morning_report()` writes `morning_report.{json,csv,html}` into a new
unique directory `output/research/reports/<session_id>/<timestamp>-<digest>/`
(atomic writes, suffixing on collision) so prior exports are never overwritten.
Exports are recorded in `morning_report_exports`, survive restart and are
downloadable from the API/UI. When persisted `research_equity` rows are
available, report sections use that deduplicated journal history rather than
the in-memory report curve, so JSON, CSV and HTML exports reconcile with SQLite.

## Dashboard

The `STRATEGY RESEARCH` navigation section
(`dashboard/src/features/strategy-research/`) reuses existing React
components (`Card`, `Button`, `Select`) and adds no dependencies. It contains
eight areas: session configuration (`StrategyConfigPanel`), live strategy
monitor (`LiveStrategyMonitor`), side-by-side comparison
(`ResearchComparison`), visual analytics (`VisualAnalytics`), trade explorer
(`TradeExplorer`), "Why this trade?" decision transparency
(`TradeExplanation`), historical session explorer (`SessionExplorer`) and
market data health (`MarketDataHealthPanel`). `PaperSessionSetup.tsx` also
exposes `evaluation_mode` and independent portfolio fields for every strategy
row, including strategies newly added to a saved setup; submission still
applies overrides only to checked strategies.

Playwright (`dashboard/e2e/strategy-research.spec.ts`, 3 tests) verifies the
eight panels with mocked research API responses, form validation/save
semantics, filters/explain/export/download/session switching/market-data
health, explicit empty/insufficient-evidence states, and explicit backend 503
errors without fabricated data. `dashboard/playwright.config.ts` sets
`workers: 2` to avoid local parallel-load timeouts; `E2E_PYTHON` selects an
external venv when the worktree has none.

## Verification boundary and pending work

- **Implemented and offline-tested:** configuration, isolated books,
  immutable shared snapshot, Decimal analytics, SQLite persistence/dedupe,
  15-section reports, 19 API operations, UI build and new Playwright spec.
- **Browser verified (mocked API and real-backend offline):** Strategy Research
  UI flows in Edge Playwright, plus real FastAPI/SQLite recorded-session views,
  exports, independent-portfolio setup fields and a browser-driven backend
  process restart using synthetic fixtures.
- **Synthetic full-day coverage:** nine accelerated synthetic regimes exercise
  uptrend, downtrend, sideways, failed breakout with quote recovery, volatile,
  illiquid, wide spread, and MIS-cutoff recovery/missing quote paths through
  the real PAPER controller and disposable SQLite. An optional CLI profile
  reports elapsed time, row changes, database/checkpoint sizes and peak memory.
- **Synthetic wall-clock and fault verification (December 27, 2026):**
  one-hour and 6 h 15 min wall-clock soaks with `--symbols 5 --mode independent
  --regime failed_breakout` completed with `status: complete`, 0 database write
  failures, duplicate lease blocked and SQLite `quick_check=ok` on all samples
  (peak working sets 56.6 MiB / 69.4 MiB); the combined fault campaign validated
  `combined_day` (`complete`, 10 injected fault kinds) and `cutoff_missing`
  (expected `incomplete`, 2 open positions). See the [Phase 5.5
  evidence](../testing/phase-5-5-performance.md). These are synthetic fixture
  results, not broker or live-market evidence.
- **Pending verification:** a real live-market PAPER session in
  `evaluation_mode: independent` (before close, with full scan sequence),
  measured 6.5-second broker pacing and statement-backed actual charges;
  existing December 28 full-day PAPER configuration/run and December 4 holdout
  are untouched. LIVE_AUTO stays disabled and PAPER remains the default.

Set `NIGHT_TRADER_RESEARCH_ROOT` to place `research.sqlite3` and its exports in a dedicated directory. The prospective candle adapter admits minute candles after their one-minute interval completes. The controller discards stale strategy signals after a failed rescan and continues risk exits with accepted quotes. The controller checkpoints same-day positions and daily limits before publishing reports. See [PAPER checkpoint recovery](paper-checkpoint.md) and the [independent review](../testing/phase-5-independent-review.md).

### Remaining financial metrics

| Metric | Evidence and formula |
| --- | --- |
| Average holding seconds | Mean elapsed time between timezone-aware entry and exit. All trades in the sample need valid timestamps. |
| Longest win and loss streak | Closed trades ordered by exit timestamp, with deterministic ties by symbol, token and net P&L. Zero-net trades break both streaks. |
| Mean realized R | Average of each closed trade's net P&L divided by the positive planned risk recorded at entry. Planned risk is quantity times the difference between the slipped entry and the configured stop, plus modeled entry and stop-side charges used by the existing risk gate. |
| Capital utilization | Current deployed entry cost, including paid entry fees, divided by starting allocation. |
| Daily loss limit used | Positive magnitude of same-day net realized loss divided by the configured daily loss limit. A stop beyond the intended price can put usage above 100%. This current ratio can fall after a profitable exit while the daily halt remains latched. |

Percentages are returned in percentage points. Missing historical evidence stays unavailable. The existing realized return is based on closed trades. Unrealized P&L and marked equity are displayed separately. Broker-verified charges remain outside this model. The [review](../testing/phase-5-independent-review.md) records independent Decimal examples.
## PAPER operational health

The strategy controller records successful local operations and quote-batch outcomes as it runs. The existing research status endpoint projects those observations, and morning report metadata includes batch availability, interruption time, scan counts and local write failures. Reading status does not enter the market-data transport. The controller remains the sole owner of its worker and checkpoint.

See [request pacing and persistence](../testing/phase-5-5-performance.md) for the shared scheduler behavior and equity upsert changes.
