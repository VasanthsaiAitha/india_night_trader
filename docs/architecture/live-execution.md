# Supervised Kotak Neo execution test

## Scope and isolation

The paper engine, replay data and holdout are separate from this test. `PAPER` is the default. `LIVE_AUTO` always exits disabled. The dashboard reads an isolated local SQLite journal. It can latch an emergency stop and flag an order for cancellation. The terminal is the only path to a broker write, and every placement, modification and cancellation requires a fresh typed challenge.

The test allows one buy intent and one later covered sell intent for one NSE cash EQ instrument per journal. Both use one share, CNC delivery, limit, DAY and regular market hours. The default budget is ₹200, including a configurable reserve for charges. The code checks the cash balance, broker margin, price bands and tick before submitting. Same-day exits, short selling, leverage, AMO and derivatives are outside this test. Keep other activity in the test symbol paused during the test.

The funding check first requires a successful CNC margin preview and enough preview cash for the required margin and reserve. For a buy, it separately requires cash for the full limit value or margin, whichever is higher, plus the reserve. It uses the larger of reported cash and broker-reported same-day pay-ins (after any negative cash balance), minus reported payouts and used margin. It considers pay-ins only when both deduction fields are present. It caps the result by both broker availability figures and excludes collateral from the cash calculation. This is an app-level conservative check. Kotak does not document a universal ledger reconciliation formula. [Kotak Limits accounting issue](https://github.com/Kotak-Neo/kotak-neo-python/issues/51)

## Broker checks before arming

1. Confirm API order eligibility with Kotak for the account's residency and account type, NSE cash delivery access, and whether sell authorization such as DDPI or depository TPIN is required. Confirm any account restrictions that apply while you are in the US.
2. Whitelist the public **static IPv4** in Kotak and authenticate from the same network. Kotak applies this to place, modify and cancel. Its `whatsmyip` endpoint reports the session's observed IP. It does not prove that Kotak accepted that address on the whitelist.
3. Ask Kotak whether it offers a supported sandbox for this account and how to obtain credentials. The SDK's UAT setting is described as internal. A supported retail test endpoint and credentials were not verified. Automated verification uses mocks.
4. Choose a regular NSE trading date and a supervised window between 09:15 and 15:15 IST. Review the holiday calendar and any special session notices for that date. Verify the symbol, token, tick, current circuit bounds and expected charges. Use a symbol with no existing holdings or open orders. Copy the disabled example to `output/live-test/policy.json` and fill in the reviewed values there. Keep the budget and symbol fixed for both legs. The example cannot arm a session.

Sources: [Kotak static IP requirements](https://www.kotakneo.com/platform/kotak-neo-trade-api/static-ip-details/), [Kotak SDK function reference](https://github.com/Kotak-Neo/kotak-neo-python/tree/main/docs/functions), [Kotak SDK environment source](https://github.com/Kotak-Neo/kotak-neo-python/blob/main/neo_api_client/rest.py), [NSE account eligibility guidance](https://betanseapi.nseindia.com/static/trade/members-faqs-nri-trading-account) and [NSE continuous market guidance](https://betanseapi.nseindia.com/static/trade/continuous-markets-FAQs).

## Procedure for the supervised session

From the repository root, run the broker read-only check first. It verifies observed IP against the policy, funds and readable report endpoints. A successful check does not establish production order permissions.

```powershell
& .\.venv\Scripts\python.exe .\live_test.py --mode LIVE_TEST --config .\output\live-test\policy.json check
```

The consumer key, registered mobile, UCC and optional MPIN can come from the local ignored `.env`. Enter the current TOTP at the masked terminal prompt. If MPIN is absent, the terminal prompts for it too. The browser never receives these credentials. A standalone broker command starts its own session. Keep FastAPI and Vite bound to loopback and the journal in the ignored local output directory.

For the separately authorized buy, set `NIGHT_TRADER_ENABLE_LIVE_TEST=YES` only in the supervised PowerShell process. Run the command with `buy --limit <reviewed-price>` in place of `check`, review the exact symbol, quantity and price in the terminal, and type its one-time challenge only if authorized. Use `sync` to refresh the dashboard and `order-status --order-id <id>` and `history --order-id <id>` to inspect specific orders. `funds`, `margin --side B --limit <price>`, `trade-book` and `positions` also expose sanitized broker data. Run `modify --order-id <id> --limit <price>` only for an eligible pending order, with its own challenge.

The receipt is only acknowledgement. The journal confirms a fill using broker order and trade-book evidence. A sell is a separate authorized session on a later trading date after Kotak reports exactly one sellable share and positions agree. Verify settlement in Kotak Neo before setting `sell_settlement_confirmed` to true. A sellable quantity may not by itself establish settled delivery. Re-review the session and current tick/bands, update the local policy and use `sell --limit <reviewed-price>` with its own challenge. Remove the arming variable when finished. Kotak's trade book reports the day's executions and does not provide complete actual charges. Use the contract note for actual charges.

## Read-only settlement verification

Keep the same journal and instrument policy. Run the existing `sync` command from PowerShell. It reconciles the recorded buy, current positions and broker holdings without placing an order.

```powershell
& .\.venv\Scripts\python.exe -B .\live_test.py --mode LIVE_TEST --config .\output\live-test\policy.json sync
```

In the output, check that the recorded buy has one confirmed fill and `test_holding` shows one share held and one sellable. In Kotak Neo, verify the share has been credited to the demat account and check whether your account requires DDPI or e-DIS for delivery. Kotak may show a share in T1 Holdings before its demat credit. Leave the local settlement flag false until the delivery check is complete. [Kotak holdings timing](https://www.kotakneo.com/support/where-can-i-see-the-shares-i-have-purchased/) · [Kotak holdings API](https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/functions/portfolio/holdings.md)

## Trading session reuse

Start the supervised terminal for repeated broker commands:

```powershell
& .\.venv\Scripts\python.exe -B .\live_test.py --mode LIVE_TEST --config .\output\live-test\policy.json session
```

Enter `check` to authenticate and verify the IPv4. Use `quote`, `funds`, `margin --side B --limit <price>`, `holdings`, `positions`, or `sync` in the same terminal. They reuse the SDK client, including the trade token, session ID and base URL, while Kotak accepts the session. Use `exit` to close the client and discard the in-memory session. The application allows one managed terminal per journal. Only health status and timestamps are stored and shown on the dashboard.

If Kotak rejects the session, use `sync` to log in again and reconcile broker records before placing or modifying an order. The application never replays a failed request automatically. Manual arming and per-order authorization still apply. [Kotak authentication and expiry guidance](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/troubleshooting.md) · [Kotak static IP rules](https://www.kotakneo.com/platform/kotak-neo-trade-api/static-ip-details/)

## Browser-managed sessions

Use the loopback dashboard and open **Live Execution Test**. Enter one current TOTP for **Sign in to Kotak**. The backend reads the existing local application credentials and MPIN from `.env`, verifies the registered IPv4, and uses one in-memory broker session for reads. **Refresh broker data** reads funds, order and trade books, positions, and holdings with the same session. The dashboard shows the last successful API request and a broker-token expiry when available. Reconnect with a fresh TOTP after expiry or backend restart. Logging and frontend responses omit session credentials.

The live-test budget is stored by India trading date in the execution journal. A new allocation must cover committed capital and its unused portion must be supported by fresh cash excluding collateral. Pending buy commitments reserve capital. A confirmed buy tracks fill cost until a confirmed sell closes it. The actual broker fees come from the contract note. For the supervised sell, disconnect the dashboard broker session before using the existing manual terminal workflow. There is no dashboard order submission route.

In **Paper Session Setup**, save the virtual starting balance, times, and watchlist. Use **Start Paper Session**, **Pause New Entries**, and **Stop Session** from the website. Settings are saved in SQLite and the local backend owns the watcher and quote worker. Synthetic quotes require no sign-in. For external paper quotes the quote worker reads NSE Cash depth from the authenticated Kotak session. Loss of that session publishes a disconnected marker until you reconnect. Closing the browser leaves the backend running. Restarting the backend preserves settings and reports but stops workers and requires a fresh broker sign-in.

## Emergency stop and manual recovery

- Latch **Emergency Stop** in the dashboard or run `live_test.py --mode LIVE_TEST halt`. This blocks new placements and modifications. An order already sent can still fill. The stop stays latched for this journal.
- Open Kotak Neo and inspect order book, trade book, history, positions and holdings. For a reconciled open order, the dashboard can flag cancellation. The armed terminal `cancel --order-id <id>` requires a separate confirmation. If the terminal path is unavailable, use Kotak Neo or contact Kotak. Verify the resulting order status and fills.
- If placement or amendment times out, retain the journal and use the saved tag, known broker ID and Kotak records. Never retry an ambiguous submission or delete the journal to bypass the guard. The tag is for correlation, not a broker-enforced idempotency key. An acknowledgement of cancellation does not undo a fill.
- If a position remains, verify its actual quantity and delivery eligibility in Kotak Neo before manually closing it through Kotak or with broker support. Check both trade book and contract note afterward. A broker outage, expired session or loss of the whitelisted IP may require broker-assisted recovery.
