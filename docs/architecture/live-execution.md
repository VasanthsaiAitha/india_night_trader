# Supervised Kotak CNC execution

**PAPER is the default. LIVE_AUTO is disabled.** LIVE_TEST allows one real buy intent and one later covered sell intent per local journal. The December 8 YESBANK buy was live-verified. The sell, production modification and production cancellation are pending verification. The browser shows execution state and can flag local actions. Broker writes use the supervised terminal.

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

Use read-only `sync` to verify the existing one-share buy and its fill, holdings and positions. For YESBANK, the last verified evidence was one position and zero sellable shares. Wait for a later eligible day and confirmed demat credit. Verify the correct instrument with exactly one share held and sellable, no conflicting order or position, and any DDPI or e-DIS requirement. T1 visibility alone does not establish demat credit. Set `sell_settlement_confirmed` only after this review. [Kotak holdings timing](https://www.kotakneo.com/support/where-can-i-see-the-shares-i-have-purchased/)

Review the new trading date, current band and tick, fresh quote, sell-side margin and estimated sale charges including any applicable depository fee. Show the exact sell order and request separate authorization. With explicit arming, use `sell --limit <reviewed-price>` and its own challenge. Reconcile the order book, trade book and actual holdings after execution, and use the contract note and ledger for charges and proceeds.

## Order lifecycle and duplicate protection

- Before dispatch, SQLite commits the local `SUBMITTING` intent and unique tag. One buy and one sell intent are permitted per journal. A concurrent or repeated request cannot reserve another intent for the same side.
- `RECEIVED` means the broker returned an order ID. `PENDING` and `PARTIAL` reflect broker evidence. A fill requires a matching trade-book record. The journal deduplicates broker fill IDs and checks instrument, side and quantity. `COMPLETE`, `REJECTED` and `CANCELLED` are terminal outcomes when evidence agrees.
- `UNKNOWN` or `RECONCILE` requires investigation. A timeout, ambiguous result or restart never justifies resubmission. Correlation tags are not broker-enforced idempotency keys. Keep the journal and compare saved tag and order ID against broker records. Kotak's trade book is day-scoped, so keep local reconciled fills for later settlement checks.
- An eligible pending test order may be modified with `modify --order-id <id> --limit <price>`, or cancelled with `cancel --order-id <id>`. Both use their own confirmation. The journal permits at most one intent per action type per order and records acknowledgement separately from outcome.

## Emergency stop and manual recovery

Latch **Emergency Stop** or run `live_test.py --mode LIVE_TEST halt`. The journal latch blocks new placements and modification. Already dispatched orders can still fill. An eligible order can be flagged for cancellation from the dashboard. The terminal cancellation still requires its challenge and broker verification. If the API session or whitelisted network is unavailable, check Kotak Neo directly or contact Kotak support. A cancellation does not erase an existing fill. Recheck positions, trade book and charges before any recovery sell. Preserve the journal and never reset it to bypass an order guard.

See [funding and budget safeguards](risk-management.md), [journal schema](database-schema.md) and the [Kotak API reference](https://github.com/Kotak-Neo/kotak-neo-python/tree/main/docs/functions).
