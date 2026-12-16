# Changelog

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
