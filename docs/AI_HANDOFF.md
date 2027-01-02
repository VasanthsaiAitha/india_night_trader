# AI Handoff: India Night Trader — Supervised MIS Execution Complete

## TejHQ market data integration

The branch includes an offline 14-stock TejHQ pilot, dated NSE snapshot identity validation and a read-only dashboard view. Leave automated TejHQ collection disabled pending exchange authorization. Use the guide to prepare or inspect the pre-holdout database and to verify the capture before any subsequent real-data use. [Pilot guide](guides/market-data-pilot.md) · [Verification](testing/test-results.md#tejhq-market-data-integration-audit)

## Point-in-time replay

The local `feature/point-in-time-replay` branch starts at the development checkpoint. Ranked replay enforces chronological candidate evidence and carries positions and daily entry limits. Daily pipeline schema version 2 bounds corporate-action adjustments and repairs legacy identity intervals. Historical profitability, authorized dataset intake and recorder measurements remain open.

## Development checkpoint

The checkpoint inventory and commit groups are ready for review. News Shadow Evaluation, Market Data Recorder and Historical Dataset Framework are already in the remote baseline. Entry Validation Shadow and the Dynamic Selection work are local. The January 1 journal supports 591 BUY rows and 12 completed trades across four symbols. Keep the checkpoint pending explicit commit or push approval.

[Independent checkpoint review](testing/development-checkpoint-2027-01.md)


Intelligent Dynamic Stock Selection (Shadow) is implemented offline: a staged research-only scanner, explainable rankings, budget scenarios, isolated snapshots and a dashboard panel. The fixed baseline and Entry Validation Shadow are unchanged. See [architecture](architecture/dynamic-selection.md), [guide](guides/dynamic-selection.md) and the [January 1 discovery audit](testing/discovery-audit-2027-01.md).

PAPER Entry Validation Shadow is opt-in. Use the [operator guide](guides/entry-validation-shadow.md) for the next supervised PAPER run and [architecture notes](architecture/entry-validation-shadow.md) for the evidence contract and local performance measurements.

News shadow evaluation uses paired completed INR 200 ORB entries after close. Preserve the original report and journal and use the [runbook](guides/news-shadow-evaluation.md). Human model-quality measurements and a full counterfactual portfolio replay remain pending.

## Phase 7.1 audit checkpoint

The tested December 30 commit is 4198e0c. A read-only copy passed all 28 hashes. Trade reconstruction matched 26 unique fills to 13 exits. Reproduce the local JSON, CSV and HTML with scripts.utilities.audit_paper_session against the frozen copy. Original evidence is unchanged. See the [audit](testing/phase-7-dec-30-trade-audit.md), [cutoff fixtures](testing/phase-7-cutoff-validation.md) and [standalone monitor](testing/phase-7-dashboard-validation.md). Continue with supervised live cutoff and exposure timing validation. The Windows build and 31 serial Edge browser checks passed during development.

## December 30, 2026 PAPER validation

The supervised Kotak REST session ran at `4198e0c`. The last recorded worker state was **complete** and the automated evidence assessment was **PARTIALLY VERIFIED**. The maximum accepted quote gap was 16.962166599998454 seconds, the minimum recorded REST spacing was 7.353554700001041 seconds, and recorded database write failures were 0. SQLite snapshot integrity results were {'research.sqlite3': ['ok'], 'strategy-checkpoint.sqlite3': ['ok']}. The Phase 7 merge gate remains open pending reconciliation and review of the local evidence archive.

## Phase 7 checkpoint

The feature worktree starts from fetched main `49504c1`, which includes News Intelligence. The December 29 archive was unavailable at the specified path. See the [timing investigation](architecture/execution-reliability.md), [aggregate trade diagnostics](testing/phase-7-dec-29-diagnostics.md) and [measured cache performance](testing/phase-7-performance.md). No live broker calls were made. Real market validation still requires a supervised PAPER session.

Windows verification recorded 579 baseline tests in 946.861 s and 584 backend tests at the first Phase 7 milestone in 991.112 s. The focused execution and strategy suite passed 106 tests, architecture passed 6, and TypeScript and the production build passed. Both deterministic full-day fault scenarios passed. The controller recovery fixture retained an open position through a stream disconnect and missing REST fallback, then exited on a fresh recovered quote. Early feature milestone Edge Playwright passed all 30. The contended rerun passed 29 and timed out in one dashboard case. The timed-out case passed by itself against the corrected code.

The Linux CI failure on `aef390a` changed the established pacing status response shape by adding a request count. Commit `aede332` moved that count to its own System Health field and all 25 focused pacing and market-data tests passed with the original assertions. The corrected [CI run](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52593553003) passed 590 backend tests with 3 skipped, TypeScript, the production build and all 30 Chromium Playwright tests. Fetched [main CI](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52556906026) also passed.

Strategy Research merged into `main` at `eff3db9`. The [December 29 closeout and merge record](testing/dec-29-pre-merge.md#december-29-closeout-and-merge) records the unresolved quote, cutoff and pacing findings. PAPER remains the default and LIVE_AUTO remains disabled.

A later workflow saw a transient 503 on the first research status read immediately after PAPER start. The controller now initializes the configured journal schema before starting the worker. The Windows controller, API and independent portfolio group passed 41 tests, including a regression that pauses the worker and reads the initialized journal.

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.2 local verification passed 550 backend tests (751.621 s), 85 targeted news tests (22.887 s in the final targeted rerun), six standalone architecture checks (2.187 s), TypeScript and the production Vite build (68 modules), and 29 Edge Playwright tests (1.7 minutes). The three targeted News Intelligence browser cases also passed.

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](testing/news-live-verification.md) and [quality evaluation](testing/news-quality-evaluation.md).

**Phase 6 Breaking News Intelligence (December 28, 2026)** was initially implemented and offline-tested on isolated branch `feature/news-intelligence` in worktree `india_night_trader_news` (before integration). It adds research-only news ingestion from four live-verified free RSS feeds with isolated `output/news/news.sqlite3` persistence, deterministic NSE symbol matching/classification/heuristic scoring, an optional loopback-only AI abstraction (disabled by default, mock-tested only), authenticated `/api/news/*` routes, look-ahead-safe point-in-time research and the six-section `NEWS INTELLIGENCE` dashboard view. News scores never affect PAPER signals, risk controls or orders; PAPER remains default and `LIVE_AUTO` disabled. Verification: 545 backend tests OK (456.333 s), 6 architecture checks, dashboard production build and 29 Edge Playwright tests (3 news spec) passed. See [architecture](architecture/news-intelligence.md), [guide](guides/news-intelligence.md) and [last session](ai/LAST_SESSION.md).

For current agent navigation and verification, see the [rolling handoff](ai/LAST_SESSION.md). This page preserves historical context.

**Purpose:** Record the completed supervised one-share MIS BUY and SELL against Kotak Neo, and document the remaining work for strategy-driven PAPER monitoring. PAPER remains the default, LIVE_AUTO remains disabled. Every live write still requires explicit operator authorization via a one-time challenge.

**Status as of December 21, 2026 (later update):** The first real intraday MIS round trip completed successfully on YESBANK-EQ. Buy fill ₹18.53 / sell fill ₹18.49, gross P&L −₹0.04 before charges, zero residual exposure. Journal accounting verifies reserved/deployed ₹0, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net P&L −₹0.05, actual charges/net pending contract notes, reusable/remaining capital ₹99.96 on the ₹100 allocation, cumulative daily spending ₹18.53 and MIS entries 1/1. External order-change reconciliation, reusable-capital/estimated-vs-actual accounting, historical coverage Phase A and minute-reconciliation Phase B are implemented and documented below. All **296** Python tests pass, all **16** Playwright e2e tests pass, and the dashboard production build passes. Actual charges pending contract note.

---

## Latest handoff — December 21, 2026 reconciliation, capital, historical coverage and minute investigation

### Completed and verified

- **External order-change reconciliation (implemented, mock-tested):** `orders.original_limit_price` is immutable after creation/import; append-only `order_events` records `EXTERNAL_MODIFY`, `EXTERNAL_CANCEL`, `EXTERNAL_REJECT`, `PARTIAL_FILL` and `LOCAL_MODIFY_CONFIRMED` with deterministic unique `dedupe_key`. Sync distinguishes local cancel/modify confirmation from external changes, ignores broker MKT limit `0`, is idempotent across duplicate syncs, fetches normalized `KotakGateway.history()` once only when a change is suspected (accepts direct and double-wrapped envelopes), and stores `NULL` history rather than inventing details when unavailable. `Journal.view()` exposes `original_limit_price`, `events`/`order_events` and `externally_modified` and tolerates legacy schemas. Dashboard shows current vs original limit and event history. Dec 21 live orders have recorded original limits and no external events; no production external modification/cancellation/rejection has occurred.
- **Capital, realized P&L and estimated vs actual charges (live journal verified; fixes mock-tested):** `Journal.capital()` uses FIFO open buy lots (MIS linked via `entry_order_key`), releases only matched deployed cost, computes same-day gross realized P&L and modeled estimated charges/net separately from actual charges/net, uses documented actual net only when all realized charges exist (prorating partial fills/lots) and otherwise gross in reusable capital. `_new_intent_check()` uses `reusable_capital` and `mis_entries_today`; closing a position does not reset daily entry limits or cumulative spending. Dec 21 journal verification: 2 MIS orders complete, zero remaining MIS exposure, reserved ₹0, deployed ₹0, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net −₹0.05, actual charges/net `None`, reusable/remaining capital ₹99.96 against ₹100 allocation, cumulative daily spending ₹18.53, MIS entries today 1/1. The earlier ₹100 remaining display omitted the realized loss and is corrected. Contract-note reconciliation remains pending.
- **Historical coverage Phase A (implemented, mock-tested; no new live requests):** `historical_dashboard.py` supports configurable target size up to 200 (`coverage_target` alias), max price per share, minimum average volume and per-run request cap (default 100, max 1000). `prioritize_candidates()` scores only cached daily budget/liquidity evidence available before retrieval, records explicit pre-fetch rejections, reuses validated cached candles and requests only contiguous missing date spans within Kotak limits. State includes selection, candidate rejections, requested ranges, coverage ratio/target and covered symbols; request cap and HTTP 429/auth diagnostics stop further calls with persisted cooldown/auth pause details. `report_api.py` validates boolean `daily_only` and forwards options; `HistoricalData.tsx` adds controls, Kotak sign-in/historical-data permission checklist, alerts and diagnostics displays. Daily-only mode never requests `1min`; December 4 holdout clamp unchanged; no NSE scraping. Existing cache remains 4,120 candles: 2,348 daily across 40 symbols through `2026-12-03` plus 1,772 intraday `20MICRONS-EQ` rows across 9 sessions, 12 daily absences, 0 minute absences, zero rows on/after `2026-12-04`.
- **Minute reconciliation Phase B (investigated from cache; strict guard retained):** `minute_day_reconciles()` still requires exact high/low and volume within ±1%; no candles fabricated or validation weakened. `minute_day_reconciliation()` returns redacted reasons plus volume/high/low differences, and unresolved sessions are recorded/displayed. Cached evidence: 1,772 bars across 9 `20MICRONS-EQ` sessions (162–257 bars/session, first 09:15–09:17 IST, last 15:29 IST, gaps up to 15 missing minutes, 118–213 of 375 expected minutes missing, no zero-volume bars); 3/9 sessions fail: `2026-11-23` volume 38,125 vs 39,466 (−3.398%), `2026-11-26` 36,163 vs 36,715 (−1.503%), `2026-11-27` low ₹177.25 vs daily ₹176.00 and volume 27,398 vs 28,814 (−4.914%). A prior single-day vs multi-day `1min` response for `2026-12-03` differed in 7/172 bars; the single-day refresh reconciled (+0.41%). Root cause is a genuine broker minute-vs-daily aggregate inconsistency and/or query-range drift; exact mechanism unproven. Blocker: raw broker payloads for failing sessions were not retained and fresh comparison needs an operator-authorized signed-in read-only diagnostic within rate/cooldown budget. See `docs/architecture/market-data.md#minute-reconciliation-investigation-phase-b` for full table and proposed fix. Real-data full-mode strategy comparison remains unverified.

### Verification

- Full backend suite: **296 tests OK** (`python -m unittest discover -s tests -q`).
- Dashboard TypeScript/Vite production build: **passed** (`tsc --noEmit && vite build`).
- Playwright suite: **16 passed** (`npm run test:e2e`), including new `dashboard/e2e/historical-data.spec.ts` and `dashboard/e2e/order-reconciliation.spec.ts`.
- Live boundary: read-only inspection of existing Dec 21 journal and cached historical data only. No new broker writes, no order modifications/cancellations, no new historical network requests, LIVE_AUTO disabled, PAPER default.

### Recommended next steps

1. Operator signs in to Kotak, confirms historical-data permission and cooldown expiry, then runs a bounded read-only single-day `1min` diagnostic only for `2026-11-23`, `2026-11-26` and `2026-11-27`; compare redacted metadata/bar differences against cached multi-day and daily bars. If single-day reconciles, evaluate session-chunked `1min` requests within the request budget; otherwise keep strict guard and unresolved `partial` status. Exercise Phase A coverage controls in daily-only mode within permission/rate limits to expand beyond 40 if budget allows; never retry HTTP 429 rapidly or scrape NSE.
2. Reconcile contract notes/cash ledger for the Dec 21 MIS pair and earlier CNC pair through statement evidence so actual charges/net replace estimates and capital uses documented actual net.
3. If a real supervised external modification/cancel/reject situation occurs naturally, verify event history/dashboard display; do not place real orders just to test it.
4. Keep PAPER default, LIVE_AUTO disabled, funding/holdout/reconciliation safeguards unchanged; any live broker write requires explicit per-action operator authorization.

---

## Earlier investigation findings (Codex live MIS preflight)

---

## Investigation findings (Codex live MIS preflight)

### ₹25 reserve source — application configuration, not Kotak

An illustrative verified cash requirement is computed as:

```
required = max(price, order_margin) + fee_reserve
required = max(₹20, ₹10) + ₹25 = ₹45
```

The ₹25 is `self.policy.fee_reserve`, loaded from `fee_reserve_inr` in the policy JSON file (`output/live-test/policy.json`). This is **our application configuration**, not a Kotak requirement. Kotak's example assumes `ordMrgn=₹10`; the app adds the ₹25 charge reserve on top as an internal safeguard.

The `funding_check()` method also verifies:
- `estimated_charges` (buy + sell for MIS) must not exceed `fee_reserve` → raises "Increase the reserve to cover estimated transaction charges."
- `margin_with_reserve = order_margin + fee_reserve` must not exceed `budget` → raises "MIS margin plus the charge reserve exceeds the trading budget."
- `margin_cash (avlCash)` must be >= `margin_with_reserve` → raises funding shortfall error.
- `cash_available` (verified cash) must be >= `required = max(price, order_margin) + fee_reserve` → raises "Verified cash shortfall."

### Kotak cash ledger API

Not implemented in the `kotak_live.py` wrapper. Available broker methods: `funds` (limits), `margin_required`, `order_book`, `status`, `history`, `trades`, `positions`, `holdings`, `place`, `modify`, `cancel`, `whatsmyip`, `search_scrip`, `quotes`, `cash_instrument`, `verify_instrument`, `cash_tokens`, `public_ip`, `margin_evidence`, `margin`. No cash ledger endpoint.

The app reconciles cash through `record_cash_evidence` (`POST /api/dashboard/kotak/cash-evidence`), where the operator manually enters the withdrawable balance and optionally the ledger closing balance and date from Kotak Neo. The dashboard compares these against the broker's `net` figure for display only; execution uses fresh broker responses.

### Kotak funds parser correction — FIXED

`kotak_live.py::funds()` field interpretation was corrected based on OpenAlgo production evidence:

- **`CollateralValue`** is the **cash balance** (NOT pledged collateral, despite the name).
- **`Collateral`** is the pledged-shares margin (**NEVER cash**).
- **`Net`** = CollateralValue + RmsPayInAmt - RmsPayOutAmt + Collateral - MarginUsed.
- Available cash = Net - Collateral.

The parser now returns `cash` (NotionalCash), `collateral_value` (CollateralValue), `collateral` (pledged shares), `available_cash` (Net - Collateral), `pay_in`, `pay_out`, and `margin_used`. Verified cash uses `collateral_value` as the cash-balance source when NotionalCash is zero and withdrawable evidence matches. Pledged-share collateral (`Collateral > 0`) is never counted as cash. When `Collateral` is missing, the Net-minus-Collateral amount is unavailable. Only independently verified NotionalCash or confirmed pay-in can fund buys.

### Credential-placeholder validation gap — FIXED

`kotak_quote_check.py::local_credential()` now rejects `.env` values starting with `REPLACE_WITH_` before they reach the Kotak SDK. Previously a placeholder value would be sent to Kotak and fail with an opaque error. All four keys (`NEO_CONSUMER_KEY`, `NEO_MOBILE_NUMBER`, `NEO_UCC`, `NEO_MPIN`) are validated.

### Quote diagnostics — FIXED

`kotak_quote_check.py::read_rest_depth()` now includes the actual broker error message when Kotak returns a dict error response (e.g., session expired, rate limit), instead of the generic "Kotak returned an error instead of a quote." Invalid consumer key is still identified specifically.

`live_execution.py::fresh_quote()` surfaces specific errors: crossed bid/ask, stale age in seconds, and mismatched session date.

### Browser regression testing — RESOLVED

All 14 Playwright e2e tests were failing because Chromium browsers were not installed. Installed Playwright Chromium (`npx playwright install chromium`). All 14 tests now pass:
- cash-evidence (2), dashboard-management (2), discovery (1), live-execution (1), paper-report (1), session-controls (1), supervised-orders (6).

### NSE trading calendar and auto-determined trading date — FIXED

`live_execution.py` now includes `NSE_CALENDAR` with weekend and holiday checking, `current_trading_date()` to auto-determine the current NSE trading date in IST, and `SessionConfig`/`BrokerEligibility` dataclasses that separate daily session configuration from broker eligibility confirmations. `Policy.mis_broker_cutoff` holds the independently verified broker square-off cutoff (default 15:05 IST) while internal safety cutoffs (`MIS_ENTRY_END`, `MIS_EXIT_WARNING`, `MIS_ESCALATE`) are retained.

### Persistent cash reconciliation with invalidation — FIXED

`Journal.save_cash_reconciliation`, `load_cash_reconciliation`, `invalidate_cash_reconciliation` and `reconcile_verified_cash()` persist verified cash per India trading day. Results are invalidated and recomputed against fresh broker data after trades, order modifications/cancellations, cash-evidence changes, collateral changes, or a new trading date. Persisted results are a display/cache aid; execution always recomputes from fresh broker Limits and margin responses.

### Dashboard trading date and MIS policy configuration — FIXED

New dashboard endpoints (`GET/POST /api/dashboard/kotak/trading-date` and `GET/POST /api/dashboard/kotak/mis-policy`) allow the operator to set the session date to a verified NSE trading date and configure MIS policy fields directly from the dashboard. Eligibility and cutoff flags default to false and are never auto-confirmed. The dashboard UI shows the current trading date, policy session date, match status, and MIS broker cutoff.

---

## 1. What was fixed

### December 17 read-only MIS margin failure

The live read-only preview returned HTTP 503 with a `TypeError` after a retry. In `margin_preview.py::preview()`, the daily cash-evidence lookup overwrites the variable holding the broker RMS response. An absent record makes it `None`, which fails when unpacked into the response. A present record can overwrite the RMS fields as well. Use separate variables for broker margin evidence and operator cash evidence. Add regression coverage for absent and present cash records using a real temporary journal and a mocked broker. No broker writes occurred.

### Independent review follow-up for Nemotron

- Quote diagnostics now interpolate the broker's free-form `message` into `QuoteCheckError` in `read_rest_depth()`. The dashboard forwards this via `dashboard_result()` and the MIS margin preview can also return it in `quote_error`. This exposes arbitrary upstream text to callers. Map known broker status codes to bounded, safe messages and use a generic fallback for unknown responses. Add a mock response containing a fake identifier and verify that the quote and MIS margin endpoints omit it. No production disclosure was observed in this check.
- The new live read-only MIS margin check returned fresh depth and a successful RMS result. Funding still failed because Limits reported no verified cash and the available margin matched collateral. Operator cash evidence is pending, and the local policy still predates the current session. No order was prepared or submitted.

### 1.1 `.env` credential template
`C:\Users\aitha\Documents\india_night_trader\.env` contains the four required keys. Real values must be supplied by the operator; the file is gitignored and must not be committed. Placeholder values starting with `REPLACE_WITH_` are rejected by `local_credential()`.

### 1.2 Funding: verified cash; CollateralValue as effective cash when verified

`verified_cash()` baseline is reported cash (`NotionalCash`), optionally raised only by a confirmed pay-in when `RmsPayInAmt`, `RmsPayOutAmt` and `MarginUsed` are all present. Deducts payouts and used margin. Capped by `Net` and broker `avlCash`.

**Post-trade cash:** The independent review found that defaulting missing pledged collateral to zero could promote buying power to verified cash. The parser now reports Net minus Collateral only when Collateral is explicitly present. A zero NotionalCash can use the other cash component only when Neo withdrawable evidence corroborates it, all three adjustment fields are present, and adjusted cash agrees with Net minus Collateral. Used margin and payouts are applied once on each candidate basis. Independent reported cash and confirmed pay-ins remain available when applicable. Broker avlCash still caps order affordability. Cached reconciliations from the old rule are invalidated by the changed snapshot.

### 1.3 MIS eligibility validated order-specifically via RMS preflight

MIS eligibility is no longer a daily manual confirmation. Instead, every MIS entry preview or placement performs an authenticated, order-specific Kotak RMS margin check (`margin_required` with `product=MIS`) for the exact proposed order (instrument, side, price). The RMS result must pass (`stat=ok`, `stCode=200`, `rmsVldtd=OK`, `insufFund=0`) and `avlCash` must cover `ordMrgn` + `fee_reserve`. Full purchase value plus estimated charges must fit the trading budget.

The RMS pass is preflight evidence that the broker accepted the margin calculation for this order at this moment. It is NOT guaranteed order acceptance: the broker may still reject at placement time due to market conditions, risk limits, or session state.

`_entry_window()` validates that the policy session date matches today's NSE trading date and that the time is before the broker cutoff (15:05 IST) and internal entry deadline (14:30 IST).

No `mis_eligibility_confirmed` or `mis_cutoff_confirmed` policy flags are required. Broker eligibility (account, IP, instrument) remains a policy-level review.

### 1.4 Dashboard broker actions
Broker writes gated by `writes_enabled()` → `NIGHT_TRADER_ENABLE_LIVE_TEST == "YES"` (set only in the supervised terminal PowerShell process). `LIVE_AUTO` remains disabled.

### 1.5 Live quote diagnostics
`fresh_quote()` reports staleness in seconds and session-date mismatches. `margin_preview.py` distinguishes quote errors from Margin API failures.

---

## 2. Preconditions for Codex to test a real MIS BUY and SELL

The operator must complete these outside the codebase before independent testing:

| # | Precondition | How |
|---|---|---|
| 1 | `.env` contains real Kotak Neo credentials (no `REPLACE_WITH_` values) | Edit `.env`. Never paste values in chat/logs. |
| 2 | Start dashboard and sign in with fresh TOTP | `start-dashboard.cmd`; PAPER (default) or S; enter 6-digit code in local sign-in form. |
| 3 | Refresh broker data, confirm `verified_cash > 0` not collateral-only | Dashboard "Refresh broker data" or `live_test.py --mode LIVE_TEST --config ... funds`. |
| 4 | Set trading date to today's NSE trading date via dashboard | `GET /api/dashboard/kotak/trading-date` returns current IST date and NSE trading date; `POST` sets policy session date. |
| 5 | Prepare `output/live-test/policy.json` from `config.live-test.example.json` | Set symbol/token, tick, circuits, `fee_reserve_inr`, `budget_inr`, static IPv4, session date/window. Remove `mis_eligibility_confirmed` and `mis_cutoff_confirmed` (no longer used). |
| 6 | Confirm MIS account and instrument eligibility with Kotak | NSE cash MIS permission, instrument eligibility, Trade API access. Set as policy-level confirmations. |
| 7 | Confirm MIS broker cutoff with Kotak | 15:05 IST square-off, 15:20 IST auto square-off; confirm applicable cutoff and charges. Set `mis_broker_cutoff_ist` via dashboard. |
| 8 | Arm LIVE_TEST in supervised terminal only | `$env:NIGHT_TRADER_ENABLE_LIVE_TEST = 'YES'` in the PowerShell process. Remove after testing. |
| 9 | Obtain fresh live quote during market hours | "Get fresh quote" in dashboard or `live_test.py quote`. Two-sided, ≤60s, same India date. |
| 10 | Record explicit operator authorization for BUY and SELL separately | Each action requires its own one-time `AUTHORIZE <challenge>` within 45 seconds. RMS preflight runs automatically before each placement. |

No order is submitted without steps 2–10. Do not bypass funding safeguards or enable `LIVE_AUTO`.

---

## 3. How to run the read-only MIS margin preview (Codex-safe)

```powershell
# Start dashboard (PAPER default, broker reads enabled)
.\start-dashboard.cmd

# In the dashboard, open Live Execution Test → Kotak connection panel
# Sign in, refresh broker data, then open "Read-only MIS margin preview"
# Enter symbol (e.g. YESBANK-EQ), budget, optional hypothetical limit
# Review: avlCash, ordMrgn, rms_passed, verified_cash, net, funded
```

Endpoint: `POST /api/dashboard/mis-margin` with `{"symbol": "...", "budget": "...", "limit": "..."}`.

---

## 4. How to place a supervised MIS BUY (operator-authorized only)

1. Dashboard → Supervised Orders → Product: MIS → Action: Buy → enter reviewed limit price.
2. Click "Preview buy." Backend runs `preflight(mutation=True)`, `_entry_window` (daily MIS revalidation), `_placement_checks` (quote, margin, funding, inventory).
3. Review the preview details.
4. Type the `AUTHORIZE <challenge>` challenge exactly and click "Confirm real Buy."
5. Backend commits `SUBMITTING` intent, calls `broker.place(...)`, records `RECEIVED` or `UNKNOWN`.
6. Run `sync` to reconcile order book, trade book, holdings and positions.

No placement occurs unless all checks pass and the operator confirms.

---

## 5. How to place a supervised MIS SELL (exit)

1. Confirm one verified same-day MIS buy fill and one matching broker long position.
2. Dashboard → Supervised Orders → Product: MIS → Action: Sell to exit → enter exit limit.
3. Preview, verify prior buy, margin, quote freshness (≤60s, same India date).
4. Operator confirms with a separate `AUTHORIZE <challenge>`.
5. Run `sync` afterward; verify zero open orders and zero net MIS quantity.

If the exit fails, check Kotak Neo directly; do not resubmit. Reconcile before any further action.

---

## 6. Regression tests

All in `tests/test_live_execution.py` unless noted:

- `test_verified_cash_stays_zero_when_net_is_collateral_backed_and_no_pay_in` — collateral-only Net, zero NotionalCash, no pay-in → verified cash stays zero, buy blocked.
- `test_verified_cash_is_capped_by_net` — reported cash exceeds Net → verified cash capped at Net.
- `test_mis_session_date_mismatch_blocks_entry` — MIS policy session date earlier than today → entry blocked.
- `test_mis_rms_preflight_required_for_entry` — RMS must pass (insufFund=0) for the exact proposed order before MIS entry; RMS rejection blocks entry.
- `test_mis_rms_preflight_rejected_blocks_entry` — RMS rejection (insufFund != 0) blocks MIS entry; RMS pass is preflight evidence only.
- `test_mis_entry_revalidates_eligibility_and_cutoff_every_trading_date` — MIS buy round-trip works with RMS preflight passing.
- `test_verified_cash_source_collateral_verified_when_withdrawable_matches_and_zero_margin` — CollateralValue matches verified Neo withdrawable balance, NotionalCash zero, margin_used zero → verified cash equals CollateralValue with source `collateral_verified`.
- `test_verified_cash_blocks_when_withdrawable_does_not_match_collateral` — Withdrawable doesn't match CollateralValue → collateral NOT treated as cash, buy blocked.
- `test_verified_cash_blocks_when_margin_used_from_shares` — CollateralValue matches withdrawable but margin_used > 0 (shares pledged) → collateral is genuine pledged collateral, buy blocked.
- `test_verified_cash_does_not_double_count_when_notional_cash_exists` — NotionalCash present → collateral not considered even if withdrawable matches; source is `notional_cash`.
- `test_verified_cash_rollover_invalidates_on_new_trading_date` — Verified cash persisted for one India date does not carry forward; a new date recomputes against fresh broker data.
- `test_verified_cash_rollover_invalidates_after_trade` — A placed buy invalidates today's cash reconciliation; the next funding check recomputes verified cash from fresh broker Limits.
- `test_verified_cash_rollover_invalidates_after_cash_evidence` — Recording a new cash-evidence observation invalidates the day's reconciliation and recomputes verified cash.
- `test_funds_parser_reports_collateral_value_as_cash_balance` — CollateralValue is treated as cash balance per OpenAlgo production evidence.
- `test_same_day_pay_in_reflected_in_available_cash` — Same-day pay-in under `RmsPayInAmt` is reflected in available cash via Net.
- `test_same_day_pay_out_reduces_available_cash` — Same-day pay-out under `RmsPayOutAmt` reduces available cash.
- `test_pledged_share_collateral_never_counts_as_cash` — Pledged-share collateral (`Collateral`) reduces available cash via Net - Collateral and never counts as cash.
- `test_utilized_margin_reduces_available_cash` — `MarginUsed` reduces available cash.
- `test_trading_day_rollover_resets_cash_reconciliation` — Verified cash reconciliation does not carry forward across a trading-day rollover.
- `test_nse_calendar_skips_weekend` — NSE calendar correctly skips Saturday/Sunday and returns the previous trading day.
- `test_confirmed_pay_in_is_usable_with_zero_notional_cash` — NotionalCash zero, Net holds pay_in + CollateralValue → verified cash uses available_cash (Net - Collateral) with source `available_cash`, buy succeeds.
- `test_zero_available_cash_blocks_buy` — Net zero → verified cash zero, buy blocked by verified-cash check.
- `test_price_budget_cash_and_exact_instrument` — Zero NotionalCash after a trade does not block when Net still holds available cash.
- `test_verified_cash_recovers_after_completed_trade_when_net_holds_cash` — Reproduces the post-trade bug: NotionalCash=0, Net=217.65, MarginUsed=0.03 → verified cash = 217.65, not zero.
- `test_alternate_mis_preview_binds_reviewed_symbol_without_nested_transaction` — Registering an alternate MIS symbol (e.g. ALT-EQ) updates `mis_tokens` in the journal without starting a nested SQLite transaction. No order is placed during preview.

Run: `python -m unittest discover -s tests` (296 tests pass as of the December 21 later update above).

E2e: `npx playwright test` from `dashboard/` (16 tests pass as of the December 21 later update above).

---

## 7. Current-day MIS policy verification workflow

See `docs/guides/mis-policy-verification.md` for the full pre-market, per-trading-date, pre-entry, entry/exit, and post-session checklist.

---

## 8. Remaining broker-side restrictions (operator to verify)

- Kotak order APIs require a whitelisted static IPv4; the authenticated session must be created from the same address. Confirm outbound IPv4 matches Kotak's whitelist (`curl.exe -4 https://api.ipify.org/`).
- MIS may be restricted for individual stocks; confirm eligibility with Kotak.
- Account-specific NSE MIS permission, delivery authority (DDPI/e-DIS for CNC), residency restrictions and Trade API access must be confirmed independently.
- Kotak publishes MIS square-off at 15:05 IST and auto square-off at 15:20 IST; earlier liquidation is possible. Confirm applicable cutoff and charges.
- The broker trade book does not supply complete actual charges; reconcile with contract note and cash ledger.
- No supported retail sandbox was verified; production tests require explicit authorization.

---

## 8. Market-Driven Stock Discovery & Technical Analysis (implemented, mock-tested)

### 8.1 Historical market data cache (`market_data_cache.py`)

A persistent SQLite OHLCV cache at `output/market-data/historical_cache.sqlite3` stores one row per
(symbol, token, trade_timestamp) with idempotent upserts, supporting both daily and intraday
(minute) candles. Pluggable `HistoricalSource` implementations:

- `KotakHistoricalSource` — authenticated Kotak history via an operator-supplied fetch callable; the cache never imports or holds the Kotak SDK.
- `NseHistoricalSource` — best-effort free NSE endpoint; raises a clear error on non-JSON responses instead of fabricating data. NSE's published terms restrict systematic automated collection, so this source is best-effort and not authorized for unattended production use without written authorization or a licensed source.

Incremental daily/intraday updates fetch only missing trading dates or session minutes. Rate limiter
with Retry-After support. Validation rejects missing, duplicate, invalid OHLC, negative-volume,
future candles and paise-mislabeled-as-rupees prices. Indicators: average volume, ATR (Wilder),
volatility, RSI, EMA, VWAP and opening-range (high/low/midpoint/width; 09:15-09:29 IST session
window with sparse traded bars supported). Per-symbol and universe data-coverage tracking.
Look-ahead bias is prevented: candle loads are bounded by the requested end
timestamp/date, and indicators never read ahead. Single rupees->paise conversion at the source
boundary (`_normalize_candle`).

`daily_absences` and `minute_absences` persist broker-confirmed omitted timestamps as metadata only
(no fabricated candles). Daily absences require >=80% returned coverage, no malformed/invalid rows
and a fresh latest bar; minute absences (full mode) require a non-empty, malformed-free 1-minute
chunk and per-day reconciliation with the cached daily bar (exact high/low, summed volume within
1% of a positive daily volume). A later stored candle deletes the matching absence.

### 8.2 Market-driven ranking & screening (`market_ranking.py`)

The ranker is point-in-time: constructed with an explicit ``as_of`` date and lookback window, only
candles up to ``as_of`` are used, and coverage is computed for that requested window. Rejects
stocks with no usable history and stocks failing any screening gate, each with a recorded reason.
Produces a configurable 50-100 stock shortlist persisted as JSON (`output/market-data/shortlist.json`),
with per-stock ranking score, indicator values and rejection reasons — the data behind the "Why this
stock?" dashboard section (integration planned).

### 8.3 Extensible strategy interface (`strategy.py`)

A pure, read-only `Strategy` base class with registered strategies: `opening_range`,
`momentum` and `vwap`. Each strategy computes indicator values and proposes entry/stop/target
signals from candles up to and including the evaluation bar — no look-ahead bias, no order
placement. `OpeningRangeStrategy` uses traded bars in the 09:15-09:29 IST window on the session
date, supports sparse trade-minute data, returns HOLD when the window has no traded bars, and only
signals after the window end (09:30 IST) on a same-session completed candle. Future strategies
register in `STRATEGY_REGISTRY`.

### 8.4 Historical replay & backtesting (`backtest.py`)

Per-bar walk-forward replay over cached intraday candles within each session. A signal on
completed bar `i` enters at bar `i+1`'s open only when that bar is in the same session and before
the MIS cutoff (15:05 IST); a final-bar signal never enters the next session. Exits resolve on
subsequent bars (stop before target; gap-through-stop fills at the open; adverse slippage is
applied to entry and exit fills). Any open position is force-closed at the last pre-cutoff bar,
never carried overnight; at most one entry per symbol per session is taken. Zero-sized positions
are rejected. Capital is reserved across concurrent open positions. Performance metrics (win
rate, avg R, P&L) are calculated over completed round trips, not fill legs. Fee estimates use
`accounting.estimate_charges`. A configurable holdout window (default 2026-12-04) is excluded
from backtesting and reserved for untouched evaluation. Reads are bounded before the holdout
cutoff; the cutoff cannot be moved later for a training run.

### 8.5 Safeguards preserved

- PAPER default; LIVE_AUTO disabled. No real orders submitted; no bypass of funding safeguards.
- Earlier discovery work left `live_execution.py`, `kotak_live.py`, `dashboard_orders.py` and
  `accounting.py` unchanged; the later December 21 reconciliation/capital update above
  intentionally extended `live_execution.py`, `kotak_live.py`, `accounting.py`, `dashboard_backend.py`
  and the dashboard UI while preserving the supervised MIS funding and authorization safeguards.
- No paid APIs, no live-news dependencies, no Ollama integration.
- NSE historical source disabled by default (`NseHistoricalSource` requires
  explicit `authorize_nse=True`; NSE terms restrict automated collection).
- All 207 backend tests pass.

---

## 9. Files changed

| File | Change |
|---|---|
| `.env` | Credential template (gitignored; real values supplied by operator) |
| `kotak_live.py` | Fixed Kotak funds parser: `CollateralValue` is the cash balance (not pledged collateral), `Collateral` is pledged-shares margin (never cash); available cash = Net - Collateral; returns `collateral_value`, `collateral`, `available_cash` fields |
| `kotak_quote_check.py` | Credential placeholder rejection; broker error message in quote diagnostics |
| `live_execution.py` | Added `NSE_CALENDAR`, `current_trading_date()`, `SessionConfig`, `BrokerEligibility`, `mis_broker_cutoff` field; removed `mis_eligibility_confirmed`/`mis_cutoff_confirmed` and `require_mis_current()`; added `mis_preflight()` authenticated order-specific MIS RMS preflight; `_entry_window()` uses `mis_broker_cutoff` and session date check; `verified_cash()` uses corrected fields; added `save_cash_reconciliation`, `load_cash_reconciliation`, `invalidate_cash_reconciliation`, `reconcile_verified_cash()` persistent per-day cash reconciliation with snapshot invalidation after trades/order actions |
| `margin_preview.py` | Fixed variable-shadowing defect: broker RMS response now held in `rms`, separate from operator cash-evidence record; verified cash computed via `reconcile_verified_cash`; returns verified_cash_source; handles missing service.journal gracefully |
| `dashboard_backend.py` | status() and set_budget() use reconcile_verified_cash with withdrawable_balance; displays available_cash_source; added get_trading_date(), set_trading_date(), get_mis_policy(), set_mis_policy(); status includes trading date and MIS policy fields; mis-policy now only allows `mis_broker_cutoff_ist` |
| `report_api.py` | Added GET/POST `/api/dashboard/kotak/trading-date` and GET/POST `/api/dashboard/kotak/mis-policy` endpoints |
| `dashboard/src/KotakSessionPanel.tsx` | Displays effective available balance and source; added trading date (NSE calendar) and MIS policy configuration UI; MIS eligibility confirmation replaced with RMS preflight notice |
| `tests/test_live_execution.py` | 16 regression tests added (9 original + 4 rollover + 3 new funds parser + trading day rollover + NSE calendar) |
| `tests/test_dashboard_backend.py` | Updated 2 tests for corrected collateral/collateral_value fields; added alternate-symbol registration regression test |
| `dashboard/e2e/cash-evidence.spec.ts` | Updated assertions for new effective balance display text |
| `dashboard/src/KotakSessionPanel.tsx` | Displays effective available balance and source |
| `dashboard/src/MisMargin.tsx` | Displays verified_cash_source |
| `docs/guides/mis-policy-verification.md` | New: current-day MIS policy verification workflow; documents that MIS eligibility/cutoff are operator-only, not programmatically verifiable; added alternate trading symbol registration section |
| `docs/README.md` | Added mis-policy-verification.md to index |
| `AGENTS.md` | Key trading safeguards section added |
| `docs/PROJECT_STATUS.md` | Supervised MIS readiness row updated; funding row updated; market-driven discovery row added |
| `docs/architecture/live-execution.md` | MIS daily revalidation section added; margin preview variable-shadowing defect documented; persistent cash reconciliation documented; added alternate trading symbol registration section |
| `docs/architecture/risk-management.md` | Verified-cash rules clarified; collateral-as-cash conditions documented; persistent cash reconciliation and invalidation added |
| `docs/architecture/reuse-assessment.md` | New: reuse and integration assessment of day-trader-skill (MIT) modules vs. India Night Trader |
| `docs/architecture/implementation-plan.md` | New: implementation plan for market-driven discovery, ranking, strategy interface and backtesting |
| `market_data_cache.py` | New: persistent SQLite OHLCV cache, pluggable sources, indicators, coverage tracking |
| `market_ranking.py` | New: market-driven scorer/screener producing a 50-100 stock shortlist with per-stock scores and rejection reasons |
| `strategy.py` | New: extensible strategy interface with opening_range/momentum/vwap strategies |
| `discovery.py` | Added `set_ranking_order()` and `build_ranked_discovery()` to wire market-driven ranking into the discovery workflow (candidate evaluation ordered by ranking score instead of arbitrary token order; open positions preserved; scan reports `sampled` vs `master` universe size). |
| `market_data_cache.py` | New: persistent SQLite OHLCV cache (daily + intraday timestamped candles), pluggable sources (Kotak/NSE), single rupees->paise conversion at ingestion boundary with explicit `unit` field, indicators, coverage tracking, point-in-time loading, no look-ahead bias, legacy schema migration, NSE source disabled by default |
| `market_ranking.py` | New: market-driven scorer/screener producing a 50-100 stock shortlist with per-stock scores and rejection reasons; point-in-time as_of and lookback window; holdout-aware coverage gates |
| `strategy.py` | New: extensible strategy interface with opening_range/momentum/vwap strategies; session-reset VWAP |
| `backtest.py` | New: historical replay/backtesting with slippage, transaction charges, next-bar entry, exit slippage, session-exit enforcement, capital reservation, round-trip metrics, holdout protection |
| `report_api.py` | Wired market-driven ranking into the PAPER discovery endpoint (`POST /api/dashboard/discovery`) |
| `tests/test_market_data_cache.py` | New: 41 backend tests for the cache |
| `tests/test_market_ranking.py` | New: 12 backend tests for ranking/screening |
| `tests/test_strategy.py` | New: 13 backend tests for the strategy interface |
| `tests/test_backtest.py` | New: 9 backend tests for backtesting |
| `tests/test_discovery.py` | Updated: 8 ranking/integration tests added |
| `docs/CHANGELOG.md` | December 18, 2026 entry added (initial + defect fixes) |
| `docs/AI_HANDOFF.md` | This document — updated with discovery/ranking/strategy/backtest sections |

## Dashboard MIS session date

Dashboard MIS now derives the effective IST session date from the published 2026 cash calendar at both preview and confirmation. Existing instrument and account reviews, cash checks and operator authorizations remain in force. Real MIS fills remain unverified.

### Historical dashboard pilot handoff

Use Strategy Intelligence → Historical Data after authenticating and confirming Kotak permits historical collection, storage and PAPER research. Run the 40-stock pilot and review timestamp freshness, gaps and rate-limit failures. Full mode requests daily then one-minute bars; comparison runs only for symbols with complete minute coverage (stored trade bars plus broker-confirmed no-trade minutes reconciled to the cached daily bar; no fabricated candles). Daily-only mode never requests one-minute data. Live daily-only batches 1-40 are verified. A first live full-mode batch 1 (read-only, December 19, 2026) returned `partial`: daily 59/59 reused, one-minute 1,772/3,375 present with 5 skipped rows, 0 confirmed no-trade minutes, 1,603 unresolved and no strategy comparison; 3 of 9 sessions fail reconciliation and multi-day vs single-day broker payloads differed slightly. Real-data strategy comparison therefore remains unverified. The existing archived three-symbol data was not imported. Do not present the mocked comparison as a real-data result, or publish raw broker responses or authentication details.

For a throttled historical fetch, check Broker request diagnostics in Historical Data. The one-stock probe stops on a throttle, stores the cooldown locally and retains candles already written. Do not assume the old generic rate-limited classification proves an exact broker code or a specific Retry-After value. Keep broker monitoring enabled.

Run the daily reconciliation and one-minute diagnostic separately using the existing signed-in PAPER dashboard. If throttled, honor the persisted cooldown. The 21 previously stored daily bars covered the full regular calendar, but the original rejected row was not retained.

Phase 7.1 verification checkpoint: Windows regression ran 596 tests during development with zero failures. The later 75-test targeted group, six architecture tests, TypeScript/production build and 31 Edge browser tests passed. The c1637d0 GitHub Actions run passed backend, production build and Chromium browser steps. The final audit extension joins time-stamped candle summaries to matching signal scan windows. Final local replay artifacts live alongside the read-only archive copy outside Git. [Feature CI](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52771117717)

## PAPER recorder

The recorder writes to a dedicated session database using the existing PAPER ingestion and execution results. Start with the [operating guide](guides/paper-market-recording.md) and [offline evidence](testing/paper-market-recording.md). Preserve the news-shadow working changes and existing holdout.

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](guides/historical-dataset-research.md)
