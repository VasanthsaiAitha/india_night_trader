# Supervised Kotak CNC execution

**PAPER is the default. LIVE_AUTO is disabled.** LIVE_TEST allows one CNC buy and one later covered CNC sell per local journal, plus the separately gated [MIS pilot](../guides/supervised-mis.md). The December 8 YESBANK CNC buy and December 9 CNC sell were live-verified. The first intraday MIS round trip completed on December 21, 2026 (YESBANK-EQ, buy ₹18.53 / sell ₹18.49). Final charges, production modification, and production cancellation remain pending verification. Use the [dashboard](../guides/dashboard-guide.md) for supervised operations or the legacy CNC terminal below. See [inventory reconciliation](accounting.md).

## Before arming

1. Confirm NSE CNC delivery eligibility and any account or residency restrictions with Kotak. Verify delivery authority such as DDPI or e-DIS before a sell. A read-only request or margin preview does not verify order permission.
2. Use the approved static IPv4 and verify that the broker sees that address on the authenticated session. Disconnect the dashboard broker session before taking terminal ownership of the journal.
3. Review whether a supported broker sandbox is available. Public retail sandbox credentials and onboarding were not verified. Automated tests use mocks. Production tests require explicit authorization.
4. Prepare the Git-ignored `output/live-test/policy.json` from `config.live-test.example.json`. The example has disabled flags and invalid placeholder values. Set the reviewed NSE EQ symbol/token, tick, circuit bounds, positive charge reserve, baseline budget, static IPv4, reviewed India trading date and window. Verify the official market calendar. The app bounds the window to 09:15–15:15 IST on weekdays. Keep the baseline journal identity for both legs. Adjust a daily allocation through the dashboard if needed. Leave settlement false until independently verified.

## Read-only first

```powershell
& .\.venv\Scripts\python.exe -B .\live_test.py --mode LIVE_TEST --config .\output\live-test\policy.json session
```

In the supervised terminal, use `check`, `quote`, `funds`, `margin --side B --limit <price>`, `holdings`, `positions` and `sync`. A standalone command can replace `session` at launch. Use `order-status --order-id <id>` and `history --order-id <id>` for a known test order. Use `trade-book` for test fills. See [authentication and IPv4](../guides/kotak-authentication.md) and [session management](session-management.md).

## BUY workflow

For a new test only, verify that no test buy intent exists and that the instrument has no holdings, position or outstanding order. Check the quote, price limit, cash and margin. Present the exact symbol, side, one-share quantity, CNC DAY limit, estimated charges and total against the budget before asking for explicit authorization. The budget includes a charge reserve. The contract note and cash ledger determine actual charges.

After consent, exit any read-only terminal and set `$env:NIGHT_TRADER_ENABLE_LIVE_TEST = 'YES'` only in the PowerShell process that starts the supervised terminal. Enter `buy --limit <reviewed-price>` and type the fresh terminal challenge only for the authorized order. Use `sync` afterward. When finished, exit the terminal flow and run `Remove-Item Env:NIGHT_TRADER_ENABLE_LIVE_TEST` in that PowerShell process. Do not place another buy for the existing YESBANK test.

## SELL workflow

The placement command checks holdings, positions, open orders, instrument eligibility, margin and the prior buy before asking for authorization. It requires usable bid and ask depth with a Kotak update timestamp from the reviewed India trading date and an age of at most 60 seconds. It repeats those checks after authorization. The prompt shows the depth and configured charge reserve. Check the reserve against the expected delivery and depository charges before arming. Confirm actual charges from the contract note and ledger after execution.

Use read-only `sync` to verify the existing one-share buy and its fill, holdings and positions. For the December 9 YESBANK test, the operator confirmed demat credit, and the broker reported one share held and sellable before the limit sell. Wait for a later eligible day and confirmed demat credit. Verify the correct instrument with exactly one share held and sellable, no conflicting order or position, and any DDPI or e-DIS requirement. T1 visibility alone does not establish demat credit. Set `sell_settlement_confirmed` only after this review. [Kotak holdings timing](https://www.kotakneo.com/support/where-can-i-see-the-shares-i-have-purchased/)

Review the new trading date, current band and tick, fresh quote, sell-side margin and estimated sale charges including any applicable depository fee. Show the exact sell order and request separate authorization. With explicit arming, use `sell --limit <reviewed-price>` and its own challenge. Reconcile the order book, trade book and actual holdings after execution, and use the contract note and ledger for charges and proceeds.

## Order lifecycle and duplicate protection

- Before dispatch, SQLite commits the local `SUBMITTING` intent and unique tag. CNC uniqueness is per side for the journal lifetime. MIS uniqueness is per India date and side. A concurrent or repeated request cannot reserve another intent for the same side.
- `RECEIVED` means the broker returned an order ID. `PENDING` and `PARTIAL` reflect broker evidence. A fill requires a matching trade-book record. The journal deduplicates broker fill IDs and checks instrument, side and quantity. `COMPLETE`, `REJECTED` and `CANCELLED` are terminal outcomes when evidence agrees.
- `UNKNOWN` or `RECONCILE` requires investigation. A timeout, ambiguous result or restart never justifies resubmission. Correlation tags are not broker-enforced idempotency keys. Keep the journal and compare saved tag and order ID against broker records. Kotak's trade book is day-scoped, so keep local reconciled fills for later settlement checks.
- An eligible pending test order may be modified with `modify --order-id <id> --limit <price>`, or cancelled with `cancel --order-id <id>`. Both use their own confirmation. The journal permits at most one intent per action type per order and records acknowledgement separately from outcome.

## Emergency stop and manual recovery

Latch **Emergency Stop** or run `live_test.py --mode LIVE_TEST halt`. The journal latch blocks new placements and modification. Already dispatched orders can still fill. An eligible order can be flagged for cancellation from the dashboard. Actual cancellation requires its own dashboard or terminal challenge and broker verification. If the API session or whitelisted network is unavailable, check Kotak Neo directly or contact Kotak support. A cancellation does not erase an existing fill. Recheck positions, trade book and charges before any recovery sell. Preserve the journal and never reset it to bypass an order guard.

See [funding and budget safeguards](risk-management.md), [journal schema](database-schema.md) and the [Kotak API reference](https://github.com/Kotak-Neo/kotak-neo-python/tree/main/docs/functions).

### Available Cash Balance mapping

Kotak documents Limits Net as available margin/cash and CollateralValue as collateral, including pledged securities. Margin avlCash is used for order affordability. Neither published definition establishes a cash-only equivalent of the app's Available Cash Balance. Retain conservative cash verification pending a broker-confirmed field excluding pledged funds and leverage. Fresh buy checks cap the greater of full purchase value and order margin plus the charge reserve against both cash and configured budget.

### Broker buying power and live allocations

The dashboard displays Limits Net as buying power. A fresh Net caps the uncommitted portion of a saved budget. Reserved and deployed capital still count against the total allocation. Saving a budget grants no order authority. Each buy checks fresh Limits and order-specific Margin with RMS and insufficient-funds validation. The full purchase price or required margin, whichever is higher, plus a reserve covering estimated charges must fit the budget and verified cash. A zero NotionalCash alone does not block allocation. Collateral remains excluded from cash verification. Do not use Net or avlCash alone as evidence of unencumbered cash.

### MIS daily revalidation

MIS eligibility and cutoff confirmations are date-scoped. `Policy.require_mis_current()` revalidates `mis_eligibility_confirmed` and `mis_cutoff_confirmed` against today's India trading date before every MIS entry preview or placement. A new trading date requires the operator to reconfirm account eligibility, instrument eligibility and the broker cutoff with Kotak before any MIS entry. Both confirmations default false. The backend stops MIS placements and modifications at 15:05 IST; resolve exposure earlier and check Kotak directly if an exit fails.

### Margin preview

The read-only MIS margin preview separates the broker RMS response (`margin_evidence`) from the operator cash-evidence journal record. Previously a single variable held both, so an absent cash-evidence record overwrote the RMS fields and produced a `TypeError`. RMS fields are now read from `rms`, and verified cash is computed separately via `reconcile_verified_cash`. Quote staleness, crossed bid/ask and off-tick limits are reported before the Margin API is called.

### Persistent cash reconciliation

Verified cash is reconciled per India trading day and persisted (`cash_reconciliation:<date>`). It is invalidated and recomputed against fresh broker data after any trade, order modification or cancellation, any cash-evidence change (deposit/withdrawal/withdrawable balance), collateral change, or a new trading date. See [risk management](risk-management.md).

## Dashboard MIS session date

Dashboard MIS derives an effective session date from the actual IST date and NSE circular CMTR71775. It blocks weekends, listed holidays and dates outside the supported calendar year. The file and authentication policy stay intact. Preview and confirmation derive the date independently, and confirmation compares the full effective policy. CNC and CLI still use their reviewed file date. Authenticated exact-order RMS and full verified cash remain required. The broker cutoff is capped at 15:05 IST.

## Supervised MIS sell reliability

Dashboard MIS sell review and confirmation are separate. Confirmation repeats the covered position, order, trade, instrument, RMS and funding checks once, verifies broker-observed IPv4 near placement, refreshes quote, and checks challenge expiry before reserving the intent. An IP failure leaves no sell intent. The interactive CLI and other actions retain their existing checks.

## MIS entry limits and duplicate orders

MIS buy intents count against mis_daily_entry_limit for the entire account journal each India date, including failed or cancelled intents. Same-day filled purchase cost plus the configured reserve per prior intent consumes cumulative allocation. New entries require cleared exposure. Dashboard reviews bind to the current entry count or exact covered entry, and the journal reserves submission before calling the broker. Ambiguous results still require reconciliation. The entry limit does not block a covered exit.

## Alternate trading symbol registration

A supervised MIS action may target a reviewed symbol other than the account policy's base symbol (for example `IDEA-EQ`). Before previewing an alternate symbol:

1. Create a separate reviewed MIS policy JSON in `output/live-test/mis/<SYMBOL>-EQ.json` with the alternate symbol's instrument token, tick, circuit bounds, budget, static IPv4, and `instrument_confirmed: true`.
2. The dashboard preview call with `symbol` set to the alternate symbol validates the policy file, verifies the instrument against Kotak (`verify_instrument`), checks for conflicting historical instrument mappings, and records the symbol-to-token mapping in the journal's `mis_tokens` setting.
3. The mapping is persisted once and reused on subsequent previews. A conflicting mapping (same symbol mapped to a different token, or same token mapped to a different symbol) is rejected.
4. The alternate symbol must use the same static IPv4 and budget as the account policy. A separate token must not collide with the account policy's own token.
5. No order is placed during preview. The mapping is only a registration step; the actual buy or sell still requires separate operator authorization via the `AUTHORIZE <challenge>` phrase.

The registration writes `mis_tokens` in a single journal write transaction — no nested transaction is started.

## External MIS exit reconciliation

POST /api/dashboard/mis-recovery requires the usual same-origin local dashboard checks, a supervised session on the current instrument policy, and a reconciled Kotak connection. The operation checks authenticated order, trade and position records. It imports a completed one-share external exit only when broker inventory is flat, the completed buy is verified, and exactly one unambiguous same-day sell matches. The endpoint performs no broker write. Imported sell orders record both `limit_price` and immutable `original_limit_price`.

## External order-change reconciliation

`Journal.refresh()` compares each known order's broker state, executed quantity and limit against the local journal. `orders.original_limit_price` is written when an order intent is created (or imported by external MIS recovery) and is never overwritten by later updates; `orders.limit_price` follows broker-confirmed changes or detected external changes. Suspected changes append idempotent `order_events` rows keyed by a deterministic `dedupe_key`: `EXTERNAL_MODIFY`, `EXTERNAL_CANCEL`, `EXTERNAL_REJECT`, `PARTIAL_FILL` and `LOCAL_MODIFY_CONFIRMED`. A local cancel action is not mislabeled as external, a broker MKT limit of `0` is ignored, and duplicate syncs do not duplicate events. When a change candidate exists, the sync fetches normalized order history once; `KotakGateway.history()` accepts both direct and double-wrapped response envelopes. If history is unavailable, the event stores `history = NULL` rather than inventing details and the sync still completes.

`Journal.view()` exposes `original_limit_price`, `events`/`order_events` and `externally_modified`, and tolerates legacy schemas without event columns by returning empty events and falling back to `limit_price`. The dashboard shows current versus original limit, an external-change marker and event history. This behavior is mock-tested with a fake broker; no live external modification, cancellation or rejection has been observed in production. The December 21 MIS orders show recorded original limits and no external events.

## Reusable capital, realized P&L and estimated versus actual charges

`Journal.capital()` tracks open buy lots FIFO (using `entry_order_key` for MIS when present), so deployed capital reflects remaining open cost and closing one position no longer zeroes an entire product's deployed capital. Completed same-day matched lots produce realized gross P&L and modeled estimated charges/net P&L. Actual charges and actual net P&L remain `None` until documented charges exist for every realized lot and fill; partial quantities or fills spanning lots prorate documented charges. Reusable capital is `allocated - reserved - deployed + realized P&L`, using actual net when fully documented and otherwise gross. Estimated charges, actual charges, cumulative daily buy spending and MIS entry count are reported separately.

`_new_intent_check()` checks reusable capital and `mis_entries_today`, so realized losses reduce available capital and closing a position does not reset the daily entry limit. `accounting.reconcile_mis()` reports `gross_pnl`, `estimated_charges`, `estimated_net_pnl`, `actual_charges` and `net_pnl`. Dashboard status sends `mis_daily_limit` and preserves integer counts and `None` while serializing Decimals as strings.

December 21, 2026 journal verification with the ₹100 allocation: reserved ₹0, deployed ₹0, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net P&L −₹0.05, actual charges/net pending contract notes, reusable/remaining capital ₹99.96, cumulative daily spending ₹18.53 and MIS entries today 1/1. The earlier display's ₹100 remaining ignored the realized loss and has been corrected; actual contract-note charges remain pending.


## Historical universe and amendment reserves

Amendment capital calculations exclude the order being replaced from cumulative commitments and add the proposed price and reserve once.


## Dashboard MIS buy confirmation

Dashboard MIS buy and sell confirmations recheck broker state, verify IPv4 once near placement, refresh the quote and enforce approval expiry before reserving the order. Broker read retries remain in effect.
