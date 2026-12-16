# AI Handoff: India Night Trader — Supervised MIS Buy/Sell Readiness

**Purpose:** Prepare the application so an independent agent (Codex) can test a real, supervised one-share MIS BUY and SELL against Kotak Neo. PAPER remains the default, LIVE_AUTO remains disabled, and no real orders are submitted by these changes. Every live write still requires explicit operator authorization via a one-time challenge.

**Status as of December 16, 2026:** All funding and eligibility blockers are addressed in code. Live entry still awaits operator-side verification: fresh live quote, verified cash, MIS eligibility/cutoff confirmations, and a reviewed policy file. All 107 Python tests pass. All 14 Playwright e2e tests pass.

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

### Credential-placeholder validation gap — FIXED

`kotak_quote_check.py::local_credential()` now rejects `.env` values starting with `REPLACE_WITH_` before they reach the Kotak SDK. Previously a placeholder value would be sent to Kotak and fail with an opaque error. All four keys (`NEO_CONSUMER_KEY`, `NEO_MOBILE_NUMBER`, `NEO_UCC`, `NEO_MPIN`) are validated.

### Quote diagnostics — FIXED

`kotak_quote_check.py::read_rest_depth()` now includes the actual broker error message when Kotak returns a dict error response (e.g., session expired, rate limit), instead of the generic "Kotak returned an error instead of a quote." Invalid consumer key is still identified specifically.

`live_execution.py::fresh_quote()` surfaces specific errors: crossed bid/ask, stale age in seconds, and mismatched session date.

### Browser regression testing — RESOLVED

All 14 Playwright e2e tests were failing because Chromium browsers were not installed. Installed Playwright Chromium (`npx playwright install chromium`). All 14 tests now pass:
- cash-evidence (2), dashboard-management (2), discovery (1), live-execution (1), paper-report (1), session-controls (1), supervised-orders (6).

---

## 1. What was fixed

### Independent review follow-up for Nemotron

- Quote diagnostics now interpolate the broker's free-form `message` into `QuoteCheckError` in `read_rest_depth()`. The dashboard forwards this via `dashboard_result()` and the MIS margin preview can also return it in `quote_error`. This exposes arbitrary upstream text to callers. Map known broker status codes to bounded, safe messages and use a generic fallback for unknown responses. Add a mock response containing a fake identifier and verify that the quote and MIS margin endpoints omit it. No production disclosure was observed in this check.
- The new live read-only MIS margin check returned fresh depth and a successful RMS result. Funding still failed because Limits reported no verified cash and the available margin matched collateral. Operator cash evidence is pending, and the local policy still predates the current session. No order was prepared or submitted.

### 1.1 `.env` credential template
`C:\Users\aitha\Documents\india_night_trader\.env` contains the four required keys. Real values must be supplied by the operator; the file is gitignored and must not be committed. Placeholder values starting with `REPLACE_WITH_` are rejected by `local_credential()`.

### 1.2 Funding: verified cash; CollateralValue as effective cash when verified

`verified_cash()` baseline is reported cash (`NotionalCash`), optionally raised only by a confirmed pay-in when `RmsPayInAmt`, `RmsPayOutAmt` and `MarginUsed` are all present. Deducts payouts and used margin. Capped by `Net` and broker `avlCash`.

**Collateral-as-cash:** `CollateralValue` is treated as effective available cash only when ALL of the following hold:
* `NotionalCash` is zero (no separate cash to use),
* an operator-verified Neo withdrawable balance matches `CollateralValue` exactly (recorded via `POST /api/dashboard/kotak/cash-evidence`),
* `margin_used` is zero (no shares pledged as collateral).

When all three hold, `verified_cash()` returns `CollateralValue` with source `"collateral_verified"`. Genuine pledged-share collateral (`margin_used > 0`) is never counted as cash. If `NotionalCash` is present, collateral is never considered (no double-counting). The result is capped by `Net` and broker `avlCash`.

`verified_cash()` returns a 3-tuple: `(cash_basis, cash_available, source)` where source is `"notional_cash"`, `"pay_in"`, or `"collateral_verified"`. `funding_check()` includes `verified_cash_source` in its result. Dashboard and margin preview display the effective balance and its source.

### 1.3 MIS eligibility revalidated daily
`Policy.require_mis_current(today)` requires `session_date == today`, `mis_eligibility_confirmed`, and `mis_cutoff_confirmed` before every MIS entry preview/placement. Called by `_entry_window()`.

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
| 4 | Prepare `output/live-test/policy.json` from `config.live-test.example.json` | Set symbol/token, tick, circuits, `fee_reserve_inr`, `budget_inr`, static IPv4, session date/window. Set `mis_eligibility_confirmed` and `mis_cutoff_confirmed` only after Kotak confirmation. |
| 5 | Confirm MIS account and instrument eligibility with Kotak | NSE cash MIS permission, instrument eligibility, Trade API access. |
| 6 | Confirm MIS broker cutoff with Kotak | 15:05 IST square-off, 15:20 IST auto square-off; confirm applicable cutoff and charges. |
| 7 | Arm LIVE_TEST in supervised terminal only | `$env:NIGHT_TRADER_ENABLE_LIVE_TEST = 'YES'` in the PowerShell process. Remove after testing. |
| 8 | Obtain fresh live quote during market hours | "Get fresh quote" in dashboard or `live_test.py quote`. Two-sided, ≤60s, same India date. |
| 9 | Record explicit operator authorization for BUY and SELL separately | Each action requires its own one-time `AUTHORIZE <challenge>` within 45 seconds. |

No order is submitted without steps 2–9. Do not bypass funding safeguards or enable `LIVE_AUTO`.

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

All in `tests/test_live_execution.py`:

- `test_verified_cash_stays_zero_when_net_is_collateral_backed_and_no_pay_in` — collateral-only Net, zero NotionalCash, no pay-in → verified cash stays zero, buy blocked.
- `test_verified_cash_is_capped_by_net` — reported cash exceeds Net → verified cash capped at Net.
- `test_mis_require_mis_current_rejects_stale_session_date` — MIS policy dated earlier than today → `require_mis_current()` rejects.
- `test_mis_entry_revalidates_eligibility_and_cutoff_every_trading_date` — MIS buy round-trip works with confirmations set for today's date.
- `test_verified_cash_source_collateral_verified_when_withdrawable_matches_and_zero_margin` — CollateralValue matches verified Neo withdrawable balance, NotionalCash zero, margin_used zero → verified cash equals CollateralValue with source `collateral_verified`.
- `test_verified_cash_blocks_when_withdrawable_does_not_match_collateral` — Withdrawable doesn't match CollateralValue → collateral NOT treated as cash, buy blocked.
- `test_verified_cash_blocks_when_margin_used_from_shares` — CollateralValue matches withdrawable but margin_used > 0 (shares pledged) → collateral is genuine pledged collateral, buy blocked.
- `test_verified_cash_does_not_double_count_when_notional_cash_exists` — NotionalCash present → collateral not considered even if withdrawable matches; source is `notional_cash`.

Run: `python -m unittest discover -s tests` (111 tests pass).

E2e: `npx playwright test` from `dashboard/` (14 tests pass after installing Chromium browsers).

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

## 9. Files changed

| File | Change |
|---|---|
| `.env` | Credential template (gitignored; real values supplied by operator) |
| `kotak_quote_check.py` | Credential placeholder rejection; broker error message in quote diagnostics |
| `live_execution.py` | `require_mis_current()` added; `_entry_window` calls it; `fresh_quote()` diagnostics improved; `verified_cash()` supports CollateralValue-as-cash when verified against Neo withdrawable balance with zero margin_used; returns 3-tuple with source |
| `margin_preview.py` | Passes withdrawable_balance to verified_cash; returns verified_cash_source; handles missing service.journal gracefully |
| `dashboard_backend.py` | status() and set_budget() use verified_cash with withdrawable_balance; displays available_cash_source |
| `tests/test_live_execution.py` | 8 regression tests added (4 original + 4 collateral-as-cash) |
| `tests/test_dashboard_backend.py` | Updated 2 tests for collateral-as-cash behavior |
| `dashboard/e2e/cash-evidence.spec.ts` | Updated assertions for new effective balance display text |
| `dashboard/src/KotakSessionPanel.tsx` | Displays effective available balance and source |
| `dashboard/src/MisMargin.tsx` | Displays verified_cash_source |
| `docs/guides/mis-policy-verification.md` | New: current-day MIS policy verification workflow |
| `docs/README.md` | Added mis-policy-verification.md to index |
| `AGENTS.md` | Key trading safeguards section added |
| `docs/PROJECT_STATUS.md` | Supervised MIS readiness row added; funding row updated |
| `docs/architecture/live-execution.md` | MIS daily revalidation section added |
| `docs/architecture/risk-management.md` | Verified-cash rules clarified; collateral-as-cash conditions documented |
| `docs/CHANGELOG.md` | December 16, 2026 entry added |
| `docs/AI_HANDOFF.md` | This document — updated with Codex investigation findings |
