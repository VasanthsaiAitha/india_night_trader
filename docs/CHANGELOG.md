# Changelog

## Market and sector intelligence audit

- Add a disabled-by-default historical research dashboard and four-mode comparison over dated local inputs. Restore the merged TejHQ baseline and verify the intelligence routes with synthetic evidence.

## TejHQ historical market data pilot

- Import authorized local dated NSE snapshots into an isolated pre-holdout store using historical ISINs and EQ series. Apply supported corporate actions using their observed availability date and report missing symbol-sessions.
- Add a read-only Market Data dashboard view and six loopback-protected endpoints. Automated TejHQ collection remains disabled pending exchange rights review.

## Ranked admission review follow-up

- Preserve scan evaluation order separately from rank so the dashboard can compare first-eligible and ranked admission. Older snapshots require a new scan for this comparison.
- Report promotions and displacements per decision cycle so a trade admitted later under the other policy remains visible.

## Point-in-time replay

- Preserve candidate and scan timestamps, enforce replay horizons, and carry positions and daily entries independently for each admission policy.
- Adjust daily prices per candle using actions effective and available by the requested horizon. Migrate legacy action availability and repair identity intervals.

## Development checkpoint audit

Reconciled the January 1 discovery audit to 591 BUY rows, inventoried the pending work, and recorded independent regression results and outstanding research gates. Fixed daily pipeline audit run ID collisions when repeated imports start within the same clock tick.

[Independent checkpoint review](testing/development-checkpoint-2027-01.md)


## Intelligent Dynamic Stock Selection (Shadow)

Added an optional research-only dynamic stock scanner and shadow evaluation over the eligible dated NSE equity universe: staged filtering (master eligibility → cached daily evidence with budget affordability and modeled expenses → budgeted optional intraday evidence → scoring), explainable per-factor rankings with missing-information reporting, deterministic ORB/Momentum/VWAP suitability, isolated JSON snapshots under `output/dynamic-selection/`, authenticated `/api/dashboard/dynamic-selection` routes and a Dynamic Selection dashboard panel with budget scenarios and fixed-vs-dynamic comparison. The fixed 14-symbol baseline, trades, positions, risk limits, orders and the Entry Validation Shadow are unchanged; scores are rankings, not profit probabilities; NO SUITABLE STOCKS is a valid outcome. Includes the January 1 discovery audit (four-symbol trade concentration traced to entry-admission limits, not data coverage). 40 new offline regressions. [Architecture](architecture/dynamic-selection.md) · [Guide](guides/dynamic-selection.md) · [Audit](testing/discovery-audit-2027-01.md)

Added opt-in PAPER Entry Validation Shadow evidence, restart recovery, authenticated journal reads and a Strategy Research dashboard comparison for freshness, stop/target validity, cooldowns and modeled costs. [Operator guide](guides/entry-validation-shadow.md)

Added post-session news shadow evaluation, blind review queue export and a local comparison panel.

## Phase 7.1 · PAPER audit and observability

Added offline reconciliation, per-fill decision age, first-observed scan timestamps, bounded live HTML publication, write-stage timings, a read-only clock probe and standalone session monitor. Added regression coverage for missing cutoff quotes, restart, multi-portfolio exits, slow rendering and cash reconciliation. [Audit](testing/phase-7-dec-30-trade-audit.md)

## Phase 7 · Execution reliability

- Separate live PAPER candle scanning from the portfolio decision loop, reserve time before cutoff and report unresolved exposure when quotes are missing.
- Serialize and prioritize PAPER REST transport with deadline rechecks and Retry-After cooldown. Add an opt-in Kotak SFeed cache, research-only diagnostics and shadow trade candles.
- Show feed state, pacing, processing and unresolved position health in Strategy Research. [Execution reliability](architecture/execution-reliability.md)

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](testing/news-live-verification.md) and [quality evaluation](testing/news-quality-evaluation.md).

## December 29, 2026 — Strategy Research integration

- Integrated the independent PAPER portfolios, recovery, health telemetry and research dashboard into `main`. Preserved the dated Windows supervisor fix with separate stdout and stderr capture and native exit-code checking.
- Recorded the [December 29 PAPER closeout](testing/dec-29-pre-merge.md#december-29-closeout-and-merge), including the outstanding quote gap, cutoff delay and pacing discrepancy.

- The dated PAPER launcher supports independent portfolios, an explicit local credential source, a per-run research journal, timing telemetry and morning exports with an optional shared baseline.

## December 28, 2026 - Breaking News Intelligence (Phase 6)

- **Isolated research package and persistence (`backend/news`, `backend/persistence/news_*.py`):** new `output/news/news.sqlite3` journal (configurable via `NIGHT_TRADER_NEWS_ROOT`) with schema version 1 in `news_meta` and tables `news_events`, `news_symbol_matches`, `news_corrections`, `news_providers`, `news_ingest_runs` and `news_imports`. Stores `published_at` (raw/inferred/clamped flags) and `first_observed_at`; same-source unchanged refetches only advance `last_observed_at`, changed content appends before/after snapshots to `news_corrections`, and cross-source duplicates remain stored with `is_duplicate`/`duplicate_of`/`duplicate_reason` for provenance while excluded from summaries and scoring. Architecture checks enforce that `backend.news` imports no trading/HTTP layers and trading packages never import news.
- **Verified free RSS providers (`backend/news/providers.py`):** four public feeds live-verified December 28, 2026 (HTTP 200 XML) and registered with attribution, terms/verification notes and link-out: Economic Times Markets (`et_markets`, 300 s min interval, max 100 items, 50 observed), Mint Markets (`mint_markets`, 180 s, max 80, 35 observed, localized `pubDate`), CNBC-TV18 Markets (`cnbc_markets`, 180 s, max 150, 200 observed/capped) and RBI Press Releases (`rbi_press`, 180 s, max 50, 10 observed, naive timestamps treated as IST). Business Standard/Moneycontrol (HTTP 403), NSE automated collection (terms) and PIB RSS (redirected to Hindi feed) were excluded. Bounded parser strips HTML to plain text and rejects `DOCTYPE`/`ENTITY`; conditional GET stores `ETag`/`Last-Modified` (304 preserves validators and counts as success); failure backoff is `max(60, min_interval) * 2 ** failures` capped at 3600 s or a bounded `Retry-After` (max 86,400 s); global refresh cooldown defaults to 60 s with 429/409 responses; no background scheduler; retention pruning defaults to 120 days.
- **Deterministic matching, classification and scoring (`backend/news/matching.py`, `classification.py`, `scoring.py`):** curated 81-profile NSE universe (`news-match-v1`) with exchange-qualified/cashtag/suffix rules (0.95), company/alias phrases (0.92), uppercase tickers (0.86) and ambiguity policies (`ITC` 0.80; `LT` 0.68, `IDEA` 0.66, `YES` 0.64 and other ambiguous uppercase tickers 0.68 requiring review) plus guarded unassigned lowercase/title-case mentions. Keyword/taxonomy ruleset `news-rules-v1` produces evidence-bearing category, sentiment (with negated hits stored but zero-weight), materiality, scope, sector and heuristic-confidence explanations. Heuristic scoring `deterministic_heuristic_v1` uses `effective_time = max(published_at, first_observed_at)`, 24 h half-life decay, 72 h conflict detection with 0.5 dampening and explicit `calibrated_probability: false` disclosures; scores never affect PAPER signals, entry/exit rules, risk limits or orders.
- **Optional loopback AI abstraction (`backend/news/ai.py`):** disabled by default (`NullAnalyzer`). When enabled, `LocalHTTPAnalyzer` accepts only loopback HTTP(S) endpoints, requires a configured model, sends sanitized title/summary/source/publication text only, validates a strict `category`/`sentiment`/`materiality`/`rationale` JSON schema with size caps and stores supplementary `ai` evidence (`applied_to_scores: false`) that never overrides deterministic fields. Configuration/schema/network failures fall back to deterministic heuristics. **Mock-tested only; no live local model endpoint was verified.**
- **Authorized imports and look-ahead-safe research (`backend/news/service.py`, `research.py`):** `POST /api/news/import` requires `authorized: true`, `source_label` and `authorization_note`, accepts `records`/`csv`/`content` up to 500 records, attributes items to `authorized_import`, uses import time as `first_observed_at` and records audit rows in `news_imports`. Point-in-time research requires an explicit-offset `as_of`, enforces `published_at <= as_of AND first_observed_at <= as_of`, uses `effective_time = max(published_at, first_observed_at)`, reverts corrections observed after `as_of` via stored before snapshots, re-evaluates duplicate status and uses stored symbol matches without applying a later universe. Research reads are read-only and never trigger provider requests.
- **Authenticated API and dashboard (`backend/api/routes/news.py`, `dashboard/src/features/news-intelligence/`):** eight `/api/news/*` paths (read-only GET status/feed/event detail/summary/research events/research symbol summary; explicit POST refresh and import) reuse existing dashboard loopback/header/origin checks and return `Cache-Control: no-store`; errors map 403/404/409/422/429 (with `Retry-After`)/sanitized 503. New **NEWS INTELLIGENCE** dashboard view has six sections: overview/disclosures and refresh, provider health, symbol summary/conflicts, filterable news feed, event explanation evidence and point-in-time research, with source links opening under `noopener noreferrer`. Playwright config isolates `NIGHT_TRADER_NEWS_ROOT` and disables providers (`NIGHT_TRADER_NEWS_PROVIDERS=none`).
- **Verification:** full backend suite **545 tests OK** in 456.333 s (463 baseline + 80 news tests + 2 architecture checks); 6 architecture checks passed separately in 9.666 s; targeted news modules 80 passed in 13.329 s; TypeScript/Vite build passed (68 modules, 4.19 s); 29 Playwright tests passed with one Edge worker in 3.4 min (26 baseline + 3 news spec tests). Live checks covered fetching the four public RSS feeds only; local AI remains mock-tested and unverified. Details are in [test results](testing/test-results.md). No real orders, broker writes, production journals, credentials or holdout reads occurred; PAPER remains default and `LIVE_AUTO` disabled. See [architecture](architecture/news-intelligence.md) and [guide](guides/news-intelligence.md).

## December 27, 2026 — Phase 5.5 operational verification

- **Synthetic wall-clock soaks (offline):** both documented presets completed with exit code 0 and `status: complete` — one hour (`--seconds 3600`, internal 3,600.342 s, monitor 3,602.079 s) and 6 h 15 min (`--seconds 22500`, internal 22,500.196 s, monitor 22,501.532 s) with `--symbols 5 --mode independent --regime failed_breakout`. Each run recorded 378 checkpoint commits, 378 research transactions, 6,560 row changes, 1,740 candle calls and 360 quote batches; the injected disconnect/stale batch produced a 120-synthetic-second interruption with one recovery, no open positions at the end, 4 fills, 2 closed trades and 0 database write failures. External monitoring (60 / 375 live samples) blocked duplicate owner-lease locks with `database is locked` and returned `quick_check=ok` for every checkpoint and research sample; worker stderr held only the existing Starlette/httpx deprecation warning. Peak working set was 59,392,000 bytes (56.6 MiB) for one hour and 72,802,304 bytes (69.4 MiB) for 6 h 15 min; threads stayed at 2. SQLite write mean/max was 53.243/410.866 ms and 27.209/406.746 ms; report publication mean/max was 180.635/811.044 ms and 103.566/1,321.518 ms. Final checkpoint 2,830,336 bytes and research DB 3,891,200 bytes in both runs; disposable workspaces were removed.
- **Repeatable combined fault campaign:** new `scripts/utilities/fault_campaign_paper.py` (`python -B -m scripts.utilities.fault_campaign_paper`, optional `--scenario`/`--output`) injects quote, candle, rate-limit and cutoff faults through transport stubs into the real controller and asserts outputs. `combined_day`: `complete`, 4 fills, 2 `mis_cutoff` exits, 0 open, 244 attempted/237 accepted batches (97.13% availability, 97.20% coverage), 10 injected fault kinds, 5 provider failures, 7 recoveries, 0 DB write failures, 257 checkpoint commits, both `quick_check=ok`. `cutoff_missing`: expected `incomplete` with 2 open positions, 2 fills, 0 exits, 25 consecutive feed failures, 89.75% availability, 257 checkpoint commits, both `quick_check=ok`, 0 DB write failures. Offline synthetic evidence only.
- **Pacing, reliability and readiness findings (documented; no trading-behavior change):** verified serial-scan formulas `(N + 1) × 6.5 s` worst quote gap and `66 + (N - 1) × 6.5 s` worst candle age at first quote (14 symbols: 97.5 s / 150.5 s; 20 symbols: 136.5 s / 189.5 s), scan starts stopping at 15:02 IST for a 15:05 deadline, quote-only monitoring through 15:30, accepted-bid-only cutoff exits, rejected-batch mark clearing and `incomplete` close with retained checkpoint when exit quotes are missing. Live `_evaluate_live_symbol` has no candle-age threshold; proposed improvement options (quote interleaving, SFeed evaluation, incremental-candle probe, observability) are documented in the [performance investigation](testing/phase-5-5-performance.md) and not implemented. December 27 offline preflight passed local readiness checks with `PAPER_PYTHON` and main-checkout `start-paper-full-day.cmd --validate-only` for 2026-12-28 (14/14 symbols, 6.5 s pacing); `main` is at `a9b6a01` without Phase 5/5.5 changes, the research worktree lacks `.venv`/dated master and its full-day launcher ignores `PAPER_PYTHON`, and broker/dated master, target output directory and dashboard worker ownership remain `NOT VERIFIED`. Standalone `run-paper-soak.cmd --seconds 0` with `PAPER_PYTHON` exited 0.
- **Verification:** full backend suite **463 tests OK** in 226.504 s (exit 0), four standalone architecture checks passed in 0.966 s, standalone `run-paper-soak.cmd --seconds 0` with `PAPER_PYTHON` exited 0 (`status: complete`, 378 checkpoint commits, 360 quote batches, 4 fills, 2 trades), and `fault_campaign_paper` exited 0. Details are in [test results](testing/test-results.md). No live broker requests, orders, production databases or holdout reads occurred; the prepared December 28 config/launcher remain unchanged; PAPER remains default and `LIVE_AUTO` disabled. Live-market independent PAPER validation, measured broker pacing, full-close verification and contract-note charges remain pending.

## December 26, 2026 — Phase 5 independent verification follow-up

- **Review fixes (offline-tested):** a fully rejected quote batch now clears previously accepted marks so PAPER reports cannot mark open positions from superseded bids (`controller.py`); independent portfolio override inputs render for every strategy row in `PaperSessionSetup.tsx`, including strategies newly added to a saved setup, while submission still restricts overrides to checked strategies; morning-report exports prefer supplied persisted `research_equity` history over the in-memory bundle curve so JSON/CSV/HTML reconcile with SQLite; checkpoint decoding treats absent optional timestamp keys as unavailable while still rejecting malformed or timezone-naive timestamps. Focused backend regressions and a new Edge test cover each fix; the lifecycle API test reconciles exports and SQLite exactly.
- **Synthetic full-day regimes and resource profile:** the nine-regime matrix (uptrend, downtrend, sideways, failed breakout with disconnect/stale quote, volatile, illiquid, wide spread, MIS-cutoff recovery, missing cutoff quotes) runs the real PAPER controller over synthetic minute bars, quotes and disposable SQLite. An optional module CLI profiles complete volatile days for 1, 5, 14 and 20 symbols at 30-second synthetic polling (32.7–178.5 s elapsed, 1.6–12.9 MB research DB, 0.8–10.3 MB checkpoint, up to ~99.8 MiB peak working set; 753 checkpoint commits, 2,160 equity rows, 10 fills and 5 trades at every size). These are synthetic single-process measurements, not live-market or long-duration soak results.
- **Browser verification:** the full Edge suite passed 26 tests with one worker in 6.7 minutes, including the new independent portfolio setup test, real-backend research integration and real process-restart recovery. A contended-host slowdown required raising only the recovery test's backend readiness poll from 5 to 30 seconds; product timeouts and assertions are unchanged. Earlier baseline: 25 tests in 48.8 s with two workers.
- **Verification:** final offline gates passed — 459 backend tests (408.302 s), four standalone architecture checks (4.727 s), TypeScript/Vite build (66 modules, 3.89 s) and 26 Edge Playwright tests (6.7 min, one worker). Details are in [test results](testing/test-results.md). No live broker requests, orders, production databases or holdout reads occurred; December 28 config/launcher and December 4 holdout remain untouched; PAPER remains default and `LIVE_AUTO` disabled. Live-market independent PAPER validation, long-duration soak and contract-note charges remain pending.

## December 24, 2026 — Strategy research platform (Phase 5)

- **Evaluation modes and isolated portfolios (implemented, offline-tested):** `strategy.evaluation_mode` adds opt-in `independent` alongside default `shared`. Independent mode runs one isolated `DecisionEngine` PAPER book per strategy (opening_range, momentum, vwap) with separate cash, positions, orders/fills, counters, risk limits, realized/unrealized P&L and drawdown; experimental defaults ₹1,00,000 capital, ₹25,000 max position, ₹1,000 risk/entry, ₹2,000 daily loss, 5 entries/day, 2 concurrent positions; optional validated `strategy.portfolios` overrides. Same-symbol positions may coexist across books; virtual accounts are never pooled. Shared mode preserves legacy behavior and rejects overrides.
- **Shared immutable market data:** the controller still fetches once per update (6.5 s live pacing and 429 cooldown unchanged) and freezes one immutable quote snapshot shared read-only by all books. Completed candles only; stale/missing/invalid data stays explicit; no fabricated prices or holdout access.
- **Decimal analytics (`backend/analytics/strategy_research.py`):** all monetary math uses `Decimal` over integer paise from completed round trips; entry+exit fees counted once; embedded slippage never deducted twice; unavailable metrics are explicit `null` entries under `unavailable_metrics`; side-by-side comparison withholds ranking on insufficient evidence and never auto-promotes or pools accounts.
- **SQLite research persistence (`backend/persistence/research_journal.py`):** `output/research/research.sqlite3` stores sessions, deduped reports/trades/fills/signals/rejections/equity/market-data provenance and export records; classification distinguishes `synthetic_paper`, `historical_cache_paper`, `live_paper` and `historical_replay`, and completion distinguishes running/complete/incomplete/unknown. No credentials, tokens or broker order IDs.
- **15-section morning reports (`backend/reporting/strategy_morning.py`):** exact 15 ordered sections in JSON, CSV and HTML with provenance, estimated-charge disclosures, incomplete-session banner and no investment recommendations; written to new unique per-session directories and never overwrite prior exports; metadata persisted and surviving restart.
- **API (`backend/api/routes/strategy_research.py`):** 17 new paths / 19 operations under `/api/strategy-research/*` (config GET/POST, status, portfolios, metrics, comparison, equity-history, trades/explain, signals, rejections, sessions, market-data, reports export/list/detail/download) with typed Pydantic models; reuses dashboard access controls; no broker order path.
- **Dashboard:** new `STRATEGY RESEARCH` section with eight panels (session configuration, live strategy monitor, comparison, visual analytics, trade explorer, Why this trade?, historical session explorer, market-data health) using existing React components and no new dependencies; `PaperSessionSetup` supports evaluation mode and portfolio fields.
- **Verification:** backend suite, architecture checks, dashboard TypeScript/Vite build and Playwright suite results are recorded in [test results](testing/test-results.md). New Playwright spec `strategy-research.spec.ts` (3 tests) uses mocked API responses. Live-market independent PAPER verification, real-backend browser verification and contract-note charges remain pending; no real orders; PAPER default; `LIVE_AUTO` disabled; December 28 prepared config and December 4 holdout untouched.

## December 24, 2026 — Full-day PAPER launch preparation

- Added a dated Windows launcher for December 28 with the existing 14-symbol watchlist and shared risk limits. Offline validation passed. Live startup remains pending.
- Prospective live PAPER skips historical cache initialization, validates quotes against the clock after network calls, and continues watchlist quote monitoring after the exit deadline. The launcher logs actual read-only request spacing.

## December 24, 2026 — Prospective live PAPER validation with read-only consumer-key market data

- **Explicit signal mode and read-only live provider (implemented, mock-tested):** `strategy.signal_mode` defaults to `historical`; `"live"` evaluates today's read-only `historical/details` 1-minute bars and `NeoAPI.quotes` snapshots using `NEO_CONSUMER_KEY` only (no sign-in, no order endpoints, no historical cache writes). Optional `strategy.live_symbols` bounds live scanning to at most 20 unique NSE EQ symbols; empty falls back to live current-master ranking. Live bars may be partial sessions; malformed, duplicate, wrong-date/out-of-session, stale or identity-mismatched data is rejected with explicit reasons. Default pacing is 6.5 seconds with HTTP 429 cooldown; 12 new mocked tests in `tests/test_live_market_data.py`.
- **Controller, report, `/api/session` and dashboard:** `StrategyPaperSessionController` supports periodic live rescans and per-strategy verification (`signal`, `actionable_signal`, `entry`, `exit`) plus per-symbol live provenance; a leg is marked `verified` only when that live evaluation or simulated fill was actually observed. Live mode never uses signed-in `paper_quotes`. Dashboard setup adds signal mode and live watchlist controls; session controls and report display live sources, scan counts, provenance, verification and disclosures. Browser coverage expanded in `dashboard/e2e/strategy-session.spec.ts`.
- **Actual live PAPER validation (bounded, read-only data, simulated orders):** December 24, 2026, 12:41:31–13:06:31 IST, 14-symbol watchlist, 1,500-second bound; final scan observed 232 live 1-minute bars per symbol for 14/14 symbols (09:15–13:06 IST), 0 skipped rows, 14/14 validated quotes. Five closed simulated round trips (10 fills) all closed: Momentum and VWAP entry/exit verified; opening-range signal/actionable verified but **entry/exit unverified** (BUY signals did not fill after max concurrent positions and max daily entries were reached; SELL-without-position rejected). Modeled gross −₹126.13, estimated fees ₹43.59, net −₹169.72; virtual equity ₹1,00,000 → ₹99,830.28. Outcome `incomplete` because the bounded run stopped before configured close. Historical cache SHA-256 unchanged (`253f60e6...e2e`); no real orders; `paper_only=true`, `real_orders_submitted=0`, `live_auto_enabled=false`, holdout untouched. The run loaded the earlier 0.75 s pacing and recorded 173 rejections including HTTP 429/cooldown; the new 6.5 s default is mock-tested and awaits live observation over a full scan sequence.
- **Tests:** Full backend suite 374 tests OK (`python -m unittest discover -s tests -q`); dashboard build passed; Playwright 20 passed (`npx playwright test --workers 1`). Historical replay blockers remain: 3/9 cached sessions fail strict reconciliation, no complete 375-minute session, and real-data strategy comparison remains `compared_symbols: 0`. See [strategy validation](testing/strategy-validation.md) for the full live record.

## December 23, 2026 — Strategy signal bridge and second supervised MIS round trip

- **Strategy signal bridge (implemented, mock-tested):** `paper_strategy_bridge.py` implements Phases C, D and E of the strategy integration plan. `StrategySignalFeed` reads the ranked shortlist, loads session candles and computes ORB, Momentum and VWAP signals per candidate. `DecisionEngine` translates signals into entry/exit decisions with risk-based position sizing, adverse slippage (5 bps), NSE charge estimates, entry window enforcement (09:15–14:30 IST), MIS cutoff (15:05 IST), max concurrent positions, max daily entries, daily loss limit and max position size. `PaperStrategySession` orchestrates the feed, engine and performance reporting. 33 new mock tests in `tests/test_paper_strategy_bridge.py`. Full suite: 332 backend tests pass. Dashboard build and 16 Playwright tests pass. PAPER only; no broker writes; LIVE_AUTO disabled.
- **Combined MIS summary:** Two round trips (Dec 21 + Dec 22). Combined gross −₹0.06, estimated charges ₹0.04, estimated net −₹0.10. All four fills confirmed. Actual charges/net pending contract note.

## December 22, 2026 — Audit findings: cumulative cap, stale approval, stale minute absences, selection look-ahead

- **P1 — Cumulative daily spending cap now includes all day's reserves
  (implemented, mock-tested):** `_new_intent_check()` in
  `live_execution.py` previously computed `cumulative_after` as filled
  spending plus the new order and its reserve, omitting reserves held by
  prior intents. A targeted check confirmed ₹45 spent + ₹50 order +
  ₹5 reserve passed a ₹100 cap even though a prior ₹5 reserve would bring
  the total to ₹105. Fixed by adding `capital["cumulative_reserve"]` (all
  reserves committed for the day, including completed entries whose
  reserves have been released from the open-order total) to the
  cumulative calculation. This ensures the cap reflects the full day's
  commitment, not just open intents. Buy amendments now also enforce the
  cumulative cap, counting the amended order once alongside all other
  day's commitments.
- **P1 — Stale approval after external modification (implemented,
  mock-tested):** Three sub-issues fixed. (a) `dashboard_orders.py`
  `confirm()` now compares the exact reviewed state (`str(row["state"])
  != str(review.reviewed_status)`) instead of allowing any state in
  `{"PENDING", "PARTIAL"}`, so a PENDING→PARTIAL transition after review
  is rejected. (b) `amend()` in `live_execution.py` accepts optional
  `reviewed_state`, `reviewed_limit` and `reviewed_timestamp` parameters
  and re-checks all three after its own refresh, closing the window where
  external changes (including price-only changes) between the
  confirm-check and amend-refresh went undetected. (c) The final
  pre-submit check in `amend()` now re-reads and verifies all reviewed
  fields (state, limit, timestamp) immediately before reserving the
  amendment for submission, ensuring no late broker change can slip
  through. The dashboard passes all reviewed fields through to `amend()`.
- **P2 — Stale cached minute absences invalidated (implemented,
  mock-tested):** `HistoricalCache` gains `purge_minute_absences(source)`
  to delete all minute absence records for a source.
  `historical_dashboard.py` calls this at the start of each non-daily-only
  run, ensuring absences cached under the old heuristic (before the
  reconciliation policy was enforced) are not trusted. The current code
  never auto-confirms inferred gaps, so minute intervals stay incomplete
  until explicit broker evidence is available. The regression test
  `test_reconciled_no_trade_minutes_complete_and_enable_comparison` is
  updated to expect `partial` status, zero confirmed absences and
  unresolved missing minutes for inferred gaps.
- **P2 — Historical selection look-ahead reduced (implemented,
  mock-tested):** `selection_as_of` in `historical_dashboard.py` changed
  from `minute_start` to `minute_start - timedelta(days=1)` so candidate
  selection only uses data strictly before the first replayed decision,
  avoiding look-ahead from the replay start day's closing data. The
  instrument universe is now approximated as point-in-time by filtering
  out instruments with no cached daily evidence within the lookback
  window (when the cache already has data from a prior run). Instruments
  listed after the historical period are excluded, reducing look-ahead
  bias from the current universe definition.
- **Tests:** 296 backend tests pass. All four previously partial findings
  are now fixed. The SQLite write-lock issue (P2) was already fixed.

## December 21, 2026 — External change reconciliation, reusable capital, coverage policy and minute-reconciliation investigation

- **External order-modification reconciliation (implemented, mock-tested):**
  `orders.original_limit_price` is immutable after creation/import and
  `order_events` stores deduped append-only evidence (`EXTERNAL_MODIFY`,
  `EXTERNAL_CANCEL`, `EXTERNAL_REJECT`, `PARTIAL_FILL`,
  `LOCAL_MODIFY_CONFIRMED`) with deterministic unique `dedupe_key`. Sync
  distinguishes local cancel/modify from external broker changes, ignores MKT
  limit `0`, fetches normalized `KotakGateway.history()` once only when a change
  is suspected (supporting direct and double-wrapped envelopes), stores `NULL`
  rather than inventing unavailable history, and never fails sync on history
  errors. `Journal.view()` exposes `original_limit_price`, `events`/`order_events`
  and `externally_modified` with legacy-schema tolerance. Dashboard order rows
  show current vs original limit and external change events. Mocked regression
  tests added; Dec 21 live orders show original limits and no external events.
  No production external modification has occurred.
- **Capital, realized P&L and estimated-vs-actual charges (live journal
  verified; fixes mock-tested):** `Journal.capital()` now tracks FIFO open buy
  lots (respecting MIS `entry_order_key`), computes deployed cost per remaining
  lot, realizes same-day gross P&L and estimated charges/net, uses documented
  actual net when all realized charges exist (prorating partial fills/lots) and
  otherwise gross in reusable capital. `_new_intent_check()` checks reusable
  capital and `mis_entries_today`; closing a position does not reset the daily
  entry limit or cumulative spending. `accounting.reconcile_mis()` reports
  `estimated_charges` and `estimated_net_pnl` separately from `actual_charges`
  and `net_pnl`. Dashboard status/session panel now shows reusable capital,
  realized/gross P&L, estimated vs actual charges/net, cumulative daily spending
  and MIS entries today/limit. Dec 21 journal verification: two MIS orders
  reconciled, zero remaining exposure, reserved/deployed ₹0, gross −₹0.04,
  estimated charges ₹0.01, estimated net −₹0.05, actual/net pending contract
  note, reusable/remaining ₹99.96 on the ₹100 allocation, cumulative daily
  spending ₹18.53 and entries 1/1. The earlier remaining ₹100 display omitted
  the realized loss. New mocked tests cover loss/estimated-actual transition,
  statement charges updating actual net/capital, and two closed round trips
  releasing capital without resetting the daily limit.
- **Historical coverage Phase A (implemented, mock-tested):**
  `historical_dashboard.py` adds configurable target size (1–200),
  `max_requests` (default 100, max 1000), max price per share and minimum
  average volume. `prioritize_candidates()` uses cached daily evidence available
  before retrieval to skip symbols over budget/under liquidity with explicit
  reasons and to order eligible cached symbols ahead of deterministic uncached
  fallbacks; state records `selection`, `candidate_rejections`,
  `requested_ranges`, `coverage_ratio`, `target_met`, `covered_symbols` and
  `coverage_target_met`. Validated cached bars are reused and only contiguous
  missing date spans are requested within Kotak interval limits. Request caps
  and rate-limit/auth diagnostics stop further calls in the run with
  `paused_reason`/`cooldown_until`; persisted cooldowns remain honored.
  `report_api.py` validates boolean `daily_only` and forwards
  `target_size`/`coverage_target`, `max_price_inr`/`budget`,
  `min_average_volume` and `max_requests`. `HistoricalData.tsx` adds controls,
  Kotak sign-in/permission instructions, alerts and selection/rejection/
  coverage/request displays. Daily-only mode never requests `1min`, the Dec 4
  holdout clamp is unchanged, and no NSE scraping was added. Existing live
  cache remains 4,120 candles (2,348 daily across 40 symbols through
  `2026-12-03` plus 1,772 intraday `20MICRONS-EQ` rows over 9 sessions), 12
  `daily_absences`, 0 `minute_absences`, zero holdout rows; no new live
  collection run was performed.
- **Minute reconciliation Phase B investigation (cached evidence, strict guard
  retained):** added `minute_day_reconciliation()` returning redacted reasons
  and volume/high/low differences; `HistoricalJob` records
  `minute_reconciliation_failures` and the dashboard lists unresolved sessions.
  `minute_day_reconciles()` remains strict (±1% volume, exact high/low; no
  candle fabrication or coverage weakening). Cached evidence: 1,772 bars across
  9 `20MICRONS-EQ` sessions (162–257 bars/session, first 09:15–09:17 IST, last
  15:29 IST, gaps up to 15 missing minutes, 118–213 of 375 expected missing,
  no zero-volume bars); 3/9 sessions fail: `2026-11-23` volume 38,125 vs 39,466
  (−3.398%), `2026-11-26` 36,163 vs 36,715 (−1.503%), and `2026-11-27` low
  ₹177.25 vs daily ₹176.00 plus volume 27,398 vs 28,814 (−4.914%). A prior
  single-day vs multi-day `1min` response for `2026-12-03` differed in 7/172
  bars and the single-day refresh reconciled (+0.41%). Root cause assessment:
  genuine broker minute-vs-daily aggregate inconsistency and/or query-range
  drift; exact mechanism unproven. Blocker: raw payloads for failing sessions
  were not retained and fresh comparison requires an authorized signed-in
  read-only diagnostic with rate-limit budget. Proposed fix/details in
  `docs/architecture/market-data.md`; do not weaken validation or repeatedly
  retry throttled requests.
- **Verification:** **296 backend tests OK**; dashboard TypeScript/Vite
  production build passed; **16 Playwright tests passed** (14 existing plus new
  `historical-data.spec.ts` and `order-reconciliation.spec.ts`). All new
  behavior tests use mocked brokers or read-only journal/cache evidence; no new
  live broker writes, order modifications/cancellations or live historical
  requests were made. PAPER remains default and LIVE_AUTO disabled.
- **Documentation updated:** `README.md`, `docs/PROJECT_STATUS.md`,
  `docs/ROADMAP.md`, `docs/CHANGELOG.md`, `docs/AI_HANDOFF.md`,
  `docs/testing/test-results.md`, `docs/architecture/README.md`,
  `docs/architecture/decisions.md`, `docs/architecture/live-execution.md`,
  `docs/architecture/database-schema.md`, `docs/architecture/accounting.md`,
  `docs/architecture/risk-management.md`, `docs/architecture/market-data.md`
  and `docs/guides/dashboard-guide.md`.

## December 21, 2026 — First verified intraday MIS round trip

- **Verified in production:** The first real intraday MIS BUY and SELL completed
  entirely through India Night Trader on YESBANK-EQ.
  - Gross P&L: −₹0.04 before charges. Remaining MIS exposure: zero.
  - Sell linked to buy via `entry_order_key` in the journal.
  - Capital after trade: allocated ₹100, reserved ₹0, deployed ₹0, reusable/remaining ₹99.96 after the realized loss −₹0.04 (earlier ₹100 display omitted realized loss; see the later December 21 entry above).
  - Verified cash: ₹217.60 (source `collateral_verified`; NotionalCash=0,
    Net=217.60, CollateralValue=217.64, MarginUsed=0.04).
  - LIVE_AUTO disabled throughout. Actual charges pending contract note.
- **Verified-cash rollover investigation:** Confirmed the date-keyed cache
  (`cash_reconciliation:<date>`) correctly resets on a new IST trading date.
  `_snapshot_still_valid()` returns `False` for a fresh date, forcing
  recomputation from fresh broker Limits. No safeguard weakening performed.
  Tests `test_verified_cash_does_not_carry_forward_to_new_trading_date` and
  `test_trading_day_rollover_resets_cash_reconciliation` confirm this behavior.
- **Documentation updated:** PROJECT_STATUS.md, ROADMAP.md, CHANGELOG.md,
  AI_HANDOFF.md, README.md, and architecture documents updated to reflect the
  verified MIS round trip.
- **Tests (prior baseline):** 282 backend tests pass; dashboard production build passes;
  14 Playwright tests pass. Later December 21 work above raised the suite to 296 backend and 16 Playwright tests.

## December 19, 2026 - No-Trade Minute Policy, Opening-Range Window & Walk-Forward Replay

- Implemented the broker-confirmed no-trade minute policy for full-mode
  historical collection (mock-tested; first live full-mode batch returned
  `partial`):
  - `market_data_cache.py` adds the `minute_absences` table and
    `record_minute_absences()` / `confirmed_minute_absences()` limited to
    minute-aligned regular-session NSE trading-day timestamps, scoped by
    source. Storing a real candle clears the matching absence. No candle is
    ever fabricated.
  - Full mode (`daily_only=False`) now requests intervals in order
    `("D", "1min")` so each session can reconcile with cached daily data.
    Omitted minutes are confirmed only when the `1min` chunk was non-empty,
    structurally valid, malformed-free, and each day's traded minute bars
    reconcile with the daily bar through `minute_day_reconciles()`: positive
    daily volume, summed minute volume within 1% (`MINUTE_VOLUME_TOLERANCE`),
    and exact high/low match. Unreconciled days stay unresolved and the series
    remains `partial`.
  - Coverage reports `confirmed_absent` and `unresolved_missing` for both
    intervals; freshness for `1min` includes confirmed no-trade minutes.
    Repeated runs reuse persisted absences with zero broker calls. Only
    symbols with complete one-minute coverage feed `compare_strategies()`.
  - The strategy-intelligence endpoint accepts persisted confirmed absences
    for the as-of session and computes session VWAP and opening range from
    actually traded candles only. The Historical Data panel labels confirmed
    no-trade minutes and `compared_symbols`.
- Fixed the opening range to the NSE session window: `HistoricalCache.opening_range`
  uses the session date and traded candles timestamped 09:15-09:29 IST
  (`opening_minutes`), supports sparse trade-minute bars, and returns `None`
  when no traded bar falls in the window. `OpeningRangeStrategy` only signals
  on a same-session completed bar at or after 09:30 IST; daily bars and
  out-of-window bars no longer pollute the range.
- Reworked `Backtester.run()` into a causal per-bar walk-forward replay inside
  each session: a signal on completed bar `i` enters at bar `i+1`'s open only
  in the same session before the 15:05 IST MIS cutoff; exits resolve on
  subsequent bars (stop before target, gap-through-stop at the open); any
  open position is force-closed at the last pre-cutoff bar; at most one entry
  per symbol per session; no cross-session entry or overnight carry. Fixed
  exit slippage to be adverse (long exits sell lower, short exits buy higher)
  and applied it to forced MIS exits as well as stop/target exits.
- The strategy-intelligence endpoint now presents its opening range in rupees
  (`high_inr`, `low_inr`, `midpoint_inr`, `width_inr`, plus `minutes` and
  `bars`) instead of raw paise; the Strategy Intelligence panel formats those
  fields as INR. `HistoricalSource` docstrings now state the required `unit`
  field.
- Tests: **282 backend tests OK**, dashboard TypeScript/Vite production build
  passed, **14 Playwright tests passed**. New/updated coverage includes
  full-mode reconciled vs unreconciled/empty/malformed minute responses,
  minute-absence cache lifecycle, opening-range IST window and sparse bars,
  next-bar same-session entry, last-bar no cross-session entry, stop/target
  and MIS-cutoff exits, and adverse entry/exit slippage.
- Live full-mode batch 1 (read-only, operator-signed-in dashboard session)
  ran on `20MICRONS-EQ` after backend restart and returned `partial`, staying
  at batch size 1. Daily reused 59/59. One `1min` request (`2026-11-20` to
  `2026-12-03`, `fallback_used: true`, HTTP 200, `SUCCESS`, 1,777 candles)
  stored 1,772 valid bars across 9 sessions, skipped 5 rows, confirmed 0
  no-trade minutes and left 1,603 unresolved missing out of 3,375 expected.
  The strict malformed/invalid-free guard withheld confirmation. Three of
  nine sessions also fail `minute_day_reconciles()` (`2026-11-23` volume
  −3.40%, `2026-11-26` −1.50%, `2026-11-27` low mismatch and −4.91%). A
  follow-up single-day `1min` diagnostic for `2026-12-03` returned 172
  candles (0 ignored, 0 storage-rejected) with 7 bars differing from the
  full-range response; the refreshed day reconciles (+0.41%).
  `compared_symbols: 0`, no comparison, no order, `LIVE_AUTO` not enabled.
  Cache now holds 4,120 candle rows: 2,348 daily across 40 symbols plus 1,772
  intraday rows for `20MICRONS-EQ` across 9 sessions (`2026-11-20` to
  `2026-12-03`); 12 `daily_absences`; 0 `minute_absences`; zero rows on or
  after `2026-12-04`. Real-data strategy comparison remains unverified.

## December 19, 2026 - Daily Reconciliation & One-Minute Diagnostic (Read-Only)

- Ran authorized read-only single-symbol diagnostics against the signed-in
  Kotak dashboard session.
- Daily OHLCV reconciliation (`20MICRONS-EQ`, `D`, `2026-11-03` to
  `2026-12-03`): HTTP 200 `SUCCESS`, validation passed, 21/21 cached daily
  bars matched the fresh broker response before and after storing, missing 0.
  One out-of-grid row dated `2026-11-08` (Sunday special session) was ignored
  and not stored.
- One-minute access (`20MICRONS-EQ`, `1min`, `2026-12-03` to `2026-12-03`):
  HTTP 200 `SUCCESS`, validation passed, 172 valid bars returned and stored,
  0 malformed or out-of-session rows, expected 375 regular-session grid
  timestamps, missing 203. Bars span 09:17-15:29 IST with irregular 1-13
  minute gaps and no zero-volume bars. Summed minute volume (30,083 shares)
  and high/low reconciled with the daily bar (29,961 shares; high INR 181.98;
  low INR 176.00), confirming Kotak returns trade-minute bars only.
- Consequence: the strict regular-session minute grid marks the session
  incomplete for this symbol, so full-mode batch execution and real-data
  strategy comparison remain unverified pending a minute-coverage policy. No
  trading logic or completeness rule was changed in this step.
- Cache after diagnostics: 2,348 daily rows across 40 symbols plus 172
  intraday rows for `20MICRONS-EQ` on `2026-12-03`; zero rows on or after
  `2026-12-04`; 12 daily-absence records. Existing 267 backend tests, dashboard
  build and 14 Playwright results are unchanged.

## December 19, 2026 - Live Daily-Only Verification Through Batch 40

- Completed an authorized read-only dashboard run after the missing-day fix,
  backend restart and fresh Kotak sign-in, in daily-only mode. Sample counts
  remain separate from the 2,435-instrument master.
  - Batches 1, 5 and 10 completed from cache with zero broker calls and zero
    stored rows (reused 59, 295 and 590 daily bars).
  - Batch 20 completed: 20 symbols, 1,179/1,180 daily bars present, one
    broker-confirmed absence (`GANGESSECU-EQ`, `2026-09-29`, 58/59),
    unresolved missing 0.
  - Batch 40 completed after 10 automatic 60-second cooldown waits for
    `HTTP 429` rate limits: 40 symbols, 2,348/2,360 daily bars present,
    12 broker-confirmed absences across 3 symbols, unresolved missing 0
    (stored 118, reused 2,230, skipped 2 already-cached enclosing rows).
  - Repeat of batch 40 completed with `stored=0`, `reused=2348`,
    `attempts=0` and no failures.
- Absences recorded: `GANGESSECU-EQ` 58/59 (1), `SHRIKRISH-EQ` 56/59 (3),
  `SONAL-EQ` 51/59 (8). No absent date overlaps a stored candle and no candle
  was fabricated. All three are very low-volume names (average volume
  1,189-2,196) and were rejected on price.
- Live result checks: all attempts and coverage used interval `D`; no `1min`
  request or strategy comparison occurred (`comparison: null`,
  `compared_symbols: 0`); live historical attempts used `fallback_used: true`
  and `HTTP 200`. Cache verification: 2,348 rows across 40 symbols, all source
  `kotak_dashboard_history`, dates `2026-09-07` through `2026-12-03`, zero
  rows on or after `2026-12-04`, zero intraday timestamps, 12 absence records.
- First live non-empty ranking: shortlist **1**, rejected **39**. Shortlist:
  `MADHAVIPL-EQ` (MADHAV INFRA PROJECTS L), price INR 7.97, average volume
  178,883, relative volume 1.86, ATR 4.91%, completeness 1.0, score 59.51.
  Rejections: 37 `Price above max 25.0`, 1 `Avg volume below 50,000`
  (`DGCONTENT-EQ`), 1 `Relative volume below 1.0` (`NECLIFE-EQ`). This is a
  PAPER research ranking, not an order; no real orders were submitted.
- Full mode, one-minute historical access and real-data strategy comparison
  remain unverified.

## December 19, 2026 - Broker-Confirmed Daily Absences & Partial Batch Label

- Added `daily_absences` metadata to the historical SQLite cache. It records
  trading dates that a structurally valid, successful daily broker response
  omitted, scoped by symbol, token and source. It never creates or fabricates a
  candle; a later stored daily candle clears the matching absence.
- `HistoricalJob` now treats these broker-confirmed absences as resolved when
  the returned daily bars still cover at least 80% of the expected window, no
  malformed/invalid response rows were involved, and the latest bar reaches
  the expected window end. Empty or sparse responses remain `partial`; missing
  one-minute bars are never treated as absences and still block full-mode
  comparison.
- Coverage output now includes `confirmed_absent` and `unresolved_missing`.
  The Historical Data view displays both and labels a `partial` action as
  `Retry batch of N stocks (daily only)` instead of implying expansion to the
  next batch size.
- Added 5 regression tests (267 backend tests pass): one cache absence
  lifecycle test and four job tests covering isolated missing-day completion
  and reuse, empty-response rejection, sparse-response rejection below the
  coverage guard, and strict one-minute grids. Dashboard build passes and 14
  Playwright tests pass. Offline fake-broker expansion passed 1 -> 5 -> 10 ->
  20 -> 40 with a broker-omitted daily bar, only `D` requests, and zero broker
  calls on a repeated batch 40. Live batch 20 -> 40 re-verification after a
  backend restart and fresh Kotak sign-in is recorded in the entry above.

## December 19, 2026 - Live Daily-Only Historical Verification (Batch 20 Blocked)

- Completed an authorized read-only dashboard run in daily-only mode using the
  Kotak session fallback. Every historical request used interval `D`; no
  `1min` request or "Fetch Daily + Intraday" action was made, `comparison`
  remained `null`, and no live orders were submitted.
- Batch results (sample counts reported separately from the 2,435-instrument
  master):
  - Batch 1: complete; `20MICRONS-EQ` covered 59/59 expected daily bars
    (stored 38, reused 21).
  - Batch 5: complete; 5/5 symbols at 59/59 (stored 59, reused 236 after
    cooldown resumes).
  - Batch 10: complete; 10/10 symbols at 59/59 (stored 59, reused 531, one
    response row skipped outside the expected grid).
  - Batch 20: **partial**; 19/20 symbols at 59/59 and `GANGESSECU-EQ` at 58/59
    (1179 cached daily bars total). Kotak returned no daily candle for
    `GANGESSECU-EQ` on `2026-09-29`, an NSE trading day present for every
    other sampled symbol.
- Live broker attempts recorded `HTTP 200` for fetched series and `HTTP 429`
  for rate limits; `fallback_used: true` appeared on live historical attempts.
  Cooldowns were honored and resumes made incremental progress.
- Cache verification: 1,179 rows across 20 symbols, all with source
  `kotak_dashboard_history`, date range `2026-09-07` through `2026-12-03`,
  zero rows dated `2026-12-04` or later, and zero intraday timestamps.
- Actual ranking output for the 20-symbol sample: shortlist **0**, rejected
  **20**. Reasons: `Price above max 25.0` (19 symbols) and
  `Avg volume below 50,000` (1 symbol, `DGCONTENT-EQ` at INR 19.76 and
  16,143 average volume). `GANGESSECU-EQ` completeness was 0.983; the other
  19 symbols were 1.0.
- Batch 40 was **not reached**. `HistoricalJob` requires exact expected-day
  equality for every symbol; a stock-specific no-trade/omitted day leaves the
  batch `partial` forever, and `start()` only advances batch size after
  `complete`. The frontend also labels the button `Expand to 40 stocks` while
  `partial` (`canExpand` includes `partial`), although the backend repeats
  batch 20. Live batch 40, incremental reuse at 40, and a non-empty live
  shortlist remain unverified pending a fix.
- Verified test baseline remains 262 backend tests OK, dashboard build passed,
  and 14 Playwright tests passed.

## December 19, 2026 — Daily-Only Historical Downloads & Gradual Expansion

- Added daily-only mode to `HistoricalJob` as the default. In this mode the
  job downloads only daily (D) candles for stock ranking and never requests
  one-minute data, eliminating repeated blocked 1min requests.
- Added `PilotCacheDailyOnly` class that exposes only daily bars to the
  ranker, avoiding intraday coverage checks that would fail without 1min data.
- Documented Kotak Historical Data API rate limits from official documentation:
  D/W: 180 days, 30min/60min: 90 days, 10min/15min: 60 days,
  1min/3min/5min: 30 days per request.
- Added `_split_date_range()` helper to automatically split date ranges that
  exceed the Kotak maximum per interval, preventing request rejection.
- Updated `HistoricalJob.start()` to accept a `daily_only` keyword argument
  (default `True`). The API endpoint passes this through from the request body.
- Updated frontend to show "Fetch Daily Data" / "Expand to N stocks" buttons
  with daily-only mode as default, plus a separate "Fetch Daily + Intraday"
  button for full mode. Displays batch size and daily_only status.
- Gradual expansion sequence: 1 → 5 → 10 → 20 → 40 stocks on successive
  completions, respecting rate limits between batches.
- Added 4 regression tests: daily-only never requests 1min, gradual expansion
  sequence, date range splitting respects Kotak limits, daily-only ranking
  produces results without comparison.
- All 262 backend tests pass; all 14 Playwright regressions pass after fixing
  a duplicate `PaperSessionControls` mount that caused strict-mode ambiguity
  in the paper-session browser test (see the fallback entry below).
- LIVE_AUTO remains disabled; no real orders submitted. Holdout preserved.

## December 19, 2026 — Kotak Historical 503 Fallback & Browser Test Fix

- Root-caused the live daily-history HTTP 503: the session's assigned
  data-center base URL (`cis`/`e41`/`e43`) returned an open circuit-breaker
  error, while the same read-only historical probe succeeded on
  `mis`/`e21`/`e22`.
- Added `HISTORICAL_FALLBACK_BASE_URL = "https://mis.kotaksecurities.com"` in
  `kotak_session.py`. On an upstream-dependency 503 for `historical_data` only,
  the request retries once on that host, restores the session's original
  `configuration.base_url`, and records `fallback_used: true` in the
  historical diagnostic.
- HTTP 429 remains non-retried; rate-limited requests (including `1min`) are
  never retried on the fallback host.
- Restored a single `PaperSessionControls` mount per active view in
  `dashboard/src/main.tsx` and `dashboard/src/PaperSessionSetup.tsx`, fixing
  the Playwright strict-mode ambiguity.
- Added 3 fallback regression tests (successful fallback with base-URL
  restoration, rate-limited request not retried, failed fallback raises once
  and restores the base URL).
- Full backend suite: **262 tests OK**. Dashboard production build passed.
  Playwright in Microsoft Edge: **14 passed**.
- LIVE_AUTO remains disabled; no real orders submitted. Holdout preserved.

## December 19, 2026 — Historical Data Parser Fix for Live Broker Response

- Fixed `broker_rows()` to accept case-insensitive status values. The live
  20MICRONS-EQ probe returned `"SUCCESS"` (uppercase), which was rejected by
  the previous case-sensitive check against `"success"`. Now uses
  `.casefold()` for comparison, accepting any casing.
- Fixed `broker_rows()` to accept a missing `interval` field. The live broker
  response omitted the interval field entirely. A missing interval is now
  treated as matching the request; a conflicting value (e.g., `"1D"` when
  `"D"` was requested) is still rejected.
- Fixed `kotak_session.py` `_request()` historical_data validation to use
  case-insensitive status comparison (`str(result.get("status", "")).casefold() == "success"`),
  matching the fix in `broker_rows()`.
- Added 6 regression tests: uppercase SUCCESS acceptance, mixed-case success,
  missing interval field acceptance, conflicting interval rejection with
  uppercase status, and a test reproducing the exact live broker response
  shape (uppercase SUCCESS, no interval, 7-element candles).
- Added diagnostic test for uppercase SUCCESS with no interval field through
  the full `daily_history_diagnostic()` path.
- All 255 backend tests pass; all 14 Playwright regressions pass.
- LIVE_AUTO remains disabled; no real orders submitted. Holdout preserved.

## December 19, 2026 — Daily History Diagnostic Button

- Added "Daily History Diagnostic" button to the Historical Data dashboard
  panel. Requests daily candles for 20MICRONS-EQ only through the existing
  authenticated Kotak session. Never requests one-minute history.
- New backend method `DashboardKotak.daily_history_diagnostic()` captures the
  redacted raw response structure, HTTP status, interval echo, broker codes,
  validation result and exact failure message.
- New API endpoint `POST /api/dashboard/daily-history-diagnostic` exposes the
  diagnostic through the local dashboard API with origin checks.
- Preserves the existing rate-limit cooldown: if a cooldown is active the
  diagnostic is blocked and reports the retry time.
- Verifies the documented interval format (D versus 1D) by comparing the
  echoed interval against the requested interval.
- Stores candles only if all validation checks pass. On failure, displays the
  exact parsing or validation error without storing any data.
- Preserves the December 4 holdout: the end date is clamped to before the
  cutoff regardless of what the caller requests.
- Frontend displays a structured diagnostic table with all captured fields.
- Added 6 regression tests covering success, interval mismatch, error status,
  holdout enforcement, daily-only request verification and rate-limit
  preservation.
- All 249 backend tests pass; LIVE_AUTO remains disabled; no real orders
  submitted.

## December 19, 2026 — Kotak Historical Data Validation Diagnostics

- Added structural diagnostics to `historical_response_metadata()` for HTTP 200
  responses: captures `top_level_status`, `interval_echoed`, `has_candles_list`,
  and `candle_count` to identify why a successful HTTP response fails validation.
- Added `output/live-test/historical_debug.json` logging in `KotakSession._once()`
  for HTTP 200 historical responses, capturing response keys, data type and
  candle structure for post-hoc diagnosis.
- Improved `broker_rows()` error messages to include the actual status value,
  response keys, interval mismatch details and data type, replacing generic
  "Kotak did not return the requested candle series" messages.
- Added input validation in `broker_rows()`: rejects non-list/tuple candle rows,
  rows with fewer than 6 elements, and provides specific error messages for each
  validation failure point.
- Added 12 regression tests in `tests/test_historical_dashboard.py` covering:
  non-dict payloads, error status, missing status, interval mismatch, non-dict
  data, non-list candles, empty candles, 7-element candles (Kotak's actual format
  including OI field), malformed rows, response key inclusion in errors, and
  HTTP 200 metadata structure capture.
- Verified that the Kotak historical API response format matches the official
  documentation: `{status, interval, data: {candles: [[ts, O, H, L, C, V, OI]]}}`.
- All backend tests pass; LIVE_AUTO remains disabled; no real orders submitted.
- Holdout window (2026-12-04) preserved; no holdout data accessed.

## December 18, 2026 — MIS Cutoff Enforcement & Strategy Comparison

- Fixed MIS square-off enforcement in backtester: positions are now exited at
  the MIS broker cutoff (15:05 IST) instead of the regular market close
  (15:30 IST). New entries after the cutoff are rejected. Exit reason changed
  from `"session_close"` to `"mis_cutoff"`.
- Added `_is_after_mis_cutoff()` and `_find_square_off_bar()` helpers to
  `Backtester` for MIS-aware bar filtering.
- Added `compare_strategies.py` script to run ORB, Momentum and VWAP on
  identical historical data with identical budget constraints, producing a
  comparison report with trades, win rate, P&L, charges, drawdown and exit
  reasons.
- Added 4 new backtest tests: MIS cutoff exit reason, no entry after cutoff,
  stale data produces no signals, empty cache produces no trades.
- All 225 backend tests pass; all 14 Playwright regressions pass.
- LIVE_AUTO remains disabled; no real orders submitted. Live execution module
  unchanged. Holdout window (2026-12-04) preserved for separate evaluation.

## December 18, 2026 — Strategy Intelligence Dashboard

- Added `GET /api/dashboard/strategy-intelligence` endpoint serving ranked
  stock candidates with indicators, strategy signals (ORB, Momentum, VWAP),
  estimated transaction charges, coverage statistics and "Why this stock?"
  explanations. Read-only research data from cached OHLCV; no broker
  credentials used; no orders placed.
- Added `StrategyIntelligence.tsx` frontend component with candidate table,
  per-stock detail view, strategy signal display, charge estimates and data
  freshness/quality indicators.
- Added navigation button "Strategy Intelligence" to the dashboard header.
- All data labeled by source type (`historical`). Distinct from simulated
  paper fills and live execution data.
- Added 13 backend tests in `tests/test_strategy_intelligence.py` covering
  strategy registry, signal generation, market ranking integration and
  charges estimation.
- All 221 backend tests pass; all 14 Playwright browser regressions pass.
- LIVE_AUTO remains disabled; no real orders submitted. Live execution
  module unchanged.

## December 18, 2026 — Second-pass verification fixes

- Fixed `test_future_candle_not_stored`: test now derives the future date from
  `datetime.now()` instead of using a fixed date that became stale.
- Fixed holdout enforcement: `Backtester.__init__` now raises `ValueError` if
  `holdout_from` is set later than the reserved date (2026-12-04). The cutoff
  cannot be moved later for training runs.
- Fixed intraday candle validation: `_is_intraday_candle()` now checks that
  each bar's timestamp falls within NSE session hours (09:15–15:30 IST) using
  IST-derived UTC bounds, rather than just checking for non-midnight UTC.
  `_validate_intraday_candles()` validates every bar, not just the first.
  The candle loader now calls the validator and filters out invalid bars.
- Fixed candle loader timezone: `Backtester.run()` now uses `_session_bounds()`
  (IST-derived UTC) for from/to timestamp bounds instead of treating 09:15 and
  15:30 as UTC. This ensures the first day's session is fully included.
- Fixed execution simulation: replay now processes bars in timestamp order
  within each session. Exits are resolved bar-by-bar. Entries require the next
  bar to be within the *same* session (no cross-session entry). Positions are
  force-closed at session close (no overnight MIS holds).
- Fixed PAPER ranking: `Discovery.set_ranking_order()` now clears stale samples
  from previous rankings. An empty ranking order (empty shortlist) returns no
  candidates instead of falling back to token order. Saved samples are filtered
  against the active shortlist during scan.
- Fixed NSE source documentation: `NseHistoricalSource` docstring and error
  message now state that NSE's published circular prohibits scripted downloads
  and scraping. The `authorize_nse` flag records an operator assertion but does
  not grant permission. CLI `--source` now only accepts `kotak`.
- Updated backtest tests to use dates before the Dec 4 holdout cutoff and to
  verify same-session execution constraints.
- All 208 backend tests pass; LIVE_AUTO remains disabled; no real orders
  submitted. Live execution module unchanged.

## December 18, 2026 — Market-Driven Stock Discovery & Technical Analysis (defect fixes)

- Fixed rupee/paise double-conversion defect: `NseHistoricalSource` now requires
  `authorize_nse=True` (disabled by default; NSE terms restrict automated
  collection). All candle rows must declare an explicit `price unit` (`rupees`
  or `paise`) at the ingestion boundary; `_normalize_candle` converts rupees to
  paise exactly once and rejects missing/invalid units.
- Fixed backtest side mapping: `BUY`/`SELL` now correctly maps to `B`/`S` for
  `accounting.estimate_charges`. Both directions return fees in a direct probe.
  Charges remain modeled estimates, not contract-note verification.
- Fixed backtest replay to use intraday (timestamped) candles with session,
  interval and opening-bar continuity validation, instead of daily candles.
- Fixed entry logic: entry is now at the *next executable bar's open* after the
  signal bar (never the signal bar's close). Exit slippage is applied to stop
  and target fills. Positions are exited at session close (no overnight holds
  under the default MIS model). Zero-sized positions are rejected.
- Fixed position sizing to reserve capital across concurrent open positions so
  entries cannot double-spend equity. Capital reservation now uses each
  position's own entry price rather than a single current price.
- Fixed trade metrics: performance is calculated over completed round trips
  (entry+exit pairs), not fill legs. Win rate, avg R and P&L now reflect round
  trips.
- Fixed legacy cache startup failure: `_migrate_legacy_schema` adds the
  `trade_timestamp` column to pre-existing timestamp-less databases.
- Fixed holdout protection: reads are bounded before the holdout cutoff
  (default 2026-12-04); the cutoff cannot be moved later for a training run.
- Wired market-driven ranking into the PAPER discovery endpoint
  (`POST /api/dashboard/discovery`): the singleton `Discovery` instance is
  ordered by ranking score instead of arbitrary token order; open positions
  preserved; scan reports `sampled` vs `master` universe size.
- Added `HistoricalCache.load_nse_instruments()` method to load the NSE
  instrument universe from the most recent cached master file.
- All backend tests pass; LIVE_AUTO remains disabled; no real orders
  submitted. Live execution module unchanged.

## December 18, 2026 — Market-Driven Stock Discovery & Technical Analysis

- Added `market_data_cache.py`: a persistent SQLite OHLCV cache
  (`output/market-data/historical_cache.sqlite3`) with pluggable
  `HistoricalSource` implementations (`KotakHistoricalSource` for authenticated
  Kotak history, `NseHistoricalSource` as best-effort free NSE). Incremental
  daily updates fetch only missing trading dates; idempotent upserts. Validates
  missing, duplicate, invalid OHLC, negative-volume and future candles.
  Computes average volume, ATR (Wilder), volatility, RSI, EMA, VWAP and
  opening-range indicators. Tracks per-symbol and universe data coverage.
  Rate limiter with Retry-After support. Look-ahead bias prevented: candle
  loads are bounded by the requested end date.
- Added `market_ranking.py`: market-driven stock ranking that replaces arbitrary
  instrument-token ordering. Scores each eligible NSE instrument on liquidity,
  volatility, data quality and budget fit; screens on budget/liquidity/volatility/
  data-quality gates with a recorded rejection reason for every screened-out
  stock; produces a configurable 50-100 stock shortlist persisted as JSON.
- Added `strategy.py`: an extensible strategy interface with registered
  strategies (`opening_range`, `momentum`, `vwap`). Each strategy is pure and
  read-only, computes indicator values, and proposes entry/stop/target signals
  with no look-ahead bias. No order placement.
- Added `backtest.py`: historical replay and backtesting over cached candles
  with simulated fills, adverse slippage and NSE transaction charges via
  `accounting.estimate_charges`. Tracks equity curve, drawdown, win rate and
  average R. Holdout window excluded from backtesting and reserved for
  untouched evaluation.
- Defect corrections (review findings): single rupees->paise price conversion
  at the source boundary (no double conversion); intraday timestamped candles
  replace daily-only storage so opening range/momentum/VWAP operate on
  session bars; backtest side mapping fixed ("BUY"/"SELL" -> "B"/"S" for
  charge estimation); stop/target evaluated on subsequent bars with gap
  assumptions; zero-sized positions rejected; holdout defaults to 2026-12-04.
- Integrated market-driven ranking into the discovery workflow:
  `Discovery.set_ranking_order()` and `build_ranked_discovery()` order candidate
  evaluation by ranking score instead of arbitrary token order; open positions
  preserved; scan reports `sampled` vs `master` universe size.
- Added backend tests: `tests/test_market_data_cache.py` (40 tests),
  `tests/test_market_ranking.py` (12 tests), `tests/test_strategy.py` (13 tests),
  `tests/test_backtest.py` (7 tests), `tests/test_discovery.py` (8 ranking tests).
  All backend tests pass; LIVE_AUTO remains disabled; no real orders submitted.
  Live execution module (`live_execution.py`, `kotak_live.py`) unchanged;
  supervised MIS testing workflow preserved.

## December 17, 2026

- Fixed the `margin_preview.py` variable-shadowing defect: `evidence` was reused for both the broker RMS response and the operator cash-evidence journal record, so an absent cash record shadowed the RMS fields and prevented verified cash from being computed. RMS fields are now read from `rms`, and verified cash is computed separately via `reconcile_verified_cash`. Verified cash is now returned from the margin preview and used in the funding check.
- Added `Journal.save_cash_reconciliation`, `load_cash_reconciliation`, `invalidate_cash_reconciliation` and the `reconcile_verified_cash()` helper. Verified cash is reconciled once per India trading day and persisted; it is invalidated and recomputed against fresh broker data after any trade, order modification/cancellation, cash-evidence change (deposit/withdrawal/withdrawable balance), collateral change, or a new trading date. Persisted results are a display/cache aid; execution always recomputes verified cash from fresh broker Limits and margin responses. Net remains the buying-power cap for budget/display and never substitutes for verified cash in funding checks.
- Quote diagnostics verified correct: `_quote_error` (margin preview) flags a quote older than 30s or on a different India date; `fresh_quote()` (live execution) flags a quote older than 60s or on a different session date, plus stale/crossed/mismatched-session messages.
- Investigated programmatic MIS eligibility/cutoff verification: Kotak's available SDK methods have no eligibility or square-off-cutoff endpoint, so `mis_eligibility_confirmed` and `mis_cutoff_confirmed` remain operator confirmations revalidated daily via `Policy.require_mis_current()`. No broker confirmation is fabricated.
- Confirmed budget configuration already exists from the dashboard: `POST /api/dashboard/kotak/budget` (`set_budget`) writes `live_budget:<date>` and caps the allocation against verified cash/Net. No separate manual policy-JSON edit is required for the ₹100 budget; the dashboard form accepts it directly.
- Added regression tests for trading-day rollover: verified cash invalidation after a trade, after a new cash-evidence observation, on a new India date, and confirmation that verified cash does not carry forward to a new trading date.
- Fixed verified cash reset to zero after a completed trade: `kotak_live.funds()` now computes `available_cash = Net - Collateral` per OpenAlgo (Collateral defaults to 0 when not reported), and `verified_cash()` prefers the broker's order-affordability `available_cash` when NotionalCash reads zero but Net still holds cash, e.g. after a trade blocks margin. Collateral-only balances still cannot fund a buy; CollateralValue is used only when NotionalCash is zero AND an operator-verified withdrawable balance matches it exactly with zero margin used. Verified cash updates automatically from fresh Limits after every trade via existing invalidation — no repeated manual verification required. Daily budget limits, Net caps, RMS preflight, and duplicate-order protection are preserved.
- All 127 Python tests pass; all 14 Playwright e2e tests pass. LIVE_AUTO remains disabled; no real orders submitted.

## December 17, 2026 (continued)

- Corrected the Kotak funds parser in `kotak_live.py`: `CollateralValue` is the cash balance (not pledged collateral), `Collateral` is pledged-shares margin (never cash); available cash = Net - Collateral; returns `collateral_value`, `collateral`, `available_cash` fields. Updated `verified_cash()` and `funding_check()` in `live_execution.py` accordingly.
- Added `NSE_CALENDAR` with weekend/holiday checking, `current_trading_date()` to auto-determine the current NSE trading date in IST, and `SessionConfig`/`BrokerEligibility` dataclasses separating daily session configuration from broker eligibility confirmations.
- Added `Policy.mis_broker_cutoff` field (default 15:05 IST) for the independently verified broker square-off cutoff; internal safety cutoffs (`MIS_ENTRY_END`, `MIS_EXIT_WARNING`, `MIS_ESCALATE`) retained.
- Added dashboard endpoints `GET/POST /api/dashboard/kotak/trading-date` and `GET/POST /api/dashboard/kotak/mis-policy` allowing the operator to set the session date to a verified NSE trading date and configure MIS policy fields directly from the dashboard. Dashboard UI updated to show trading date, policy session date, match status, MIS broker cutoff, and eligibility confirmations.
- Added regression tests: `test_funds_parser_reports_collateral_value_as_cash_balance`, `test_same_day_pay_in_reflected_in_available_cash`, `test_same_day_pay_out_reduces_available_cash`, `test_pledged_share_collateral_never_counts_as_cash`, `test_utilized_margin_reduces_available_cash`, `test_trading_day_rollover_resets_cash_reconciliation`, `test_nse_calendar_skips_weekend`.
- All 122 Python tests pass; all 14 Playwright e2e tests pass. LIVE_AUTO remains disabled; no real orders submitted.

## December 16, 2026

- Restored the Git-ignored `.env` template with `NEO_CONSUMER_KEY`, `NEO_MOBILE_NUMBER`, `NEO_UCC` and `NEO_MPIN` keys so the dashboard can load Kotak credentials locally. Real values must be supplied by the operator and are never committed.
- Added `Policy.require_mis_current()`: MIS eligibility (`mis_eligibility_confirmed`) and cutoff (`mis_cutoff_confirmed`) confirmations are revalidated against today's India trading date before every MIS entry preview or placement. A new trading date requires fresh operator review with Kotak. Both confirmations default false.
- Improved `fresh_quote()` diagnostics: quote staleness and mismatched session-date errors now include the observed age and dates so operators can tell why a live Kotak quote is unavailable.
- Kept `LIVE_AUTO` disabled and did not submit real orders. All funding safeguards remain in place: verified cash excludes collateral, Net is used as the primary buying-power cap for budget/display, and every real buy requires fresh Limits, RMS margin validation and explicit operator authorization.
- Added regression tests for collateral-only funding, Net-capped verified cash, MIS date-scoped revalidation and MIS entry workflow. All 107 Python tests pass.
- Fixed credential-placeholder validation: `local_credential()` rejects `.env` values starting with `REPLACE_WITH_` before they reach the Kotak SDK.
- Fixed quote diagnostics: `read_rest_depth()` now includes the actual broker error message when Kotak returns an error response (e.g., session expired, rate limit), instead of a generic message.
- Resolved browser regression testing failures: installed Playwright Chromium browsers; all 14 e2e tests pass.
- Added collateral-as-cash support: `CollateralValue` is treated as effective available cash only when `NotionalCash` is zero, an operator-verified Neo withdrawable balance matches `CollateralValue` exactly, and `margin_used` is zero (no shares pledged). Genuine pledged-share collateral is never counted as cash. `verified_cash()` returns the effective cash source (`notional_cash`, `pay_in`, or `collateral_verified`). Dashboard and margin preview display the effective balance and its source. No double-counting of `CollateralValue`, `avlCash`, or `NotionalCash`. All funding safeguards (fee reserve, daily budget limits, margin API verification) preserved.
- Added regression tests for collateral-as-cash: verified when withdrawable matches and margin_used is zero; blocked when withdrawable doesn't match, when margin_used > 0 (pledged shares), and when NotionalCash exists (no double-counting). All 111 Python tests pass; all 14 e2e tests pass.
- Added `docs/guides/mis-policy-verification.md`: current-day MIS policy verification workflow (pre-market, per-trading-date, pre-entry, entry/exit, post-session).

## December 10, 2026

- Fixed MIS margin preview error handling: generic exceptions in quote reading (`margin_preview.py`) and the Margin API call now include the exception type name instead of being fully generic, so operators can see the actual failure cause (e.g., crossed quote, network error) rather than a generic message. The `/api/dashboard/mis-margin` 503 response likewise includes the exception type. All 103 tests pass.

## December 9, 2026

- Verified default launcher startup, broker session reuse, periodic reconciliation and observed expiry. Added dashboard quote lookup, explicit buy total, dated MIS statement matching and net P&L. Tested with 79 Python cases and 11 Edge cases.

- Added one-use browser order reviews, shared broker synchronization, separate CNC and MIS journal views, one-share intraday controls and local cutoff escalation. Added fee estimates, matched delivery accounting, statement reconciliation and a Windows launcher. Production evidence remains limited to the previously recorded CNC executions and read-only dashboard access.

- Kotak accepted the supervised one-share YESBANK sell. The order and trade books subsequently confirmed one share filled. Final holdings and actual charges remain pending.

## December 8, 2026

- Added broker-side sell preflight before and after authorization. The confirmation shows the quote timestamp, bid, ask and configured charge reserve. The 62-test Python suite passed, including stale-quote checks before and after confirmation.

- Verified the first supervised real CNC buy. YESBANK filled one share. The subsequent sell is recorded under December 9.
- Added local session reuse, read-only dashboard TOTP sign-in, session health and expiry display, SQLite-backed paper settings and live daily allocation, and browser paper controls. One browser login supported two later live broker refreshes.
- Resolved the dual-stack IP mismatch by forcing the managed Kotak HTTP transport to IPv4. Added margin-first affordability checks and a separate cash-only gate accounting conservatively for broker pay-ins, payouts and used margin.
- Audited the documentation and added permanent documentation maintenance instructions to AGENTS.md.

## Earlier milestones

- Added supervised CNC execution, durable order intents, broker-fill reconciliation, emergency stop and manual recovery controls.
- Added the WebSocket paper feed and Windows sharing retry behavior after interrupted external paper runs.
- Added opening-range replay, historical candle validation and the fixed 20-session baseline.
- Established the Python paper engine, local SQLite state, offline HTML reports and React dashboard.


See the [December 10 MIS readiness report](MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

December 10 IST refresh confirmed dashboard session reuse and flat YESBANK inventory. Two Limits responses failed validation. Recheck funding before any entry. Actual charges remain pending.

December 10 IST. Added opt-in redacted Limits tracing and regression tests. Confirmed upstream HTTP 424. Funding safeguards unchanged. See [MIS readiness](MIS_READINESS.md).

### Broker recovery and PAPER screening

Restart the backend to load these changes. MIS remains blocked pending fresh account checks and eligibility. Session health describes the last SDK request per method, not trade authorization. Selected transient reads retry twice after one and two seconds. Reads are spaced by 200 ms per session. Rate limits defer the affected read until Retry-After or a default minute. Never replay uncertain writes. Check orders and trades in Kotak before recovery.

The monitor revisits funds about once a minute after successful book sync. Failed, disconnected, previous India day or two-minute-old balances are unavailable. Buys still require fresh funds and margin. For open exposure monitor exits separately and use Kotak directly if the dashboard cannot recover. PAPER can continue with valid independent quotes.

Run python paper_screen.py SNAPSHOT.json on a ready adapter file for a PAPER shortlist. Defaults require a two-sided quote within 30 seconds, spread up to 50 bps and one share below INR 25 within INR 200 before fees. No orders. Exchange-wide discovery and dashboard integration remain planned.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

### December 10 IST opening integration check

All 12 Edge regressions passed. Dashboard restart, authenticated session reuse, automatic reconciliation and Limits recovery observed. Verified cash did not support entry. MIS skipped, eligibility unverified, no recorded MIS exposure. Broker writes disabled. Automatic PAPER selection retained two of 30 sampled instruments. The external watcher started with INR 200 simulated capital. Completion, fills and final costs await the closing report. Next verify funding and eligibility independently before supervised MIS.

### December 10 PAPER interruption

Kotak client-IP lookup intermittently returned the upstream dependency classification. Session reuse does not pin an outbound connection. Login, polling and real execution IP checks remain unchanged. Historical HTTP attempts were unavailable. The running dashboard omitted receipt times needed after disconnect. A publisher fix and redacted failure/recovery attempt logging in ignored output/broker-health.jsonl require a backend restart and fresh login. Six targeted tests passed. Verify actual engine recovery after activation. Report accepted coverage separately from fills. Zero accepted data means performance is unavailable. Do not infer missed trades or replay stale quotes.

December 10 IST: archived original PAPER run with 135 blocks and zero accepted snapshots. Resumed same journal after controlled restart. Engine rejected pre-disconnect data, recorded recovery at 09:52:05 IST and simulated its first fill. Eight feed tests passed. Final coverage and exits pending. Real writes disabled.

### Available Cash Balance mapping

Kotak documents Limits Net as available margin/cash and CollateralValue as collateral, including pledged securities. Margin avlCash is used for order affordability. Neither published definition establishes a cash-only equivalent of the app's Available Cash Balance. Retain conservative cash verification pending a broker-confirmed field excluding pledged funds and leverage. Fresh buy checks cap the greater of full purchase value and order margin plus the charge reserve against both cash and configured budget.

### Broker buying power and live allocations

The dashboard displays Limits Net as buying power. A fresh Net caps the uncommitted portion of a saved budget. Reserved and deployed capital still count against the total allocation. Saving a budget grants no order authority. Each buy checks fresh Limits and order-specific Margin with RMS and insufficient-funds validation. The full purchase price or required margin, whichever is higher, plus a reserve covering estimated charges must fit the budget and verified cash. A zero NotionalCash alone does not block allocation. Collateral remains excluded from cash verification. Do not use Net or avlCash alone as evidence of unencumbered cash.

## Dashboard MIS session date

Dashboard MIS now derives the effective IST session date for regular 2026 calendar days. The effective policy remains bound to order confirmation, and the broker cutoff cannot exceed 15:05 IST.

## Supervised MIS sell reliability

Dashboard MIS sell confirmation now performs a single mandatory fresh IP check near placement and removes the duplicate placement-check pass. Failed checks still prevent submission and require a fresh review.

## MIS entry limits and duplicate orders

Separated the configurable MIS daily entry limit from intent identity and per-entry exit protection. Existing policies default to one entry. Statement reconciliation now supports multiple pairs per date.

## External MIS exit reconciliation

Added authenticated local reconciliation for one unambiguous same-day external MIS exit. The journal links the verified broker fill to its entry and invalidates the cash reconciliation.

## Post-trade cash verification

Removed the missing-Collateral zero default. Corroborated alternate cash is checked against Net minus explicit Collateral and capped by avlCash. Used margin and payouts are applied once. Older reconciled snapshots are invalidated.

### Dashboard historical data pilot

Added a read-only Kotak daily and one-minute fetch through the existing dashboard session, with a bounded 40-stock sample, incremental SQLite caching, timestamp coverage, source permission acknowledgement, and comparative PAPER replay. Requests and replay stop before the reserved holdout. Broker data access remains pending live verification.

Historical fetch now starts with a one-stock diagnostic, captures sanitized broker codes and Retry-After, persists the cooldown, and expands in resumable batches after complete coverage.

Added pre/post daily OHLCV reconciliation, excluded-date reporting, and a single-session, one-minute Kotak diagnostic.


## Historical universe and amendment reserves

Fixed double counting of the buy reserve during amendments. Historical comparison now selects the newest dated master from before replay and reports universe, eligibility, and sample counts separately.


## Dashboard MIS buy confirmation

Remove duplicate Kotak IP lookups during dashboard MIS buy confirmation. Unavailable or mismatched verification still blocks placement.


## Automated PAPER strategy session

Connected the automated PAPER controller and strategy reports to dashboard Start. Prevent overwriting a prior strategy report that contains unresolved positions.

### Modular monolith refactor

- Relocated backend code into domain packages and grouped FastAPI and dashboard features. Preserved the original entry points, file locations and trading rules.
- Separated read-only PAPER dependencies, supervised policy, SQLite persistence and broker adapters.
- Added task-based agent navigation, architecture tests and a credential-free offline CI workflow. See the [migration report](architecture/modular-monolith-migration.md).
### PAPER evaluation preparation

- Added evaluation-mode configuration validation and extracted shared performance reporting. The strategy controller still operates a shared book. All 62 targeted PAPER bridge and session tests passed.
- Restored the legacy PAPER bridge import as an alias and moved evaluation configuration and shared performance reporting into the packaged implementation used by the controller.

### Phase 5 independent verification

- Added completed-minute filtering, serialized research report dedupe, corrected export metadata, isolated research test paths, and verified real research reads and downloads in Edge.

### Phase 5 PAPER restart recovery

- Added same-day durable SQLite checkpoints for shared and independent automated PAPER portfolios. Restart restores fills, positions, money and limits. It pauses entries and ignores replayed quotes while permitting verified exits.
- Retained unambiguous quotes from partial read-only batches so a missing symbol does not discard valid exit data for another portfolio. Duplicated responses invalidate the affected symbol.

### Phase 5 dashboard recovery and financial verification

- Added a browser regression that starts a PAPER session through the dashboard, terminates the backend, and starts the original setup through the dashboard after restart.
- Exposed verified holding time, win/loss streaks, mean realized R, current capital utilization and daily loss limit usage. New PAPER trades retain the original planned risk. Existing research SQLite records are preserved through a nullable column migration.
- Reconciled integer paise accounting and estimated charges with independent Decimal arithmetic. Trading limits, strategy parameters and tariff assumptions were preserved.
## Phase 5.5 on the research branch

- Skip unchanged equity-point writes while preserving corrections.
- Add PAPER operational health to research status and report metadata.
- Add offline readiness and soak launchers and a deterministic request-pacing simulator.
- Restrict export downloads to the reports root and display unavailable analytics explicitly.
- Label equity charts using the actual shared time domain.

## PAPER recorder remediation

Added transactional retry-safe recording of automated PAPER inputs and simulated execution, cache schema preflight and legacy daily-candle migration, and rights-cleared offline minute CSV import and quality reports. Recording remains off by default. [Verification evidence](testing/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](guides/historical-dataset-research.md)
