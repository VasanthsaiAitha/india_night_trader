# Supervised Kotak CNC execution

**PAPER is the default. LIVE_AUTO is disabled.** LIVE_TEST allows one CNC buy and one later covered CNC sell per local journal, plus the separately gated [MIS pilot](../guides/supervised-mis.md). The December 8 YESBANK buy was live-verified. Production sell placement and the one-share fill were verified on December 9. Final holdings and charges, production modification, and production cancellation remain pending verification. Use the [dashboard](../guides/dashboard-guide.md) for supervised operations or the legacy CNC terminal below. See [inventory reconciliation](accounting.md).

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
