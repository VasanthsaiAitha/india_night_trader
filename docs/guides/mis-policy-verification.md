# Current-Day MIS Policy Verification Workflow

**Purpose:** Verify the supervised MIS policy before any MIS entry on a new India trading date. MIS confirmations are date-scoped and must be revalidated daily.

**Applies to:** Operators preparing for a supervised MIS BUY/SELL test. PAPER remains the default; LIVE_AUTO remains disabled. No real orders are submitted without explicit operator authorization.

---

## Pre-market verification (before 09:15 IST)

### 1. Credentials loaded
- Confirm `.env` contains real values for `NEO_CONSUMER_KEY`, `NEO_MOBILE_NUMBER`, `NEO_UCC`, `NEO_MPIN`.
- No value may start with `REPLACE_WITH_` (the application rejects placeholder credentials).
- Do not share or log these values.

### 2. Static IPv4 whitelist
- Confirm your outbound IPv4 matches Kotak's whitelisted address:
  ```powershell
  curl.exe -4 --fail --silent --show-error https://api.ipify.org/
  ```
- Compare to Kotak Neo → More → Trade API → Add IP.
- The managed transport binds to IPv4 before authentication. If the IPv4 changes, fix the network or whitelist, discard the session, and sign in again.

### 3. Start the dashboard and sign in
- Double-click `start-dashboard.cmd` from the repo root.
- Choose PAPER (default) or S (supervised real order confirmations).
- Enter a fresh 6-digit Kotak authenticator code in the local sign-in form only.

### 4. Refresh broker data
- Click "Refresh broker data" in the Kotak connection panel.
- Confirm the session state is `ACTIVE`.
- Confirm `connected_here` is `true`.

---

## Per-trading-date MIS policy verification

### 5. Review and set `output/live-test/policy.json`
Prepare from `config.live-test.example.json`. All fields must be reviewed and confirmed:

| Field | Requirement | Source |
|-------|-------------|--------|
| `symbol` | Exact NSE cash EQ symbol (e.g. `YESBANK-EQ`) | Kotak instrument search |
| `instrument_token` | NSE instrument token | Kotak `search_scrip` |
| `budget_inr` | Baseline daily budget (positive) | Operator decision |
| `fee_reserve_inr` | Charge reserve (e.g. `25.00`) | Operator review of estimated charges |
| `tick_size_inr` | Instrument tick size | Kotak `dTickSize` / 100 |
| `lower_circuit_inr` | Lower circuit bound | Kotak / NSE |
| `upper_circuit_inr` | Upper circuit bound | Kotak / NSE |
| `whitelisted_ipv4` | Public static IPv4 whitelisted at Kotak | Step 2 |
| `session_date` | Today's India trading date (weekday) | NSE calendar |
| `open_ist` | `09:15` | NSE regular session |
| `close_ist` | `15:15` at latest | NSE regular session |
| `account_eligibility_confirmed` | `true` only after Kotak confirmation | Account eligibility review |
| `static_ip_whitelist_confirmed` | `true` only after IP verification | Step 2 |
| `sandbox_reviewed` | `true` only after sandbox review | No retail sandbox verified |
| `instrument_and_session_verified` | `true` only after instrument confirmation | Kotak `verify_instrument` |
| `sell_settlement_confirmed` | `false` until delivery settlement confirmed | For CNC sell only |
| `mis_broker_cutoff_ist` | Broker square-off cutoff (default `15:05`) | Kotak confirmation |

### 6. Confirm MIS account and instrument eligibility
- Contact Kotak to confirm:
  - Account-specific NSE cash MIS permission.
  - Instrument-specific MIS eligibility for the chosen symbol (some stocks are restricted).
  - Trade API access for the account.
- These are policy-level confirmations (`account_eligibility_confirmed`, `instrument_confirmed`). MIS eligibility itself is validated order-specifically through authenticated RMS margin preflight before each order, not as a daily manual confirmation.

### 7. Confirm MIS broker cutoff
- Kotak publishes MIS square-off at **15:05 IST** and auto square-off at **15:20 IST**. Earlier liquidation is possible.
- Confirm the applicable cutoff and charges directly with Kotak.
- Confirm there is sufficient supervised exit window after entry (close must be after 15:00 IST, at most 15:15).
- Set `mis_broker_cutoff_ist` via the dashboard or policy file (default `15:05`).

#### MIS eligibility is validated order-specifically, not daily
Kotak's available SDK methods expose no account-level MIS eligibility field that can be auto-confirmed. Instead of a daily manual `mis_eligibility_confirmed` flag, every MIS entry preview or placement performs an authenticated Kotak RMS margin check (`margin_required` with `product=MIS`) for the exact proposed order. The RMS result must pass (`stat=ok`, `stCode=200`, `rmsVldtd=OK`, `insufFund=0`) and `avlCash` must cover `ordMrgn` + `fee_reserve`.

The RMS pass is preflight evidence that the broker accepted the margin calculation for this order at this moment. It is NOT guaranteed order acceptance: the broker may still reject at placement time due to market conditions, risk limits, or session state.

#### Alternate trading symbol registration
A supervised MIS action may target a reviewed symbol other than the account policy's base symbol (for example `IDEA-EQ` or `ALT-EQ`). Before previewing an alternate symbol:

1. Create a separate reviewed MIS policy JSON in `output/live-test/mis/<SYMBOL>-EQ.json` with the alternate symbol's instrument token, tick, circuits, budget, static IPv4, and `instrument_confirmed: true`.
2. The dashboard `preview` call with `symbol` set to the alternate symbol validates the policy file, verifies the instrument against Kotak (`verify_instrument`), checks for conflicting historical instrument mappings, and records the symbol-to-token mapping in the journal's `mis_tokens` setting.
3. The mapping is persisted once and reused on subsequent previews. A conflicting mapping (same symbol mapped to a different token, or same token mapped to a different symbol) is rejected.
4. The alternate symbol must use the same static IPv4 and budget as the account policy. A separate token must not collide with the account policy's own token.
5. No order is placed during preview. The mapping is only a registration step; the actual buy or sell still requires separate operator authorization via the `AUTHORIZE <challenge>` phrase.

This registration happens inside `dashboard_orders.execution()` and uses a single journal write transaction for the `mis_tokens` update — no nested transaction is started.

---

## Pre-entry verification (immediately before MIS BUY)

### 8. Get a fresh live quote
- Click "Get fresh quote" in the dashboard or run `live_test.py --mode LIVE_TEST --config ... quote`.
- Confirm the quote is two-sided, within 60 seconds, and on the reviewed India trading date.
- The backend rejects stale depth and wrong trading dates.

### 9. Read-only MIS margin preview
- Open "Read-only MIS margin preview" in the dashboard.
- Enter symbol, budget, and optional hypothetical limit.
- Review:
  - `avlCash` (broker margin preview cash) — must cover `ordMrgn` + reserve.
  - `ordMrgn` (required order margin) — from Kotak RMS.
  - `rms_passed` — must be true.
  - `verified_cash` — application-verified cash (excludes collateral).
  - `net` — buying power (caps budget allocation).
  - `funded` — must be true for the order to proceed.
- The application computes `required = max(price, ordMrgn) + fee_reserve`. The `fee_reserve` is **application configuration** (from `fee_reserve_inr` in the policy), not a Kotak requirement.

### 10. Confirm funding
- `verified_cash` must be >= `required`.
- Collateral (`CollateralValue`) is never counted as cash. If `NotionalCash` is ₹0 and `Net` is collateral-backed, verified cash is ₹0 and the buy is blocked.
- A confirmed pay-in (`RmsPayInAmt`) can raise verified cash only when `RmsPayOutAmt` and `MarginUsed` are also present.

---

## MIS entry and exit

### 11. Supervised MIS BUY (operator-authorized)
- Dashboard → Supervised Orders → Product: MIS → Action: Buy → enter reviewed limit.
- Click "Preview buy." All preflight checks run: IP match, session date, MIS revalidation, quote freshness, margin, funding, inventory.
- Review the preview details.
- Type the `AUTHORIZE <challenge>` phrase exactly and confirm within 45 seconds.
- Run `sync` afterward to reconcile order book, trade book, holdings, positions.

### 12. Supervised MIS SELL (exit)
- Confirm one verified same-day MIS buy fill and one matching broker long position.
- Dashboard → Supervised Orders → Product: MIS → Action: Sell to exit → enter exit limit.
- Preview, verify prior buy, margin, quote freshness (≤60s, same India date).
- Operator confirms with a separate `AUTHORIZE <challenge>`.
- Run `sync` afterward; verify zero open orders and zero net MIS quantity.

### 13. Cutoff escalation
- 14:30 IST: New MIS entries and entry modifications stop.
- 14:45 IST: Review and cancel pending entries; authorize exits.
- 15:00 IST: Unresolved exposure triggers urgent escalation.
- 15:05 IST: Backend stops MIS placements and modifications. Resolve exposure earlier; check Kotak directly if exit fails.

---

## Post-session

### 14. Reconcile charges
- Open Statement reconciliation in the dashboard.
- Select MIS and the trading date.
- Enter matched fill IDs, attributable charges from contract notes, and signed ledger net.
- Save only when both statements balance.

### 15. Disconnect
- Disconnect Kotak from the dashboard. A restart requires fresh sign-in.

---

**Reminder:** `LIVE_AUTO` is disabled. Every MIS action (entry and exit) requires separate explicit operator authorization. Never bypass funding safeguards. Never clear the journal to retry after an ambiguous result.

## Dashboard MIS session date

For supervised dashboard MIS, the app derives the session date at preview and confirmation from IST and the official 2026 calendar. The manual session-date field still applies to CNC and CLI workflows. For dashboard MIS, keep instrument and account reviews current, use the earlier applicable broker deadline with a 15:05 IST maximum, and verify fresh exact-order RMS and full cash before authorizing each action.
