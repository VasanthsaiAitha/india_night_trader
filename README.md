# India Night Trader

**Market Intelligence** runs an opt-in four-mode research comparison over dated local evidence. [Architecture and data gates](docs/architecture/market-sector-intelligence.md)

**Market Data Health** reports historical coverage for the 14-stock TejHQ NSE watchlist pilot. The pilot imports authorized local captures into a separate database and protects the December 4, 2026 holdout. Provider collection is disabled pending exchange rights review. [Pilot guide](docs/guides/market-data-pilot.md)

The research-only **Dynamic Selection Shadow** evaluates the eligible dated NSE equity universe with a staged, explainable scanner and records what it would select independently for a virtual budget. PAPER research only; the fixed baseline, trades, positions, risk limits and orders are unchanged. Ranked replay enforces timestamp and session limits, preserves scan order for the first-eligible baseline, and reports admission changes per cycle. Daily adjustments respect corporate-action effective and availability dates. See the [architecture](docs/architecture/dynamic-selection.md) and [operator guide](docs/guides/dynamic-selection.md).

Opt-in **PAPER Entry Validation Shadow** captures entry evidence and compares independent hypothetical rules against the executed baseline. See the [operator guide](docs/guides/entry-validation-shadow.md).

[News shadow evaluation runbook](docs/guides/news-shadow-evaluation.md)

The [December 30 PAPER audit](docs/testing/phase-7-dec-30-trade-audit.md) reconciles 13 trades and records the outstanding live cutoff and monitoring checks. See the [standalone PAPER monitor](docs/testing/phase-7-dashboard-validation.md) for read-only session monitoring.

Phase 7 adds offline-tested PAPER candle scan isolation, a deadline buffer, a shared REST pacing gate and local health metrics. Kotak streaming is opt-in and requires supervised verification. See the [architecture](docs/architecture/execution-reliability.md) and [PAPER validation runbook](docs/testing/phase-7-live-validation.md).

Strategy Research is available on `main`. See the [December 29 independent PAPER closeout](docs/testing/dec-29-pre-merge.md#december-29-closeout-and-merge) for live-market evidence and open timing issues.

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](docs/testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](docs/testing/news-live-verification.md) and [quality evaluation](docs/testing/news-quality-evaluation.md).

India Night Trader monitors Indian-market quotes, applies configured paper rules, and produces a morning report for review in US time. **PAPER is the default.** The supervised Kotak CNC and MIS workflow requires explicit operator authorization for each broker write. **LIVE_AUTO is disabled.** The first real intraday MIS round trip completed on December 21, 2026 (YESBANK-EQ, buy ₹18.53 / sell ₹18.49).

## Start here

- [Local setup and commands](docs/guides/local-setup.md)
- [Dashboard guide](docs/guides/dashboard-guide.md)
- [Breaking news intelligence guide](docs/guides/news-intelligence.md)
- [Project status and verification](docs/PROJECT_STATUS.md)
- [Architecture and documentation index](docs/README.md)

## Offline demo

```powershell
python night_trader.py replay --input data/demo_quotes.jsonl --output output/demo
```

Open `output/demo/report.html`. Use the demo config as supplied for the dated sample. Use a fresh output directory for a different configuration. With the same directory and config, SQLite prevents replaying old snapshots as new trades.

## Current workflow

The supervised sell checks a current Kotak depth quote, sellable holdings and margin before authorization and again before submission. Delivery authorization still requires operator verification in Kotak Neo.

Save a paper budget, watchlist and India-time schedule in **Paper Session Setup**. Start, pause, resume or stop from the dashboard. The local Python backend continues while the browser is closed and the computer remains awake. Synthetic paper mode requires no broker access. For external quotes, connect Kotak through the loopback dashboard.

Choose **Strategy automation** in **Paper Session Setup** to select ORB, Momentum and/or VWAP strategies, set max concurrent positions and choose a signal mode: **Historical cached sessions** (default) or **Prospective live read-only data** with an optional NSE EQ watchlist of up to 20 symbols. Historical mode ranks point-in-time cached history (latest completed NSE date before today and before the December 4 holdout) and evaluates only complete cached 375-minute sessions or broker-confirmed no-trade absences. Live mode evaluates today's read-only consumer-key Kotak 1-minute bars and quotes without signing in, writing historical cache rows or touching the holdout; live requests are paced and HTTP 429 cooldowns are recorded instead of retried rapidly. Both validate fresh quotes and simulate long-only PAPER BUY/SELL fills with the configured budget, position size, per-trade risk, daily loss, daily entry, slippage, estimated MIS charges and 15:05 IST MIS cutoff. Stale, missing or incomplete data is rejected with explicit reasons recorded in the report. The strategy report shows scan counts, selection/rejection reasons, provenance, per-strategy performance, simulated fills and per-strategy live verification (`signal`, `actionable_signal`, `entry`, `exit`), marking a leg verified only when observed. Automated strategy mode is PAPER-only; no real orders are submitted and LIVE_AUTO remains disabled. The actual live run record and remaining unverified legs are in [strategy validation](docs/testing/strategy-validation.md), with design details in the [strategy integration plan](docs/architecture/strategy-integration-plan.md).

The PAPER-only **Strategy Research** platform adds shared (default) or independent per-strategy virtual portfolios with isolated cash, positions, limits and counters sharing one immutable market-data snapshot per update, Decimal analytics with explicit unavailable metrics, a deduplicated SQLite research journal, 15-section non-overwriting JSON/CSV/HTML morning reports and `/api/strategy-research/*` endpoints. The dashboard **STRATEGY RESEARCH** section provides configuration, live monitoring, comparison, visual analytics, trade exploration, "Why this trade?" explanations, historical sessions, market-data health and entry validation shadow results. Offline tests include real FastAPI and React verification of recorded synthetic sessions and exports. Same-day restart of open portfolios passed an offline browser test using the real dashboard and a restarted FastAPI process. A synthetic nine-regime full-day matrix, an optional resource-profile CLI, one-hour and 6 h 15 min wall-clock synthetic soaks and a combined synthetic fault campaign exercise the real PAPER controller with disposable SQLite. Live-market independent-mode validation and measured live broker pacing remain pending. No broker orders, account pooling or automatic strategy promotion exist; see the [strategy research guide](docs/guides/strategy-research.md) and [architecture](docs/architecture/strategy-research.md).

The research-only **Breaking News Intelligence** module (Phase 6, branch `feature/news-intelligence`) ingests four verified free public RSS feeds (Economic Times Markets, Mint Markets, CNBC-TV18 Markets, RBI Press Releases) into an isolated `output/news/news.sqlite3` journal with conditional GET, backoff/cooldowns, duplicate/correction provenance, curated NSE symbol matching with ambiguity guards and explainable deterministic classification/scoring. The deterministic engine requires no AI; optional loopback-only local AI assessment is disabled by default and mock-tested only. The authenticated `/api/news/*` API and the dashboard **NEWS INTELLIGENCE** section provide provider health, feed filters, event explanations, symbol conflict summaries and look-ahead-safe point-in-time research. News scores are research context only and never affect PAPER signals, risk controls or orders. See the [news intelligence guide](docs/guides/news-intelligence.md) and [architecture](docs/architecture/news-intelligence.md).

Kotak confirmed both one-share YESBANK CNC fills and the first intraday MIS round trip (December 21, 2026). The [dashboard](docs/guides/dashboard-guide.md) supports supervised previews, orders, changes, cancellations and synchronization. Double-click `start-dashboard.cmd` after setup. The [MIS pilot](docs/guides/supervised-mis.md) is live-verified for a single supervised entry/exit. Broker sync now records external order modifications, cancellations, rejections and partial-fill transitions in an append-only event history while preserving the original limit; closing a position does not reset daily entry limits, and realized losses reduce reusable capital. The dashboard shows reusable capital separately from cumulative daily spending and estimates separately from contract-note charges (actuals remain pending). See [inventory and charges](docs/architecture/accounting.md) and [live execution](docs/architecture/live-execution.md).

Use **Get fresh quote** before selecting a limit. **Statement reconciliation** records actual charges for a completed CNC pair or a dated MIS pair. The launcher and automatic dashboard broker sync were verified on December 9. The [intraday readiness gates](docs/guides/supervised-mis.md) remain open.

## Tests

From the repo root, run `python -m unittest discover -s tests`. From `dashboard`, run `npm run build` and `npm run test:e2e`. See [test results](docs/testing/test-results.md) for dependencies and coverage.

Keep `.env`, live policy details, execution journals, raw account data and local output out of Git. See the [roadmap](docs/ROADMAP.md) and [changelog](docs/CHANGELOG.md).


See the [December 10 MIS readiness report](docs/MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

### Broker recovery and PAPER screening

Restart the backend to load these changes. MIS remains blocked pending fresh account checks and eligibility. Session health describes the last SDK request per method, not trade authorization. Selected transient reads retry twice after one and two seconds. Reads are spaced by 200 ms per session. Rate limits defer the affected read until Retry-After or a default minute. Never replay uncertain writes. Check orders and trades in Kotak before recovery.

The monitor revisits funds about once a minute after successful book sync. Failed, disconnected, previous India day or two-minute-old balances are unavailable. Buys still require fresh funds and margin. For open exposure monitor exits separately and use Kotak directly if the dashboard cannot recover. PAPER can continue with valid independent quotes.

Run python paper_screen.py SNAPSHOT.json on a ready adapter file for a PAPER shortlist. Defaults require a two-sided quote within 30 seconds, spread up to 50 bps and one share below INR 25 within INR 200 before fees. No orders. Exchange-wide discovery and dashboard integration remain planned.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](docs/architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

### December 10 IST opening integration check

All 12 Edge regressions passed. Dashboard restart, authenticated session reuse, automatic reconciliation and Limits recovery observed. Verified cash did not support entry. MIS skipped, eligibility unverified, no recorded MIS exposure. Broker writes disabled. Automatic PAPER selection retained two of 30 sampled instruments. The external watcher started with INR 200 simulated capital. Completion, fills and final costs await the closing report. Next verify funding and eligibility independently before supervised MIS.

### December 10 PAPER interruption

Kotak client-IP lookup intermittently returned the upstream dependency classification. Session reuse does not pin an outbound connection. Login, polling and real execution IP checks remain unchanged. Historical HTTP attempts were unavailable. The running dashboard omitted receipt times needed after disconnect. A publisher fix and redacted failure/recovery attempt logging in ignored output/broker-health.jsonl require a backend restart and fresh login. Six targeted tests passed. Verify actual engine recovery after activation. Report accepted coverage separately from fills. Zero accepted data means performance is unavailable. Do not infer missed trades or replay stale quotes.

### Available Cash Balance mapping

Kotak documents Limits Net as available margin/cash and CollateralValue as collateral, including pledged securities. Margin avlCash is used for order affordability. Neither published definition establishes a cash-only equivalent of the app's Available Cash Balance. Retain conservative cash verification pending a broker-confirmed field excluding pledged funds and leverage. Fresh buy checks cap the greater of full purchase value and order margin plus the charge reserve against both cash and configured budget.

### Broker buying power and live allocations

The dashboard displays Limits Net as buying power. A fresh Net caps the uncommitted portion of a saved budget. Reserved and deployed capital still count against the total allocation. Saving a budget grants no order authority. Each buy checks fresh Limits and order-specific Margin with RMS and insufficient-funds validation. The full purchase price or required margin, whichever is higher, plus a reserve covering estimated charges must fit the budget and verified cash. A zero NotionalCash alone does not block allocation. Collateral remains excluded from cash verification. Do not use Net or avlCash alone as evidence of unencumbered cash.

## Dashboard MIS session date

Supervised dashboard MIS derives the session date from the verified NSE calendar and IST clock. It requires exact-order authenticated RMS, fresh quotes, full verified cash, and separate operator authorization.

## Supervised MIS sell reliability

Dashboard MIS sell confirmation rechecks the covered position, quote, RMS and the broker-observed IP before placing an operator-authorized exit.

## MIS entry limits and duplicate orders

The local account policy can set mis_daily_entry_limit. It defaults to 1. Each completed and reconciled MIS round trip can be followed by another supervised entry within the configured count and cumulative cash budget.

## External MIS exit reconciliation

A verified direct Kotak Neo MIS exit can be reconciled through the local recovery endpoint without submitting any broker order.

## Post-trade cash verification

Cash funding requires a corroborated cash balance. Missing pledged collateral cannot turn Net into verified cash.

For the PAPER historical pilot, sign in through the existing Kotak dashboard and open **Strategy Intelligence → Historical Data**. See the [market data guide](docs/architecture/market-data.md) for permissions, coverage and cache reuse.

The historical fetch probes one stock first and defaults to daily-only mode, requesting only daily (`D`) candles; without an explicit target, expansion moves through 5, 10, 20 and 40 stocks after a complete batch. The dashboard/API also accept a configurable coverage target up to 200 stocks, maximum price per share, minimum average daily volume and request cap (default 100). Candidate prioritization uses only cached daily budget/liquidity evidence available before retrieval, records skipped-before-fetch reasons, reuses validated cached bars, requests only missing trading-date spans, honors persisted rate-limit cooldowns and pauses on auth/rate diagnostics. A "Kotak sign-in and historical-data permission" checklist is shown in the panel. Isolated broker-omitted daily bars can be recorded as broker-confirmed absences without fabricating candles, while empty/sparse daily responses remain incomplete. Full mode (`Fetch Daily + Intraday`) requests daily bars then 14 days of one-minute bars, and records omitted regular-session minutes as broker-confirmed no-trade minutes only when each session reconciles with the cached daily bar (exact high/low, volume within 1%); strategies receive only traded bars and no candle is fabricated. The opening range uses the 09:15–09:29 IST session window (sparse traded bars supported), and backtest replay enters at the next same-session bar open, exits stop-before-target on subsequent bars, and force-closes at the 15:05 IST MIS cutoff with adverse slippage on entry and exit. The December 4 holdout is excluded.

Live daily-only verification on December 19, 2026 completed batches 1, 5, 10, 20 and 40 plus zero-request reuse at 40; the 40-symbol sample (2,348 stored daily bars, 12 broker-confirmed daily absences across 3 very low-volume symbols) produced the first live non-empty PAPER ranking with one shortlist candidate and 39 rejections. The cache remains 4,120 candles (2,348 daily across 40 symbols plus 1,772 intraday rows for `20MICRONS-EQ` across 9 sessions), 12 `daily_absences`, 0 `minute_absences`, zero holdout rows. Full mode remains `partial`: cached evidence shows 3 of 9 sessions fail the strict reconciliation guard (`2026-11-23`, `2026-11-26`, `2026-11-27`), and a prior single-day vs multi-day response differed in 7 of 172 bars for `2026-12-03`. The strict guard is retained; no candles were fabricated or validation weakened. Raw payload comparison for the failing sessions is blocked pending an authorized signed-in read-only diagnostic with rate-limit budget. The expanded coverage policy and reconciliation diagnostics are implemented and mock-tested (374 backend tests pass, dashboard build passes, 20 Playwright tests pass). See the [market data guide](docs/architecture/market-data.md) for verified coverage, detailed Phase A/Phase B evidence and blockers.

Historical Data includes daily reconciliation and a one-minute diagnostic for the last regular session before the holdout.


## Historical universe and amendment reserves

Intraday historical comparisons require a dated NSE master captured before replay begins. Coverage reports the full master, eligible instruments, and selected sample separately.


## Dashboard MIS buy confirmation

Supervised dashboard MIS confirmation uses one fresh broker IP verification after order checks.

## Full-day prospective PAPER session

Use the [Windows runbook](docs/guides/paper-full-day.md) for the dated launcher, read-only data and session reports.

The local backend is organized as a modular monolith. The FastAPI composition root is `backend.main:app` and the Windows launcher continues to use `report_api:app`. See [AGENTS.md](AGENTS.md) for development rules and the [migration report](docs/architecture/modular-monolith-migration.md) for implementation paths.
PAPER strategy configuration recognizes an evaluation mode (`shared` default or `independent` per-strategy portfolios). The Strategy Research platform is implemented and offline-tested; a live-market independent-mode PAPER run remains pending. See the [strategy research architecture](docs/architecture/strategy-research.md) and [user guide](docs/guides/strategy-research.md).
For offline verification and the current merge gate, see the [Phase 5 independent review](docs/testing/phase-5-independent-review.md).

Research metrics include timed holding intervals, win/loss streaks, realized R from the planned risk stored at entry, capital utilization and daily loss limit utilization. See the [Phase 5 offline verification](docs/testing/phase-5-independent-review.md).
## PAPER operational checks

The research worktree includes an [offline readiness checker, synthetic soak launcher and fault campaign](docs/guides/paper-operational-readiness.md). See the [pacing and persistence investigation](docs/testing/phase-5-5-performance.md) for measured limits, completed synthetic soak/fault results and remaining live-market verification.

## Optional PAPER market recording

Capture approved data already used by automated PAPER and inspect the resulting local audit. [Recorder and offline research guide](docs/guides/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](docs/guides/historical-dataset-research.md)
