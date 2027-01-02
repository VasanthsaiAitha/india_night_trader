# Development roadmap

Market and Sector Intelligence still needs authorized index closes, historical membership, a pre-holdout instrument master, and comparable adjustment provenance. Ranked-admission validation needs separate timestamped signal-cycle evidence. [Acceptance and data gates](architecture/market-sector-intelligence.md#local-data-and-access-gates)

## TejHQ pilot gate

Obtain and record authorization for NSE-derived data access and retention, then import the bounded private capture and review actual watchlist coverage. The offline pipeline and dashboard are available on `feature/real-market-data-integration`. Any prospective screening requires a separately authorized source with current evidence and a separate evaluation plan. [Pilot guide](guides/market-data-pilot.md)

## Checkpoint priorities

The February 28, 2027 engineering target is an auditable PAPER research workflow with authorized data provenance, verified point-in-time reads, measured discovery coverage, and bounded recording. Corporate-action horizons, ranked admission timing and session limits, and cycle-level admission comparisons are implemented. Recorded signal arrival and exit evidence remain part of the prospective validation target. Qualify a local data source, validate source timestamps and exit evidence and, under separate authorization, measure queue pressure, retention, capture completeness and timing at the approved watchlist size. Keep the protected holdout reserved and LIVE_AUTO disabled.

[Independent checkpoint review](testing/development-checkpoint-2027-01.md)


## Dynamic stock selection

Shadow-phase dynamic selection is implemented offline (staged scanner, explainable rankings, budget scenarios, isolated snapshots, dashboard panel). Next: authorized read-only intraday/quote providers with explicit call budgets, operator-supplied market-direction and sector evidence, chronological replay against recorded sessions before any profitability interpretation, and a decision on optional in-session shadow capture that never gates exits. [Architecture](architecture/dynamic-selection.md) · [Guide](guides/dynamic-selection.md) · [Audit](testing/discovery-audit-2027-01.md)

## Market and sector intelligence

A deterministic, optional, research-only market and sector intelligence shadow engine is implemented offline (Phases 1-6): market conditions, sector performance, stock relative strength, strategy compatibility and four-mode dynamic scanner comparison, with a Market Intelligence dashboard page and authenticated backend routes. It is PAPER-only, disabled by default, and contacts no broker or external market data. Next: operator-supplied market-direction and sector evidence feeding the dynamic scanner, and chronological replay before any profitability interpretation. [Architecture](architecture/market-sector-intelligence.md)

## Prospective PAPER entry rules

Collect supervised Entry Validation Shadow evidence using the registered 60-second scan-age threshold and independent rule comparisons. Review coverage, overlaps and cost sensitivity before considering a separate chronological replay. [Operator guide](guides/entry-validation-shadow.md)

Collect independently reviewed news labels and run the INR 200 paired ORB research evaluation over multiple PAPER sessions. [Evaluation runbook](guides/news-shadow-evaluation.md)

## Next Phase 7 milestone

Collect supervised REST-only evidence of exposure through the advance exit window, read-only dashboard operation and per-position monitoring during scans. Keep the merge gate open. [Cutoff validation](testing/phase-7-cutoff-validation.md) · [Research backlog](research/strategy-improvement-backlog.md)

## December 30, 2026 PAPER validation

The supervised Kotak REST session ran at `4198e0c`. The last recorded worker state was **complete** and the automated evidence assessment was **PARTIALLY VERIFIED**. The maximum accepted quote gap was 16.962166599998454 seconds, the minimum recorded REST spacing was 7.353554700001041 seconds, and recorded database write failures were 0. SQLite snapshot integrity results were {'research.sqlite3': ['ok'], 'strategy-checkpoint.sqlite3': ['ok']}. The Phase 7 merge gate remains open pending reconciliation and review of the local evidence archive.

## Phase 7 readiness gate

The feature branch contains offline-tested PAPER timing and monitoring changes. Keep REST as the default for the next supervised validation. Measure cutoff exits, per-symbol quote cadence, REST starts and scheduler contention before promoting streaming. Validate shadow candle data with a verified trade feed and authorized broker bars. [Supervised validation](testing/phase-7-live-validation.md)

Strategy Research is integrated into `main`. Follow up on quote observation during serial scans, cutoff execution timing and measured broker pacing before marking the operational gate passed. See the [December 29 closeout and merge record](testing/dec-29-pre-merge.md#december-29-closeout-and-merge).

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](testing/news-live-verification.md) and [quality evaluation](testing/news-quality-evaluation.md).

Before enabling live automated news collection, document authorization for retrieval and excerpt retention for each provider and update the code-owned permission matrix. Keep the scheduler disabled on fresh journals. Human quality adjudication and live loopback AI verification remain pending.

## Current gate

The December 29 independent PAPER run completed through close. The operational timing findings remain open under the operator-authorized software merge. Follow the [Windows runbook](guides/paper-full-day.md) for future dated runs.

Supervised MIS entry and exit have been verified with Kotak.

1. **Verified:** Completed YESBANK CNC inventory verification (December 9). Zero holdings and zero CNC position.
2. **Verified:** First intraday MIS round trip (December 21, 2026). Buy ₹18.53 / sell ₹18.49, both fills confirmed, zero residual exposure, sell linked to buy via `entry_order_key`.
3. **Verified:** Sequential supervised MIS round trips and flat final exposure.
4. **Verified from journal:** Dec 21 MIS accounting reconciles both orders with reserved/deployed zero, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net −₹0.05, reusable/remaining capital ₹99.96 on the ₹100 allocation, cumulative daily spending ₹18.53 and MIS entries today 1/1. Closing the position does not reset the daily entry limit. Actual charges/net await the contract note.
5. **Implemented and mock-tested:** External broker order changes (modify, cancel, reject, partial-fill transition) are recorded on sync as deduped `order_events` with immutable original limit; local confirmations remain distinct and missing history is never invented. No production external modification verified.
6. **Implemented and mock-tested (Phase A):** Configurable historical coverage target up to 200, cached-evidence prioritization, budget/liquidity pre-fetch rejections, validated cache reuse, missing-span resume, request cap, cooldown/auth pause and dashboard/API controls. Existing live daily-only cache remains 40 symbols / 2,348 bars; expanded live coverage awaits authorized signed-in Kotak run.
7. **Implemented and mock-tested (Phase B, strict guard retained):** Cached evidence shows 3/9 sessions fail `minute_day_reconciles()` and a prior multi-day vs single-day `1min` response differed in 7/172 bars. Raw payload comparison for failing sessions is blocked pending an authorized read-only diagnostic with rate budget; no validation weakening or candle fabrication.
8. **Implemented, mock-tested and live-exercised (bounded, incomplete):** Prospective live PAPER validation with explicit `strategy.signal_mode: "live"` and `live_market_data.py` (read-only consumer-key 1-minute bars and quotes, no sign-in/order endpoints/cache writes). A 25-minute December 24, 2026 run on 14 watchlist symbols recorded 5 simulated round trips and verified Momentum and VWAP entry/exit; opening-range entry/exit remain unverified, the run stopped before configured close, and the 6.5-second default pacing is mock-tested only. Historical replay blockers above are unchanged.
9. **Pending:** Reconcile the contract note and cash ledger for actual charges and net realized P&L on both the CNC pair and the MIS pair, then update local statement evidence and verify reusable capital reflects actual net.
10. **Pending:** Verify an entire dashboard-managed external paper session, including feed freshness at close and recovery after disconnection or session expiry.

## Planned work

| Sequence | Milestone | Acceptance evidence |
|---|---|---|
| 1 | Automatic stock discovery | **Complete.** `market_data_cache.py` persistent OHLCV cache, `market_ranking.py` market-driven scorer/screener producing a 50-100 stock shortlist with per-stock ranking score, indicator values and rejection reasons. Strategy Intelligence dashboard integrated. Backend-tested; PAPER only; no real orders. NSE automated collection prohibited; use Kotak or CSV. |
| 2 | Multiple strategies | **Complete for research; strategy PAPER integration implemented, mock-tested and live-exercised.** `strategy.py` extensible interface with `opening_range`, `momentum` and `vwap` strategies; `backtest.py` replay with same-session execution, MIS cutoff enforcement (15:05 IST), slippage and NSE transaction charges; holdout window reserved for untouched evaluation. Strategy comparison script for independent evaluation. Strategy signals displayed in Strategy Intelligence dashboard. `paper_strategy_bridge.py` connects signals to the PAPER engine (Phases C, D, E, F) with risk, budget, reporting and store/backtest isolation; 47 bridge + 15 controller/API + 12 live-provider mock tests pass. Prospective live PAPER validation exercised December 24, 2026 (bounded/incomplete; Momentum and VWAP entry/exit verified, ORB entry/exit unverified). |
| 3 | Supervised MIS verification | Broker fills and flat final exposure verified. Statement reconciliation remains pending. |
| 4 | Ollama integration | Prototype optional local research summaries with explicit structured outputs. Keep broker credentials and order authorization outside the model. Measure whether it helps paper analysis. Not started. |
| 5 | Oracle Cloud evaluation | Evaluate cost, region, approved static IPv4, private access, storage and recovery. Start with paper-only infrastructure under a separate approval. Not started. |
| 6 | External order-change reconciliation verification | Implemented and mock-tested: immutable original limit, append-only deduped `order_events`, history-on-change only, dashboard display. Pending supervised verification if an operator-authorized external modification/cancel/reject situation occurs; never create real orders solely to test this. |
| 7 | Historical coverage Phase A live expansion | Implemented and mock-tested: configurable target up to 200, cached budget/liquidity prioritization, cached reuse, missing-span resume, request cap, cooldown/auth pause, UI/API controls. Pending an authorized read-only run through the signed-in Kotak dashboard session within permission, cooldown and request limits; current verified live cache remains 40 symbols / 2,348 daily bars through `2026-12-03`. |
| 8 | Historical Phase B minute reconciliation | Cached evidence analyzed; strict guard retained. Blocked on raw/single-day-vs-multi-day payload comparison for the three failing sessions (`2026-11-23`, `2026-11-26`, `2026-11-27`). Next authorized read-only single-day diagnostic must respect persisted cooldown and request cap; if single-day reconciles, evaluate session-chunked `1min` requests; otherwise keep sessions unresolved/partial without fabrication. |
| 9 | Actual charges and effective net P&L | Pending contract notes and cash ledger for CNC and MIS fills. Estimated charges/net are reported separately from actual pending values; reusable capital uses gross until documented charges are complete. |
| 10 | Prospective live PAPER validation | **Implemented, mock-tested and live-exercised (bounded, incomplete):** `live_market_data.py` read-only consumer-key 1-minute bars and quotes; explicit `signal_mode: live`; report/`/api/session` per-strategy verification; 14-symbol watchlist final scan 232 bars/symbol and 14/14 validated quotes; 5 simulated round trips; Momentum and VWAP entry/exit verified; ORB entry/exit unverified; stop before close; cache SHA-256 unchanged. Next: observe the 6.5-second default pacing live over a longer/full session and record whether ORB entries and exits actually fill; keep PAPER-only, no real orders. |
| 11 | Strategy research platform (Phase 5) | **Implemented and offline-tested; live validation pending.** Shared (default) and independent PAPER evaluation modes; isolated per-strategy books with separate cash, positions, limits, counters and drawdown sharing one immutable quote snapshot per update; Decimal analytics with explicit unavailable metrics; SQLite research journal with dedupe/classification; 15-section non-overwriting JSON/CSV/HTML morning reports reconciling with persisted equity; `/api/strategy-research/*` routes; eight-panel dashboard section. Offline evidence includes nine synthetic full-day market regimes, a four-size synthetic resource profile, real-backend browser flows for recorded sessions/exports/setup fields/process-restart recovery, a quote-mark fix clearing superseded marks after fully rejected quote batches, one-hour and 6 h 15 min synthetic wall-clock soaks and a combined synthetic fault campaign (December 27). Pending: live-market independent-mode PAPER session through close, measured live broker pacing, launcher/worker ownership verification and statement-backed charges. No real orders, no account pooling and no strategy auto-promotion; LIVE_AUTO remains disabled. See [strategy research](architecture/strategy-research.md). |
| 12 | Breaking news intelligence (Phase 6) | **Implemented and offline-tested; feeds live-fetched, AI mock-tested only (December 28, 2026; branch `feature/news-intelligence`, not merged).** Isolated `backend/news` package and `output/news/news.sqlite3` journal; four verified free RSS providers (ET Markets, Mint Markets, CNBC-TV18 Markets, RBI Press Releases) with conditional GET, failure backoff, refresh cooldown and provider health; bounded untrusted-input sanitization, cross-source dedupe and append-only correction history; deterministic curated 81-profile NSE symbol matching with ambiguity guards; explainable deterministic classification/scoring (`news-rules-v1`, `deterministic_heuristic_v1`, 24 h half-life decay, 72 h conflict dampening, explicit `calibrated_probability: false`); optional loopback-only local AI abstraction disabled by default; operator-authorized import audit; authenticated `/api/news/*` routes; look-ahead-safe point-in-time research; six-section `NEWS INTELLIGENCE` dashboard view. News scores are research context only and never affect PAPER signals, risk controls or orders. Pending/limits: scheduled live collection is permission-blocked, curated (not full-market) symbol universe, live local AI endpoint unverified, no historical news backfill beyond authorized imports. See [news intelligence](architecture/news-intelligence.md). |

Unattended real trading requires a separate decision, documented operational controls and production verification. LIVE_AUTO remains disabled.

## Next supervised session

Refresh cash and inventory after login. Resolve outstanding settlement and collect contract notes and ledger charges for both CNC and the Dec 21 MIS pair; record them through statement reconciliation so estimated charges/net remain distinct from actual. Verify account and instrument eligibility, cutoff and the new session policy before previewing one fully funded MIS share. Require separate operator approvals for entry and exit. Verify both trade-book fills, zero residual exposure, zero reserved/deployed, realized P&L reflected in reusable capital, and that closing does not reset the daily entry limit. Actual statement-backed net P&L remains required before claiming effective profit.

## Recommended next phase (December 21, 2026)

1. **Operator-authorized read-only historical diagnostic (first):** sign in to Kotak, confirm historical-data permission and any persisted cooldown, then request single-day `1min` bars only for `2026-11-23`, `2026-11-26` and `2026-11-27` (bounded request cap, no holdout access) to compare against cached multi-day/daily bars. Also exercise the new Phase A coverage controls in daily-only mode within the signed-in session to expand beyond 40 if permission/rate budget allow. Do not retry HTTP 429 rapidly or scrape NSE.
2. **Contract-note and ledger reconciliation:** enter actual charges for the Dec 21 MIS pair and CNC pair via statement reconciliation; verify `actual_charges`/`net_pnl` and reusable capital switch from gross/estimated to documented actual net.
3. **External order-change verification when safely available:** observe a real supervised external modification/cancel/reject situation if one arises naturally or in an authorized test; verify original limit, deduped event history and dashboard display. Mock coverage is complete; do not place real orders just for testing.
4. **Full-close prospective live PAPER validation (PAPER only):** repeat a bounded/full-session read-only live PAPER run with the 6.5-second default pacing and let the configured close complete (or extend the bound toward close) to confirm pacing, outcome `complete`, and opening-range entry/exit fills. Keep positions/risk limits unchanged and record only observed outcomes in [strategy validation](testing/strategy-validation.md). No real orders; `LIVE_AUTO` stays disabled.
5. **Full-mode strategy comparison only after reconciliation resolves:** keep strict no-trade guard; do not weaken volume/high-low validation or fabricate candles. Real-data ORB/Momentum/VWAP comparison remains unverified until sessions reconcile.
6. **Separate approval gates remain:** PAPER default and LIVE_AUTO disabled; no funding or authorization safeguard changes; any live broker write requires explicit per-action operator authorization.


See the [December 10 MIS readiness report](MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

December 10 IST refresh confirmed dashboard session reuse and flat YESBANK inventory. Two Limits responses failed validation. Recheck funding before any entry. Actual charges remain pending.

December 10 IST. Retry Limits before supervised MIS and reconcile CNC charges separately. See [MIS readiness](MIS_READINESS.md).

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

### Available Cash Balance mapping

Kotak documents Limits Net as available margin/cash and CollateralValue as collateral, including pledged securities. Margin avlCash is used for order affordability. Neither published definition establishes a cash-only equivalent of the app's Available Cash Balance. Retain conservative cash verification pending a broker-confirmed field excluding pledged funds and leverage. Fresh buy checks cap the greater of full purchase value and order margin plus the charge reserve against both cash and configured budget.

### Broker buying power and live allocations

The dashboard displays Limits Net as buying power. A fresh Net caps the uncommitted portion of a saved budget. Reserved and deployed capital still count against the total allocation. Saving a budget grants no order authority. Each buy checks fresh Limits and order-specific Margin with RMS and insufficient-funds validation. The full purchase price or required margin, whichever is higher, plus a reserve covering estimated charges must fit the budget and verified cash. A zero NotionalCash alone does not block allocation. Collateral remains excluded from cash verification. Do not use Net or avlCash alone as evidence of unencumbered cash.

## Dashboard MIS session date

Verify a real supervised one-share MIS round trip, both broker fills, zero exposure and statement-backed charges.

## Supervised MIS sell reliability

Prioritize live verification of the streamlined dashboard MIS exit and explicit reconciliation of direct broker exits. Keep automatic trading disabled.

## MIS entry limits and duplicate orders

Verify sequential supervised MIS round trips in production only after the single in-app exit is live-verified.

## External MIS exit reconciliation

Verify a supervised in-app MIS exit. The earlier direct broker exit has been matched and no longer leaves unresolved capital.

## Post-trade cash verification

Verify the post-trade cash calculation with fresh Kotak Limits and Neo cash evidence before a second supervised entry.

The historical dashboard pilot is ready for a supervised read-only Kotak data check. Capture sampled versus master size, timestamp gaps, failed requests and completed strategy comparisons before treating historical results as validated.

Before expanding the Kotak historical pilot, capture the single-stock daily and one-minute results and respect any recorded Retry-After deadline. Structural diagnostics for HTTP 200 historical responses are now logged to `output/live-test/historical_debug.json` to identify validation failures without re-requesting data. The "Daily History Diagnostic" button provides a one-click single-stock daily probe with full response capture and interval format verification.

Validate a daily OHLCV reconciliation and a single one-minute session before expanding the broker pilot. Daily-only downloads are now the default; gradual expansion to 5, 10, 20, 40 stocks respects Kotak's documented 180-day daily API limit. Both validation checks were completed read-only on December 19, 2026: daily OHLCV matched 21/21, and the one-minute session returned 172 valid trade-minute bars (volume and high/low reconciled with the daily bar). Because the broker omits no-trade minutes, the strict 375-minute grid initially left that session incomplete. The no-trade minute policy (daily-first fetch plus per-day reconciliation with the cached daily bar, no fabricated candles), 09:15–09:29 IST opening-range window and per-bar walk-forward replay are implemented and mock-tested. A first read-only live full-mode batch 1 on December 19, 2026 returned `partial`: daily 59/59 reused; one-minute 1,772/3,375 timestamps stored across 9 sessions with 0 confirmed no-trade minutes and 1,603 unresolved; no comparison. The chunk had 5 skipped rows and did not pass the strict guard, and 3 of 9 sessions fail reconciliation on volume/low. Next: decide whether to keep the strict guard (accepting partial), add richer skip-reason diagnostics, or investigate the broker's multi-day vs single-day one-minute differences and daily-vs-minute volume basis. Do not weaken the guard without operator approval.

### December 19, 2026 — Daily-only live verification (batches 1 through 40)

Read-only live verification after the missing-day fix confirmed daily-only batches 1 through 40 plus a repeat at 40. Batches 1, 5 and 10 completed from cache; batch 20 resolved `GANGESSECU-EQ` as a broker-confirmed absence (58/59, `2026-09-29` recorded without fabricating a candle); batch 40 completed 40/40 after honoring 60-second `HTTP 429` cooldowns, with 2,348/2,360 daily bars present, 12 confirmed absences across 3 very low-volume symbols (`GANGESSECU-EQ`, `SHRIKRISH-EQ`, `SONAL-EQ`) and 0 unresolved. A repeat at 40 reused all 2,348 bars with zero broker requests. Live attempts used only `D`, `fallback_used: true`, no look-ahead data (cache ends `2026-12-03`, zero intraday rows) and `comparison: null`.

The 40-symbol sample (reported separately from the 2,435-instrument master) produced the first live non-empty PAPER ranking: shortlist **1** (`MADHAVIPL-EQ`, price INR 7.97, relative volume 1.86, ATR 4.91%, completeness 1.0) and 39 rejections (37 price above INR 25, 1 average volume below 50,000, 1 relative volume below 1.0). This ranking is research only; no order was submitted.

Read-only diagnostics on December 19, 2026 verified daily OHLCV reconciliation (21/21 cached `20MICRONS-EQ` daily bars matched the fresh response; one out-of-grid Sunday special-session row ignored) and one-minute access. Kotak's one-minute endpoint returned 172 valid bars for `20MICRONS-EQ` on `2026-12-03` whose summed volume and high/low reconciled with the daily bar, confirming it returns trade-minute bars only. That is 172 of 375 expected regular-session minutes, so the strict grid marks it incomplete. The no-trade minute policy, opening-range window and walk-forward replay are implemented and mock-tested (282 backend tests, dashboard build and 14 Playwright tests pass). A later live full-mode batch 1 returned `partial` with 0 confirmed no-trade minutes and no strategy comparison (see the full-mode attempt section), so real-data strategy comparison remains unverified.


## Historical universe and amendment reserves

Historical comparisons require archived point-in-time masters. A missing snapshot blocks a comparison until the appropriate historical file is available.


## Dashboard MIS buy confirmation

Verify revised dashboard buy confirmation in a supervised live round trip.


## Automated PAPER strategy session

Supply an authentic dated NSE master and complete cached candles for the pre-holdout signal date before validating an automated PAPER session with live Kotak quotes.

The [modular monolith refactor](architecture/modular-monolith-migration.md) packages the existing trading application. Upcoming trading verification continues to use the prerequisites above.
Independent PAPER completed through close on December 29 using live read-only market data. The [research architecture](architecture/strategy-research.md) describes the implementation. Contract-note charges remain pending.
Same-day restart and risk-counter protection have offline evidence, including the dashboard process-restart check. The financial reference checks, nine synthetic full-day market regimes, a four-size synthetic resource profile, one-hour and 6 h 15 min synthetic wall-clock soaks and a combined synthetic fault campaign now have offline evidence.

## Phase 5.5 follow-up

The synthetic wall-clock presets and combined fault campaign are complete (December 27, 2026); results and limits are in the [performance investigation](testing/phase-5-5-performance.md). Recommended next tasks, in order:

1. **Cutoff timing:** investigate the two simulated exits recorded 185.714 ms after 15:05 IST and verify cutoff behavior under scheduler and feed delays.
2. **Live read-only pacing measurement (PAPER only):** investigate the 15 ms discrepancy between the 6.485-second observed minimum and 6.500-second configured spacing. Preserve the shared cooldown and capture peak rolling-minute starts and rate-limit events in the next authorized verification.
3. **Open-position observation gap:** evaluate interleaving quote batches between candle requests or decoupling quote polling from serial scans so a position's observation gap stays near 6.5 seconds and measure the result against the December 29 maximum of 104.973 seconds. Prototype in `scripts/utilities/simulate_paper_pacing.py` and add controller tests before changing behavior; preserve quote validation, scan stop and cutoff handling. Also assess read-only SFeed quote updates as a longer-term option without assuming unverified permissions.
4. **Candle-age guard for live signals:** verify whether a stale same-day candle window can drive signals; add an explicit candle-age freshness threshold or health warning with regression tests, preserving quote freshness and the rule that fills/exits require accepted fresh quotes. Do not weaken safeguards.
5. **Observability:** expose per-symbol quote observation lag, candle-bar age/limit, peak rolling-minute request starts and cooldown/recovery counts in report/health without contacting the broker on status reads.
6. **Incremental candle contract probe:** separately authorized read-only check to determine whether a narrower intraday request contract is supported before changing the date-range refetch; do not assume parameters or alter recovery/freshness semantics without evidence.
7. **External evidence still pending:** full-session verification for the dashboard-managed worker and contract-note charges/actual net P&L.

## February 28, 2027 engineering target

Validate the optional recorder in a separately authorized prospective PAPER observation. Measure queue pressure and capture coverage at the approved watchlist size. Keep approximate research data separate from the protected holdout. [Operating guide](guides/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](guides/historical-dataset-research.md)
