# Changelog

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
