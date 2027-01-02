# Project status

## TejHQ historical watchlist pilot

The offline import and Market Data Health view are implemented. The pilot covers 90 planned sessions across the 14-stock watchlist and ends December 3, 2026. Dated NSE snapshot rows identify each EQ instrument by the reported ISIN. Offline verification passed 843 backend tests and 36 Edge tests. Real capture, real-data completeness and live screening remain unverified. Automated TejHQ collection is disabled pending exchange rights review. [Pilot guide](guides/market-data-pilot.md) · [Verification](testing/test-results.md#tejhq-market-data-integration-audit)

## Development checkpoint

India Night Trader is a PAPER-first platform for Indian equity discovery, repeatable strategy evaluation, and reviewed Kotak Neo execution. News, entry validation, dynamic selection and ranked admission remain research shadows. The daily pipeline is fixture-tested. The replay branch enforces decision timestamps, per-policy positions and India-date entry limits. Dashboard comparisons preserve scanner evaluation order for the first-eligible baseline, and promotion and displacement records identify the decision cycle. The daily pipeline bounds adjustments by action availability and effective date and preserves newer identities during backfills. These changes passed offline tests. Recorded-session admission and authorized historical dataset validation remain pending. Recorder capacity on a prospective session remains unverified.

[Independent checkpoint review](testing/development-checkpoint-2027-01.md)


## Intelligent Dynamic Stock Selection (Shadow)

A research-only dynamic stock scanner and shadow evaluation is implemented offline over the eligible dated NSE equity universe: staged filtering (master eligibility → cached daily evidence with budget affordability and modeled expenses → budgeted optional intraday evidence → scoring), explainable per-factor rankings with missing-information reporting, deterministic ORB/Momentum/VWAP suitability, isolated JSON snapshots, authenticated `/api/dashboard/dynamic-selection` routes and a Dynamic Selection dashboard panel with ₹100–₹100,000 budget scenarios and fixed-vs-dynamic comparison. The fixed 14-symbol baseline watchlist, baseline trades, positions, risk limits, orders and the Entry Validation Shadow are unchanged; ranking scores are 0–100 indices, not profit probabilities; NO SUITABLE STOCKS is a valid outcome. The January 1 discovery audit attributes the four-symbol completed-trade concentration to entry-admission limits and the late session start, not data coverage. 40 new offline regressions pass; the scanner contacts no broker and defaults to zero live calls. Authorized intraday/quote providers, operator market/sector evidence and chronological replay remain pending. [Architecture](architecture/dynamic-selection.md) · [Guide](guides/dynamic-selection.md) · [Audit](testing/discovery-audit-2027-01.md)

## Market and Sector Intelligence (Shadow)

A deterministic, optional, research-only market and sector intelligence shadow engine is implemented offline (Phases 1-6). It evaluates overall market conditions (NIFTY 50, BANK NIFTY, INDIA VIX, breadth, advance/decline, momentum, opening gaps, trend direction, historical volatility), sector performance for ten sectors (momentum, relative vs NIFTY, breadth, volatility, rankings using dated membership and official-vs-calculated-proxy distinction), individual stock relative strength (vs NIFTY, vs sector, relative volume, trend consistency, volatility-adjusted strength, liquidity, transaction costs) and strategy-condition compatibility for ORB, Momentum and VWAP (NO SUITABLE STRATEGY valid). It integrates with the dynamic scanner across four research modes (baseline / market only / sector only / combined), showing promotions, displacements, ranking changes and missing evidence while preserving original trading decisions. A Market Intelligence dashboard page is mounted with authenticated backend routes. All engines are PAPER-only, disabled by default, contact no broker, download no market data and fabricate no values. The independent audit restored the TejHQ baseline and verified the protected routes with synthetic fixtures. All 896 backend tests and 40 headless Edge tests passed. Data and ranked-admission limits are recorded in the architecture guide. [Architecture](architecture/market-sector-intelligence.md)

## PAPER Entry Validation Shadow

Opt-in capture is implemented for shared and independent strategy PAPER. Offline fixtures cover stale re-entry, quote evidence, restart and identical baseline outcomes. Prospective supervised live PAPER validation is pending. [Operator guide](guides/entry-validation-shadow.md)

## News validation and shadow evaluation

The project aims to support reproducible Indian-equity research, supervised PAPER sessions and explicitly authorized broker operations. The current news research phase uses the existing isolated SQLite journal, permission-gated providers and blind label workflow. A post-session evaluator compares completed INR 200 ORB fills with a point-in-time news-filtered subset. News does not affect PAPER execution, and LIVE_AUTO stays disabled. The dashboard opens a local comparison file.

Pending work includes independent human review, authorized scheduled feeds, comprehensive signal capture and a full independent counterfactual replay with intratrade marks. The next milestone is an unchanged INR 200 ORB PAPER run followed by a paired comparison. Review coverage before interpreting P&L. [Runbook and limitations](guides/news-shadow-evaluation.md)

Local checks passed for the full 624-test backend suite (602.114 seconds), 116 targeted news tests, six standalone architecture checks, the TypeScript and production Vite build, and one Edge browser test for opening a local comparison.

## Phase 7.1 audit

All 26 simulated fills reconciled to three flat portfolios and net INR −842.13. All 28 evidence checksums passed. Offline changes isolate HTML writes, expose dated scan/fill timing and provide a read-only standalone monitor. Live cutoff behavior remains unexercised. [Trade audit](testing/phase-7-dec-30-trade-audit.md)

## December 30, 2026 PAPER validation

The supervised Kotak REST session ran at `4198e0c`. The last recorded worker state was **complete** and the automated evidence assessment was **PARTIALLY VERIFIED**. The maximum accepted quote gap was 16.962166599998454 seconds, the minimum recorded REST spacing was 7.353554700001041 seconds, and recorded database write failures were 0. SQLite snapshot integrity results were {'research.sqlite3': ['ok'], 'strategy-checkpoint.sqlite3': ['ok']}. The Phase 7 merge gate remains open pending reconciliation and review of the local evidence archive.

## Phase 7 execution reliability

The isolated feature branch implements background live candle scans, prioritized monotonic REST pacing, a configurable PAPER cutoff buffer and System Health feed diagnostics. Kotak depth streaming is opt-in and locally mocked. End-to-end live cutoff, market-data gap, broker timestamps and stream entitlement are pending supervised verification. [Phase 7 architecture](architecture/execution-reliability.md) [Performance](testing/phase-7-performance.md)

Strategy Research is integrated into `main` at merge commit `eff3db9`. The December 29 independent PAPER session completed through close with all three strategies evaluated, 14/14 watchlist symbols with candles, and zero real orders. The 104.973-second quote gap, the two simulated cutoff exits recorded 185.714 ms late and the 15 ms API pacing discrepancy remain open. See the [December 29 closeout and merge record](testing/dec-29-pre-merge.md#december-29-closeout-and-merge).

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](testing/news-live-verification.md) and [quality evaluation](testing/news-quality-evaluation.md).

**Breaking News Intelligence (Phase 6, December 28, 2026)** was initially implemented and offline-tested on isolated branch `feature/news-intelligence` (worktree `india_night_trader_news`; before integration): four live-verified free RSS providers (Economic Times Markets, Mint Markets, CNBC-TV18 Markets, RBI Press Releases), isolated `output/news/news.sqlite3` persistence with duplicate/correction provenance, deterministic NSE symbol matching with ambiguity guards, explainable deterministic classification/scoring (heuristic only; not validated probabilities), optional loopback-only AI analysis disabled by default and mock-tested only, authenticated `/api/news/*` routes, look-ahead-safe point-in-time research and the six-section `NEWS INTELLIGENCE` dashboard view. News scores are research context only and never affect PAPER signals, risk controls or orders; PAPER remains default and `LIVE_AUTO` disabled. Live checks covered fetching the four public feeds only; no live local AI endpoint was verified. Verification: 545 backend tests OK (456.333 s; 463 baseline + 80 news + 2 architecture guards), 6 architecture checks, TypeScript/Vite production build and 29 Edge Playwright tests passed (26 baseline + 3 news spec). See [architecture](architecture/news-intelligence.md), [user guide](guides/news-intelligence.md) and [test results](testing/test-results.md).

Supervised MIS entry and exit were verified with Kotak. Automated PAPER strategy sessions support historical replay (default, mock-tested) and a separate prospective live read-only validation path.

The December 28 full-day PAPER configuration and Windows launcher passed offline validation in the main checkout (14/14 watchlist symbols in the dated local master, 6.5-second pacing). The December 28 shared session and December 29 independent session are documented in the [dated verification record](testing/dec-29-pre-merge.md). See the [full-day runbook](guides/paper-full-day.md).

External order-change reconciliation, reusable-capital accounting and the historical coverage/minute-reconciliation investigations were completed on December 21. The strategy signal bridge connecting intelligent stock ranking, strategy signals (ORB, Momentum, VWAP) and the PAPER trading engine was implemented and mock-tested on December 23. On December 24 a bounded prospective live PAPER validation ran against real consumer-key read-only market data: Momentum and VWAP entry/exit were live-exercised, while opening-range entry/exit were only observed later, on December 29. Historical replay blockers remain. Also on December 24 the PAPER-only Strategy Research platform (Phase 5) was implemented and offline-tested: shared/independent evaluation modes, isolated per-strategy portfolios sharing one immutable quote snapshot, Decimal analytics, SQLite research persistence/classification, 15-section morning reports, `/api/strategy-research/*` and the eight-panel dashboard section. Same-day checkpoint recovery passed offline process-crash, API and dashboard tests. The December 25–26 independent verification follow-up fixed stale quote marks after fully rejected quote batches, rendered independent portfolio fields for newly selected strategies, reconciled morning-report exports with persisted equity history and exercised nine synthetic full-day market regimes plus a four-size synthetic resource profile. On December 27, Phase 5.5 operational verification completed offline on `feature/strategy-research-platform`: PAPER health and report telemetry, guarded equity upserts, an offline readiness probe, a deterministic request-pacing model, one-hour and 6 h 15 min synthetic wall-clock soaks, and a repeatable combined fault campaign. Both soaks completed cleanly (0 database write failures, 0 open positions, duplicate lease blocked and SQLite `quick_check=ok` throughout). The zero-latency 14-symbol model shows a worst quote gap of 97.5 seconds and oldest candle age of 150.5 seconds from serial scans; no scheduling or freshness rules were changed. The December 29 live-market independent session completed through close with the timing findings above. Contract-note charges remain pending. The application runs locally on Windows. PAPER is the default and LIVE_AUTO is disabled.

As of December 29, 2026.

| Area | Status | Evidence or remaining work |
|---|---|---|
| Paper engine, SQLite and reporting | Implemented and tested | Synthetic replay, risk controls, offline HTML, report API and browser tests. |
| Breaking news intelligence (Phase 6) | Implemented and offline-tested; feeds live-fetched, AI mock-tested only | Isolated `backend/news` package and `output/news/news.sqlite3` journal; four verified free RSS providers (ET Markets, Mint Markets, CNBC-TV18 Markets, RBI Press Releases) with conditional GET, backoff and refresh cooldown; dedupe and append-only corrections; curated 81-profile NSE symbol matching with ambiguity guards; deterministic classification/scoring `news-rules-v1`/`deterministic_heuristic_v1` with 24 h half-life decay and conflict dampening (not calibrated probabilities); optional loopback-only local AI disabled by default; authenticated `/api/news/*` routes; look-ahead-safe point-in-time research; six-section `NEWS INTELLIGENCE` dashboard view. News scores never affect PAPER signals, risk controls or orders. Architecture guards keep news isolated from trading packages. Scheduled live collection is permission-blocked; curated (not full-market) symbol universe; live local AI endpoint unverified. See [architecture](architecture/news-intelligence.md) and [guide](guides/news-intelligence.md). |
| Paper dashboard settings, budget and controls | Implemented and mock-tested | Save settings, start, pause, resume and stop. The watcher runs in the backend. |
| Prospective live PAPER strategy validation | Implemented, mock-tested and live-exercised (bounded, incomplete) | `strategy.signal_mode` defaults to historical; explicit `live` uses read-only consumer-key 1-minute bars and quotes via `live_market_data.py` (no sign-in, order endpoints or cache writes), an optional NSE EQ watchlist up to 20 symbols, periodic rescans and per-strategy report/`/api/session` verification. A bounded December 24, 2026 PAPER run (12:41:31–13:06:31 IST, 1,500 s, stopped before close → `incomplete`) evaluated 14/14 watchlist symbols with 232 live 1-minute bars each in the final scan and recorded 5 simulated round trips (10 fills, all closed): Momentum and VWAP signal/actionable/entry/exit verified; opening-range signal/actionable verified but **entry/exit unverified** (BUY signals rejected after max concurrent/daily entry limits; SELL-without-position rejected). Modeled gross −₹126.13, estimated fees ₹43.59, net −₹169.72; virtual equity ₹1,00,000 → ₹99,830.28. Cache SHA-256 unchanged; no real orders; `LIVE_AUTO` disabled. The run loaded old 0.75 s pacing and recorded HTTP 429/cooldown rejections; 6.5 s default pacing is mock-tested, not yet live-observed. Details in [strategy validation](testing/strategy-validation.md). |
| Kotak login, IPv4, funds and session reuse | Live-verified | One dashboard login supported two later read-only broker refreshes. The managed client resolved the dual-stack IPv6 mismatch by binding to IPv4. |
| Kotak REST depth and WebSocket paper feed | Live-verified in scoped runs | REST quotes and a WebSocket depth change were observed. The standalone feed drove simulated fills. Full-session reliability of the dashboard-managed REST worker remains pending. |
| Cash-only funding | Implemented, mock-tested and observed live | The raw broker pay-in rose after a same-day deposit. The supervised funding check excluded collateral and accepted verified cash. `verified_cash()` uses reported cash (NotionalCash), optionally raised only by a confirmed pay-in when pay-out and used-margin fields are present, deducts payouts and used margin, and caps by Net and broker avlCash. After a completed trade NotionalCash can read zero while Net still holds cash; `kotak_live.funds()` now computes `available_cash = Net - Collateral` per OpenAlgo and `verified_cash()` uses it so verified cash no longer resets to zero post-trade. Collateral-only balances cannot fund a buy. Net is used as the primary buying-power variable for budget caps and display. Verified cash updates automatically from fresh Limits after every trade via existing invalidation — no repeated manual verification required. |
| Dynamic live budget and capital | Implemented and mock-tested; Dec 21 journal verified | SQLite persists allocation by India date; dashboard enforces fresh cash on saves. `Journal.capital()` uses FIFO open lots, reflects realized P&L in reusable capital (actual net when documented, otherwise gross), separates estimated vs actual charges, and keeps cumulative daily spending/MIS entry counts distinct. Dec 21 journal: reusable/remaining ₹99.96 on ₹100 allocation, reserved/deployed ₹0, gross −₹0.04, estimated charges ₹0.01, actual/net pending, spending ₹18.53, entries 1/1. Closing does not reset the daily entry limit. |
| Supervised YESBANK CNC BUY | Live-verified | December 8 at 10:36:31 IST. One share filled. Order and trade books agreed. |
| YESBANK CNC settlement and SELL | Live-verified | Both one-share CNC fills confirmed. Final inventory cleared. Actual charges await statements. |
| Supervised MIS BUY #1 | Live-verified | Matched in the broker records. |
| Supervised MIS SELL #1 | Live-verified | Matched in the broker records. |
| Supervised MIS BUY #2 | Live-verified | Matched in the broker records. |
| Supervised MIS SELL #2 | Live-verified | Matched in the broker records. |
| Modify, cancel and ambiguous-order recovery | Implemented and mock-tested | Local modify/cancel and ambiguous-order recovery are mock-tested; external broker modifications, cancellations, rejections and partial-fill transitions are detected during sync, recorded as deduped append-only `order_events` with immutable original limit price, and shown in the dashboard. No production modification, cancellation or external order change has been verified. Emergency stop blocks new writes as described in the runbook. |
| Opening-range strategy research | Implemented offline | Historical baseline lost ₹7.51 after modeled costs. December 4 onward is reserved for holdout evaluation. |
| Auto discovery, multiple strategies, Ollama and Oracle Cloud | Planned | Ollama and Oracle Cloud remain planned. Automatic stock discovery and multiple strategies are implemented in `market_data_cache.py`, `market_ranking.py` and `strategy.py` (see row below); Ollama integration and Oracle Cloud evaluation are outside the current implementation. |
| Market-driven stock discovery & ranking | Implemented, mock-tested | `market_data_cache.py` persistent OHLCV cache, `market_ranking.py` scorer/screener, `strategy.py` extensible strategy interface (opening-range/momentum/VWAP), `backtest.py` replay with same-session execution, MIS cutoff enforcement (15:05 IST), charges & slippage. Ranking score, indicators and rejection reasons recorded per stock. Strategy Intelligence dashboard serves ranked candidates with ORB/Momentum/VWAP signals, estimated charges, coverage stats and "Why this stock?" explanations. Strategy comparison script (`compare_strategies.py`) runs all three strategies on identical data. All data labeled by source (historical). Latest full backend suite: 463 tests pass in 226.504 s (December 27, 2026 operational verification; four architecture checks passed separately in 0.966 s). The December 26 run passed the TypeScript/Vite build and 26 Playwright regressions; see [test results](testing/test-results.md). Prospective live read-only strategy validation is implemented and live-exercised (see row above). NSE automated collection prohibited by NSE terms; use Kotak or operator-supplied CSV. |
| Market and sector intelligence (shadow) | Implemented, mock-tested | Deterministic research-only shadow engine (Phases 1-6): market conditions (NIFTY 50, BANK NIFTY, INDIA VIX, breadth, momentum, gaps, volatility), sector performance for ten sectors (dated membership, official vs calculated proxy), stock relative strength, strategy compatibility (ORB/Momentum/VWAP), four-mode dynamic scanner comparison, Market Intelligence dashboard page and authenticated `/api/dashboard/market-sector-intelligence/*` routes. PAPER only, disabled by default, no broker contact, no external downloads, no fabrication. The independent audit restored the TejHQ baseline and verified the protected routes with synthetic fixtures. All 896 backend tests and 40 headless Edge tests passed. Data and ranked-admission limits are recorded in the architecture guide. [Architecture](architecture/market-sector-intelligence.md) |
| Historical dashboard pilot | Implemented and mock-tested; daily-only live-verified through 40; full-mode live attempt returned partial | Daily-only read-only Kotak batches 1–40 verified with cache reuse and 12 confirmed daily absences; current cache holds 4,120 candles (2,348 daily across 40 symbols through `2026-12-03` plus 1,772 intraday `20MICRONS-EQ` rows over 9 sessions), 12 daily absences, 0 minute absences and zero holdout rows. Phase A (mock-tested, no new live requests): configurable target up to 200 stocks, pre-fetch cached budget/liquidity prioritization with recorded rejections, validated cache reuse, missing-span resume, per-run request cap, cooldown/auth stop and dashboard/API controls plus sign-in/permission checklist. Phase B: strict `minute_day_reconciles()` guard retained; redacted `minute_day_reconciliation()` reasons and unresolved-session UI added. Cached evidence: 3 of 9 sessions fail (`2026-11-23` volume −3.398%, `2026-11-26` −1.503%, `2026-11-27` low ₹177.25 vs ₹176.00 and volume −4.914%); prior single-day vs multi-day response differed in 7/172 bars for `2026-12-03`. Raw payload comparison for failing sessions is blocked pending authorized signed-in read-only diagnostic/rate budget; no candles fabricated or validation weakened; expanded live coverage and real-data strategy comparison remain unverified. |
| Supervised MIS buy/sell readiness | **Live-verified** | Margin-preview variable-shadowing defect fixed; `verified_cash` returned from the margin preview and used in funding checks. Persistent per-day cash reconciliation (`cash_reconciliation:<date>`) with invalidation after trades, order modifications/cancellations, cash-evidence changes, collateral changes, or a new India trading date. Verified cash never substitutes for Net. MIS entry requires fresh live quote, verified cash, margin preview, daily revalidated MIS eligibility/cutoff confirmations, explicit operator arming, and one-time challenge per action. LIVE_AUTO remains disabled. Supervised MIS fills were verified. Statement charges are pending. |

The broker trade book does not supply complete actual charges. Reconcile charges with the contract note and ledger. No supported retail sandbox was verified. Local services stay available only while the host and backend remain running, and a restart requires fresh authentication.

See [test results](testing/test-results.md) and the [execution runbook](architecture/live-execution.md).

Dashboard placement, modification, cancellation, session reuse and intraday controls are implemented and mock-tested. Production dashboard writes and account-specific MIS eligibility remain unverified. Matched CNC fills explain the delivery offset. Final zero broker inventory and statement-backed charges remain pending. See the [pilot gates](guides/supervised-mis.md).

## December 9 readiness check

The default Windows launcher, browser authentication, automatic order and trade sync, session reuse and expiry were observed locally. The dashboard build, 80 Python tests and 11 Edge tests passed. A later broker sync cleared the CNC offset. Actual charges need statement evidence. The first MIS test is blocked on fresh verified cash, a flat instrument, reviewed session settings, account eligibility and the applicable broker cutoff. No live MIS order was sent.


See the [December 10 MIS readiness report](MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

December 10 IST refresh confirmed dashboard session reuse and flat YESBANK inventory. Two Limits responses failed validation. Recheck funding before any entry. Actual charges remain pending.

December 10 IST. MIS blocked pending a successful fresh Limits response. See [MIS readiness](MIS_READINESS.md).

### Broker recovery and PAPER screening

Restart the backend to load these changes. MIS remains blocked pending fresh account checks and eligibility. Session health describes the last SDK request per method, not trade authorization. Selected transient reads retry twice after one and two seconds. Reads are spaced by 200 ms per session. Rate limits defer the affected read until Retry-After or a default minute. Never replay uncertain writes. Check orders and trades in Kotak before recovery.

The monitor revisits funds about once a minute after successful book sync. Failed, disconnected, previous India day or two-minute-old balances are unavailable. Buys still require fresh funds and margin. For open exposure monitor exits separately and use Kotak directly if the dashboard cannot recover. PAPER can continue with valid independent quotes.

Run python paper_screen.py SNAPSHOT.json on a ready adapter file for a PAPER shortlist. Defaults require a two-sided quote within 30 seconds, spread up to 50 bps and one share below INR 25 within INR 200 before fees. No orders. Exchange-wide discovery and dashboard integration remain planned.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

### December 10 IST opening integration check

All 12 Edge regressions passed. Dashboard restart, authenticated session reuse, automatic reconciliation and Limits recovery observed. Verified cash did not support entry. MIS skipped, eligibility unverified, no recorded MIS exposure. Broker writes disabled. Automatic PAPER selection retained two of 30 sampled instruments. The external watcher started with INR 200 simulated capital. Completion, fills and final costs await the closing report. Next verify funding and eligibility independently before supervised MIS.

Opening follow-up: PAPER watcher reported disconnected while the Kotak outbound IPv4 endpoint showed upstream dependency failure. Discovery quotes alone do not establish engine feed health. Verify accepted timestamps and recovery in the closing report.

The adapter published fresh quotes for both selected symbols again at 09:36:06 IST. Continued availability remains under observation.

09:45 IST follow-up: watcher running but disconnected again, no accepted timestamp, whatsmyip upstream dependency failure. Automatic retry remains active.

### December 10 PAPER interruption

Kotak client-IP lookup intermittently returned the upstream dependency classification. Session reuse does not pin an outbound connection. Login, polling and real execution IP checks remain unchanged. Historical HTTP attempts were unavailable. The running dashboard omitted receipt times needed after disconnect. A publisher fix and redacted failure/recovery attempt logging in ignored output/broker-health.jsonl require a backend restart and fresh login. Six targeted tests passed. Verify actual engine recovery after activation. Report accepted coverage separately from fills. Zero accepted data means performance is unavailable. Do not infer missed trades or replay stale quotes.

December 10 IST: archived original PAPER run with 135 blocks and zero accepted snapshots. Resumed same journal after controlled restart. Engine rejected pre-disconnect data, recorded recovery at 09:52:05 IST and simulated its first fill. Eight feed tests passed. Final coverage and exits pending. Real writes disabled.

### Available Cash Balance mapping

Kotak documents Limits Net as available margin/cash and CollateralValue as collateral, including pledged securities. Margin avlCash is used for order affordability. Neither published definition establishes a cash-only equivalent of the app's Available Cash Balance. Retain conservative cash verification pending a broker-confirmed field excluding pledged funds and leverage. Fresh buy checks cap the greater of full purchase value and order margin plus the charge reserve against both cash and configured budget.

### Broker buying power and live allocations

The dashboard displays Limits Net as buying power. A fresh Net caps the uncommitted portion of a saved budget. Reserved and deployed capital still count against the total allocation. Saving a budget grants no order authority. Each buy checks fresh Limits and order-specific Margin with RMS and insufficient-funds validation. The full purchase price or required margin, whichever is higher, plus a reserve covering estimated charges must fit the budget and verified cash. A zero NotionalCash alone does not block allocation. Collateral remains excluded from cash verification. Do not use Net or avlCash alone as evidence of unencumbered cash.

## Dashboard MIS session date

Dashboard MIS session-date selection is implemented for regular 2026 NSE cash sessions. Live MIS order submission, fills and statement reconciliation remain pending.

## Supervised MIS sell reliability

A supervised MIS entry filled in production. In-app sell confirmation was blocked by the broker IP endpoint. A direct Neo exit filled and broker positions returned flat. The dashboard journal does not yet reconcile that external exit. The updated in-app exit requires a new supervised production verification.

## MIS entry limits and duplicate orders

Configurable sequential MIS entries and per-entry exit linking are implemented. Live verification of multiple supervised entries and an in-app MIS exit remains pending.

## External MIS exit reconciliation

The direct Neo MIS exit was matched in production using authenticated order and trade records. Broker exposure and deployed journal capital cleared. The in-app sell path still awaits a production fill.

## Post-trade cash verification

The post-trade cash rule requires explicit pledged collateral, complete broker adjustments and corroborating operator evidence for the alternate cash basis.

The PAPER historical dashboard pilot supports timestamp coverage, incremental Kotak downloads and comparative replay before the holdout. Daily-only Kotak access, staged expansion through 40 symbols, cache reuse and live PAPER ranking are verified read-only (below). Full mode (daily-first fetch, reconciled broker-confirmed no-trade minutes, and strategy comparison on complete one-minute symbols), the 09:15–09:29 IST opening-range window and per-bar walk-forward replay are implemented and mock-tested. A first live read-only full-mode batch 1 returned `partial` with zero confirmed no-trade minutes and no comparison, so live full-mode completion and real-data strategy comparison remain unverified.

An early live Kotak historical fetch was throttled before any candles were stored. The old process did not retain the exact code or Retry-After. The one-stock diagnostic and staged expansion were added in response. Structural diagnostics capture HTTP 200 response shape (status, interval echo, candle count) to `output/live-test/historical_debug.json` for post-hoc diagnosis when validation rejects a successful response. A "Daily History Diagnostic" button on the Historical Data dashboard requests daily candles for 20MICRONS-EQ only, captures the full redacted response structure and exact validation failure, verifies the interval format (D versus 1D), preserves the rate-limit cooldown and the December 4 holdout, and stores candles only if all checks pass. The live probe returned uppercase "SUCCESS" with no interval field; the parser now accepts case-insensitive status and treats a missing interval as matching the request while still rejecting conflicting values.

The 20MICRONS-EQ daily diagnostic stored all 21 regular-session bars through December 3. It previously reported 22 response rows without retaining the excluded row. One-minute access was later verified read-only: 172 trade-minute bars for `2026-12-03` reconciled with the daily volume and high/low. A later live full-mode batch 1 returned `partial` with zero confirmed no-trade minutes and no comparison (below).

## December 19, 2026 — Daily-only Kotak historical verification

Read-only live verification in daily-only mode against the signed-in dashboard session; sample counts are separate from the 2,435-instrument NSE master.

- **Verified:** daily-only download, gradual expansion and reuse for batches 1, 5, 10, 20, 40 and a repeat at 40. All requests and attempts used interval `D`; no `1min` data was requested; `comparison` stayed null with `compared_symbols: 0`. Batch coverage:
  - 1 stock: `20MICRONS-EQ` 59/59 daily bars (reused 59 from cache in the post-fix run; initial run stored 38, reused 21).
  - 5 stocks: 5/5 complete, 295/295 daily bars (reused 295; initial run stored 59, reused 236 across cooldown resumes).
  - 10 stocks: 10/10 complete, 590/590 daily bars (reused 590; initial run stored 59, reused 531 with one out-of-grid response row skipped).
  - 20 stocks: 20/20 resolved, 1,179/1,180 present, 1 broker-confirmed absence (`GANGESSECU-EQ` 58/59 for `2026-09-29`), 0 unresolved (reused 1,179).
  - 40 stocks: 40/40 resolved, 2,348/2,360 present, 12 broker-confirmed absences across 3 symbols, 0 unresolved (stored 118, reused 2,230, skipped 2 already-cached enclosing-range rows, after 10 automatic 60-second cooldown waits for `HTTP 429`).
  - 40 repeat: complete, stored 0, reused 2,348, zero broker attempts and zero failures.
- **Verified:** incremental reuse from the persistent cache works between stages and cooldown resumes; `HTTP 429` rate-limit handling preserved and resumed after the 60-second fallback. Live historical calls used `fallback_used: true` and returned `HTTP 200`.
- **Verified cache state:** 2,348 rows / 40 symbols, all source `kotak_dashboard_history`, dates `2026-09-07` through `2026-12-03`, zero rows dated `2026-12-04` or later, zero intraday timestamps. The `daily_absences` table holds 12 records: `GANGESSECU-EQ` 1, `SHRIKRISH-EQ` 3, `SONAL-EQ` 8; none overlaps a stored candle and no candle was fabricated. Those three very low-volume names report raw completeness 0.983, 0.949 and 0.864 and were rejected on price.
- **Verified live ranking (40-symbol sample, PAPER research only):** shortlist **1**, rejected **39**. Shortlist: `MADHAVIPL-EQ` (MADHAV INFRA PROJECTS L), price INR 7.97, average volume 178,883, relative volume 1.86, ATR 4.91%, completeness 1.0, score 59.51. Rejections: 37 `Price above max 25.0`, 1 `Avg volume below 50,000` (`DGCONTENT-EQ`), 1 `Relative volume below 1.0` (`NECLIFE-EQ`). The earlier 20-symbol ranking produced 0 shortlist and 20 rejections. No order was submitted.
- **Verified (read-only diagnostics, December 19, 2026):** daily OHLCV reconciliation for `20MICRONS-EQ` matched 21/21 cached daily bars against a fresh `D` response (`2026-11-03` to `2026-12-03`, missing 0); one out-of-grid Sunday special-session row (`2026-11-08`) was ignored and not stored. One-minute access for `20MICRONS-EQ` on `2026-12-03` returned HTTP 200 `SUCCESS` and stored 172 valid bars; volume and high/low reconcile with the daily bar. Kotak returns trade-minute bars only and omits minutes without trades, so the session covers 172/375 expected grid timestamps (203 missing). The no-trade minute policy and opening-range/backtest fixes were subsequently implemented and mock-tested. Cache at that stage held 2,348 daily rows plus 172 intraday rows for `20MICRONS-EQ` on `2026-12-03`, zero rows on or after `2026-12-04`.
- **Live full-mode batch 1 (read-only, December 19, 2026) — `partial`:** after restart and fresh operator sign-in, `daily_only: false` ran on `20MICRONS-EQ` and stayed at batch size 1. Daily reused 59/59. One `1min` request (`2026-11-20`–`2026-12-03`, `fallback_used: true`, HTTP 200, `SUCCESS`, 1,777 candles) stored 1,772 valid bars across 9 sessions and skipped 5 rows; coverage was 1,772/3,375 present, 0 confirmed no-trade minutes, 1,603 unresolved missing, fresh through `2026-12-03 15:29 IST`. The chunk did not pass the malformed/invalid-free confirmation guard, so `minute_absences` stayed empty. Independently, 3 of 9 sessions fail `minute_day_reconciles()` (`2026-11-23` volume −3.40%, `2026-11-26` −1.50%, `2026-11-27` low mismatch and −4.91%); a follow-up single-day `1min` diagnostic for `2026-12-03` returned 172 candles (0 ignored, 0 storage-rejected) but 7 bars differed from the full-range response and restored that day's reconciliation (+0.41%). `compared_symbols: 0`; no strategy comparison; no order; `LIVE_AUTO` not enabled. Cache now holds 2,348 daily rows across 40 symbols plus 1,772 intraday rows for `20MICRONS-EQ` across 9 sessions (`2026-11-20`–`2026-12-03`), 12 `daily_absences`, 0 `minute_absences`, zero rows on or after `2026-12-04`. Real-data strategy comparison remains unverified.
- **Tests:** 282 backend tests pass; dashboard production build passes; 14 Playwright tests pass. `HistoricalJob.start()` advances batch size only after `complete`, and the UI labels a `partial` action `Retry batch of N stocks (daily only)`.

Daily-only historical downloads are now the default mode. The `HistoricalJob` supports gradual expansion through batch sizes 1, 5, 10, 20, 40 stocks, respecting Kotak's documented 180-day daily API limit. Date ranges exceeding the limit are automatically split into multiple requests. One-minute data is never requested in daily-only mode, eliminating repeated blocked intraday requests. Stock ranking runs on available daily data regardless of mode.

## December 21, 2026 — First verified intraday MIS round trip

The first real intraday MIS BUY and SELL completed entirely through India Night Trader on December 21, 2026.

- **Symbol:** YESBANK-EQ
- **Quantity:** 1 share each side
- **Buy fill:** Verified in the broker trade book.
- **Sell fill:** Verified in the broker trade book.
- **Gross P&L:** −₹0.04 before charges
- **Sell linked to buy:** via `entry_order_key` in the journal
- **Remaining MIS exposure:** Zero (positions show `net_quantity: 0` for YESBANK-EQ)
- **Capital after trade:** allocated ₹100.00, reserved ₹0, deployed ₹0, reusable/remaining ₹99.96 after the realized loss −₹0.04 (updated; earlier ₹100 display omitted realized loss), gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net −₹0.05, actual charges/net pending, cumulative daily spending ₹18.53, MIS entries today 1/1
- **Cash reconciliation:** verified cash ₹217.60 from source `collateral_verified` (NotionalCash=0, Net=217.60, CollateralValue=217.64, MarginUsed=0.04, withdrawable=217.64)
- **LIVE_AUTO:** Disabled throughout
- **Actual charges:** Pending contract note

### Execution journal evidence

The journal at `output/live-test/journal.sqlite3` records both orders in state `COMPLETE` with matching broker states. The sell order carries `entry_order_key`, linking it to the buy. The `fills` table records both fills with correct prices and timestamps. The `capital()` function confirms zero reserved and zero deployed capital after the round trip, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net −₹0.05, actual charges/net pending, reusable/remaining ₹99.96 on the ₹100 allocation, cumulative daily spending ₹18.53 and MIS entries 1/1. The `mis_positions` snapshot shows `net_quantity: 0`. No external order-change events are recorded for these orders; original limits are present.

### Verified-cash rollover investigation

The verified-cash reset after trading-day rollover is **working as designed**. The rollover mechanism is implicit: each day's reconciliation is stored under key `cash_reconciliation:<YYYY-MM-DD>`. On a new IST date, `load_cash_reconciliation()` returns `None` for the fresh date, `_snapshot_still_valid()` returns `False`, and `verified_cash()` recomputes from fresh broker data. This is the correct safeguard behavior — verified cash never carries forward across trading dates without revalidation against fresh broker Limits. Tests `test_verified_cash_does_not_carry_forward_to_new_trading_date` and `test_trading_day_rollover_resets_cash_reconciliation` confirm this. The post-trade recovery (NotionalCash=0 but Net holds cash) is handled by `available_cash = Net - Collateral` per OpenAlgo production evidence. No safeguard weakening is needed or performed.

## December 21, 2026 — External change reconciliation, reusable capital, coverage expansion and minute investigation

### Task 1 — external order-modification reconciliation (implemented, mock-tested)

Root cause: broker sync previously reconciled fills and local actions but did not persist the submitted limit separately or detect broker-side limit changes, external cancellations/rejections or partial-fill transitions; a changed broker limit overwrote the only stored limit and external changes could be missed. The journal now stores immutable `orders.original_limit_price` (backfilled during migration and set on new intents/external MIS recovery imports) and append-only `order_events` with deterministic unique `dedupe_key`. Event kinds are `EXTERNAL_MODIFY` (old/current price), `EXTERNAL_CANCEL` (only when no local cancel action exists), `EXTERNAL_REJECT`, `PARTIAL_FILL` (state/executed-quantity transition) and `LOCAL_MODIFY_CONFIRMED`. Duplicate syncs are idempotent; broker MKT limit `0` is ignored; a local cancel/modify is not mislabeled. Only when a change candidate exists does sync fetch `KotakGateway.history()` once (now accepting direct and double-wrapped response envelopes); if history is unavailable, the event records `NULL` and sync still succeeds. `Journal.view()` exposes `original_limit_price`, `events`/`order_events` and `externally_modified` and tolerates legacy schemas. Dashboard order rows show current vs original price, external-change marker and event history. Mocked regression tests cover all these cases; no production external modification has occurred, and Dec 21 orders have no external events.

### Task 2 — Dec 21 capital and P&L verification (live journal verified; fixes mock-tested)

Root causes/defects fixed: `capital()` previously zeroed an entire product's deployed capital when any sell completed and did not reflect realized losses in available capital; estimated charges were not reported by `reconcile_mis()` and could be confused with actual pending charges; daily cumulative spending and MIS entry counts were recomputed inconsistently from all entries. Capital now tracks FIFO open buy lots (linking MIS via `entry_order_key`), computes deployed cost from remaining lots, realizes same-day gross P&L and estimated charges/net, uses actual net once documented charges exist for every realized lot/fill (prorating partial fills/lots) and otherwise gross in reusable capital. `_new_intent_check()` checks reusable capital and `mis_entries_today`, so closing a position does not reset daily entry limits. Verified from the Dec 21 journal: 2 MIS orders complete, zero remaining MIS exposure, reserved/deployed zero, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net P&L −₹0.05, actual charges/net `None` pending contract note; with ₹100 allocated, reusable/remaining capital ₹99.96, cumulative daily spending ₹18.53, MIS entries 1/1. Closing the position remains blocked for a second entry at limit 1; mock test with limit 2 allows the next preview. No actual charges/net are claimed until contract-note/statement reconciliation.

### Task 3 — expandable historical coverage Phase A (implemented, mock-tested; no new live collection)

`historical_dashboard.py` adds configurable `target_size` (1–200; `coverage_target` alias) and `max_requests` (default 100, max 1000), plus `max_price_inr`/`budget` and `min_average_volume`. Before any broker request, `prioritize_candidates()` uses only cached daily evidence available as of the window end to reject symbols already over the budget or under the liquidity floor with explicit reasons, score eligible cached symbols first and place uncached symbols deterministically after them; state records `selection`, `candidate_rejections`, `requested_ranges`, `coverage_ratio`, `target_met`, `covered_symbols` and `coverage_target_met`. Validated cached bars are reused, only contiguous missing date spans are requested (split for Kotak interval limits), and `max_requests` stops further calls with a paused reason. HTTP 429/401/403 or deferred cooldown diagnostics stop further requests in the run and report `paused_reason`/`cooldown_until`; persisted cooldowns remain honored by `DashboardKotak`. Daily-only mode still requests only `D` and never `1min`; the December 4 holdout clamp is unchanged. `report_api.py` validates boolean `daily_only` and forwards options; `HistoricalData.tsx` adds controls, Kotak sign-in/permission instructions, alerts and selection/rejection/coverage/request displays. Existing cache is unchanged: 4,120 candles (2,348 daily across 40 symbols through `2026-12-03` plus 1,772 intraday `20MICRONS-EQ` rows over 9 sessions), 12 daily absences, 0 minute absences, zero holdout rows. No authorized live expanded (>40) coverage run was made in this update; live sign-in/data permission and rate budget are operator prerequisites.

### Task 4 — minute reconciliation Phase B investigation (cached evidence; strict guard retained)

`minute_day_reconciles()` still enforces the strict ±1% volume and exact high/low guard; `minute_day_reconciliation()` now adds redacted reason and volume/high/low differences, and `HistoricalJob` records `minute_reconciliation_failures` for the dashboard. Cached evidence (no new broker request): 1,772 bars across 9 `20MICRONS-EQ` sessions, 162–257 bars/session, first 09:15–09:17 IST, last 15:29 IST, gaps up to 15 missing minutes, 118–213 of 375 expected minutes missing, no zero-volume bars. 3/9 sessions fail: `2026-11-23` volume 38,125 vs 39,466 (−3.398%), `2026-11-26` 36,163 vs 36,715 (−1.503%), `2026-11-27` low ₹177.25 vs daily ₹176.00 and volume 27,398 vs 28,814 (−4.914%). Prior single-day vs multi-day payload for `2026-12-03` differed in 7/172 bars; the single-day refresh reconciled (+0.41%). Root cause assessment: the strict guard is rejecting genuine broker minute-vs-daily aggregate inconsistency, at least one daily trade omitted from minute bars and/or query-range aggregation drift; exact mechanism unproven. Blocker: raw broker payloads for failing sessions were not retained and fresh comparison needs an authorized signed-in read-only diagnostic with rate/cooldown budget; no repeated throttled retries or NSE scraping. Proposed fix/next step and full table are in [market data](architecture/market-data.md#minute-reconciliation-investigation-phase-b): bounded single-day diagnostic for only the three failing sessions; if single-day reconciles, consider session-chunked 1min requests with request-budget accounting; otherwise keep strict guard and unresolved `partial` status without weakening validation or fabricating candles. Real-data full-mode comparison remains unverified.

### Task 5 — verification (mocked vs live separated)

Full backend suite: **296 tests OK** (`python -m unittest discover -s tests -q`). Dashboard TypeScript/Vite production build: **passed** (`tsc --noEmit && vite build`). Playwright browser suite: **16 passed** (`npm run test:e2e`, including new historical-data and order-reconciliation specs). New mocked tests cover external change events/dedupe, gateway history envelopes, legacy view/migration, estimated/actual charges and reusable capital/daily limit, historical target/prioritisation/reuse/resume/request cap/cooldown/API validation, and reconciliation detail. Live verification in this pass is limited to reading the existing Dec 21 journal and cached historical data; no new live broker writes, no order modification/cancellation, no new historical network requests, and LIVE_AUTO remains disabled. PAPER remains the default and all existing safeguards are intact.

## December 22, 2026 — Audit findings resolved

Four previously partial findings from the December 21 audit are now fixed. All 296 backend tests pass.

- **P1 — Cumulative daily spending cap:** `_new_intent_check()` now includes `capital["cumulative_reserve"]` (all reserves committed for the day, including completed entries whose reserves have been released from the open-order total) in the cumulative calculation. This prevents multiple concurrent intents from each passing the cap individually while their combined spending plus reserves exceed the daily allocation, and also counts reserves for completed entries. Buy amendments now also enforce the cumulative cap, counting the amended order once alongside all other day's commitments.
- **P1 — Stale approval after external modification:** `dashboard_orders.py` `confirm()` now compares the exact reviewed state instead of allowing any state in `{"PENDING", "PARTIAL"}`. `amend()` accepts optional `reviewed_state`, `reviewed_limit` and `reviewed_timestamp` parameters and re-checks all three after its own refresh, closing the window where external changes (including price-only changes) between the confirm-check and amend-refresh went undetected. The final pre-submit check in `amend()` now re-reads and verifies all reviewed fields immediately before reserving the amendment for submission.
- **P2 — Stale cached minute absences:** `HistoricalCache` gains `purge_minute_absences(source)`. `historical_dashboard.py` calls this at the start of each non-daily-only run to invalidate absences cached under the old heuristic. The regression test is updated to expect `partial` status and unresolved missing minutes for inferred gaps.
- **P2 — Historical selection look-ahead:** `selection_as_of` changed from `minute_start` to `minute_start - timedelta(days=1)` so selection only uses data strictly before the first replayed decision. The instrument universe is now approximated as point-in-time by filtering out instruments with no cached daily evidence within the lookback window (when the cache already has data from a prior run), reducing look-ahead bias from the current universe definition.
- **P2 — Broker history under SQLite write lock:** Already fixed on December 21.


## Historical universe and amendment reserves

Amendments count their buy reserve once. Historical intraday replay requires a pre-replay master snapshot and reports master, eligible, and sampled counts separately.


## Dashboard MIS buy confirmation

The dashboard MIS buy confirmation now uses the same single fresh IP verification as the sell. The updated buy path passed mock regressions.

## December 23, 2026 — Strategy signal bridge (Phases C, D, E)

`paper_strategy_bridge.py` implements the strategy signal integration plan Phases C, D and E, connecting intelligent stock ranking, strategy signals (ORB, Momentum, VWAP) and the PAPER trading engine.

### Phase C — Strategy Signal Feed

`StrategySignalFeed` reads the current shortlist from `market_ranking.py`, loads the latest session's minute bars (or daily bars for daily-only mode), runs all three registered strategies via `strategy.py`, and produces a signal feed with entry, stop, target, confidence and rejection reasons per candidate. Pure, read-only signal generation. No orders, no broker access.

### Phase D — Decision Engine

`DecisionEngine` translates strategy signals into concrete entry/exit decisions with risk management:
- **Entry decision:** Signal is BUY + within entry window (09:15–14:30 IST) + before MIS cutoff (15:05 IST) + budget available + no open position + within entry count limits + not after daily loss limit.
- **Exit decision:** Open position + (signal is SELL OR stop hit OR target hit OR MIS cutoff reached OR session close).
- **Position sizing:** Risk-based (risk per trade determines quantity, capped by max position size).
- **Slippage model:** Adverse slippage (5 bps default) on entry and exit fills.
- **Charge model:** Uses `accounting.estimate_charges("MIS", ...)` for modeled estimates.

### Phase E — Budget and Risk Management Integration

The decision engine enforces:
- `max_concurrent_positions` (default 1 for MIS).
- `max_daily_entries` (default 2, configurable).
- `max_daily_loss` (default ₹50; stops new entries after loss limit hit).
- `max_position_size` (default ₹10,000; caps per-position cost).
- Capital reservation on signal proposal; release on exit.
- Daily spending tracking distinct from allocation.

### Top-level orchestrator

`PaperStrategySession` connects the signal feed, decision engine and performance reporting into a single entry point for PAPER strategy-driven sessions.

### Verification

- **33 new mock tests** in `tests/test_paper_strategy_bridge.py` covering signal proposals, decision engine entry/exit logic, risk limits, slippage, position sizing, performance reporting and PAPER safeguards.
- **332 backend tests pass** (`python -m unittest discover -s tests -q`).
- **Dashboard TypeScript/Vite production build passed.**
- **16 Playwright browser tests pass.**
- No broker writes, no real orders. LIVE_AUTO remains disabled. PAPER remains the default.


## Automated PAPER strategy session

Dashboard automation and its reports are implemented and mock-tested. Live readiness remains pending a dated NSE master and complete cached candles for the pre-holdout signal date.

The isolated modular monolith branch packages the existing application, preserves the Windows launcher and adds architecture regression checks. See the [migration report](architecture/modular-monolith-migration.md) and [offline verification](testing/test-results.md) for scope and evidence.
PAPER evaluation configuration and shared performance reporting preparation passed 62 targeted offline tests. Independent book execution is implemented, mock-tested and offline-tested (see the December 24 Strategy Research platform row above): shared mode remains the default; independent mode isolates each strategy's virtual PAPER portfolio under one shared immutable quote snapshot, persists deduped research records in SQLite, computes Decimal analytics and exports 15-section morning reports. December 29 verified independent PAPER operation through close with zero real orders. LIVE_AUTO remains disabled.
The [Phase 5 independent review](testing/phase-5-independent-review.md) tracks offline fixes and verification. Verified recovery after a worker process kill and across a fresh FastAPI lifespan, with preserved fills and daily limits.

Phase 5 financial checks reconcile slipped fills, modeled charges, deployed cost, equity, and realized and unrealized P&L against an independent Decimal ledger. Holding time, streaks, realized R and utilization are exposed in the dashboard. Older evidence may leave metrics unavailable.
## Phase 5.5 operational checks

The research branch includes local PAPER health status, operational report metrics, an offline readiness probe, a deterministic request-pacing model, paced synthetic soak/fault utilities and guarded equity writes. As of December 27, 2026:

- **Wall-clock synthetic soaks (offline, disposable SQLite):** one-hour (3,600.342 s internal, 59,392,000 B peak working set) and 6 h 15 min (22,500.196 s internal, 72,802,304 B peak working set) runs with `--symbols 5 --mode independent --regime failed_breakout` exited 0 with `status: complete`, 378 checkpoint commits, 360 quote batches, 4 fills, 2 closed trades, 0 open positions, 0 database write failures, one injected disconnect/stale interruption recovered, duplicate owner-lease lock blocked on every sample and `quick_check=ok` on all sampled databases. These are synthetic fixture measurements, not broker or live-market evidence.
- **Combined fault campaign:** `python -B -m scripts.utilities.fault_campaign_paper` passed both scenarios: `combined_day` completed with 237/244 accepted batches (97.13% availability), 10 injected fault kinds, 5 provider failures, 7 recoveries and 2 cutoff exits; `cutoff_missing` stayed `incomplete` with 2 open positions, 25 consecutive failures and a decodable checkpoint. Both databases passed `quick_check` with 0 write failures.
- **Pacing and monitoring limits:** serial scans at 6.5-second spacing model a worst quote gap of `(N + 1) × 6.5` seconds and worst candle age of `66 + (N - 1) × 6.5` seconds (14 symbols: 97.5 s and 150.5 s; 20 symbols: 136.5 s and 189.5 s). Scans stop starting at 15:02 IST for a 15:05 deadline; quote-only monitoring continues to 15:30. Live signal evaluation has no candle-age threshold, and long scans can delay stop/target/cutoff quote observations. Proposed fixes (quote interleaving, SFeed evaluation, incremental candle-contract probe, observability) are documented but not implemented; no freshness or cutoff safeguard was weakened.
- **Monday preflight (offline):** `check-paper-readiness.cmd` with `PAPER_PYTHON` passed dependencies, build, config, schedule, disposable SQLite, disk and holdout-date checks; zero standalone watchers. Main checkout `start-paper-full-day.cmd --validate-only` passed for 2026-12-28 with 14/14 symbols and 6.5-second pacing; prepared output directory absent. Broker/dated master, target report directory and dashboard worker ownership remain `NOT VERIFIED`. The main checkout is on `main` (`a9b6a01`) without Phase 5/5.5 changes; the research worktree lacks `.venv`/`output/discovery` and its full-day launcher ignores `PAPER_PYTHON`. Choose and provision the intended checkout before Monday launch.
- **Remaining pending:** December 29 timing findings, full-session verification for the dashboard-managed worker, and contract-note actual charges.

See the [Phase 5.5 evidence](testing/phase-5-5-performance.md) and [operational readiness guide](guides/paper-operational-readiness.md).

## PAPER market recorder

The optional recorder and authorized local CSV research import are implemented with offline PAPER equivalence and fault evidence. Recording stays disabled by default. A prospective observation requires a separately authorized feed and retention scope. [Verification evidence](testing/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](guides/historical-dataset-research.md)
