# Project status

The supervised sell preflight is mock-tested with a 60-second quote age limit and checks on both sides of operator authorization. Kotak accepted the supervised production sell on December 9. The order and trade books confirmed both fills. Final inventory cleared. Actual charges await statements.

As of December 9, 2026. The application runs locally on Windows. PAPER is the default and LIVE_AUTO is disabled.

| Area | Status | Evidence or remaining work |
|---|---|---|
| Paper engine, SQLite and reporting | Implemented and tested | Synthetic replay, risk controls, offline HTML, report API and browser tests. |
| Paper dashboard settings, budget and controls | Implemented and mock-tested | Save settings, start, pause, resume and stop. The watcher runs in the backend. |
| Kotak login, IPv4, funds and session reuse | Live-verified | One dashboard login supported two later read-only broker refreshes. The managed client resolved the dual-stack IPv6 mismatch by binding to IPv4. |
| Kotak REST depth and WebSocket paper feed | Live-verified in scoped runs | REST quotes and a WebSocket depth change were observed. The standalone feed drove simulated fills. Full-session reliability of the dashboard-managed REST worker remains pending. |
| Cash-only funding | Implemented, mock-tested and observed live | The raw broker pay-in rose after a same-day deposit. The supervised funding check excluded collateral and accepted verified cash. `verified_cash()` uses reported cash (NotionalCash), optionally raised only by a confirmed pay-in when pay-out and used-margin fields are present, deducts payouts and used margin, and caps by Net and broker avlCash. After a completed trade NotionalCash can read zero while Net still holds cash; `kotak_live.funds()` now computes `available_cash = Net - Collateral` per OpenAlgo and `verified_cash()` uses it so verified cash no longer resets to zero post-trade. Collateral-only balances cannot fund a buy. Net is used as the primary buying-power variable for budget caps and display. Verified cash updates automatically from fresh Limits after every trade via existing invalidation — no repeated manual verification required. |
| Dynamic live budget and capital | Implemented and mock-tested | SQLite persists the allocation by India date. The dashboard reads capital and enforces fresh cash on saves. |
| Supervised YESBANK BUY | Live-verified | December 8 at 10:36:31 IST. One share filled. Order and trade books agreed. |
| YESBANK settlement and SELL | Buy and sell fills live-verified | Both one-share fills were confirmed. The fill sync showed one share in holdings and a net CNC position of −1. Final inventory and net P&L remain pending. |
| Modify, cancel and ambiguous-order recovery | Implemented and mock-tested | No production modification or cancellation verified. Emergency stop blocks new writes as described in the runbook. |
| Opening-range strategy research | Implemented offline | Historical baseline lost ₹7.51 after modeled costs. December 4 onward is reserved for holdout evaluation. |
| Auto discovery, multiple strategies, Ollama and Oracle Cloud | Planned | Ollama and Oracle Cloud remain planned. Automatic stock discovery and multiple strategies are implemented in `market_data_cache.py`, `market_ranking.py` and `strategy.py` (see row below); Ollama integration and Oracle Cloud evaluation are outside the current implementation. |
| Market-driven stock discovery & ranking | Implemented, mock-tested | `market_data_cache.py` persistent OHLCV cache, `market_ranking.py` scorer/screener, `strategy.py` extensible strategy interface (opening-range/momentum/VWAP), `backtest.py` replay with charges & slippage. Ranking score, indicators and rejection reasons recorded per stock. 204 backend tests pass. Dashboard "Why this stock?" integration planned. |
| Supervised MIS buy/sell readiness | Implemented controls, not live-verified | Margin-preview variable-shadowing defect fixed; `verified_cash` returned from the margin preview and used in funding checks. Persistent per-day cash reconciliation (`cash_reconciliation:<date>`) with invalidation after trades, order modifications/cancellations, cash-evidence changes, collateral changes, or a new India trading date. Verified cash never substitutes for Net. MIS confirmations are date-scoped operator confirmations (not programmatically verifiable from Kotak SDK). MIS entry requires fresh live quote, verified cash, margin preview, daily revalidated MIS eligibility/cutoff confirmations, explicit operator arming, and one-time challenge per action. LIVE_AUTO remains disabled. No MIS buy or sell was submitted. |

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
