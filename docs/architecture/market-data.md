# Read-only market data

A separate Python adapter will publish snapshots to the existing paper engine. The engine consumes them with `watch`, writes SQLite, and generates the report that FastAPI serves. The dashboard shows the external data label and simulated fills.

| Step | Deliverable | Done when |
|---|---|---|
| 1. Complete | Offline quote adapter | Mock feed messages map configured instrument IDs to symbols. A complete snapshot includes best bid, ask, both sizes, and source timestamps with offsets. Write it atomically. |
| 2. Complete | Verify feed interruptions | Missing symbols, invalid or stale quotes, and repeated timestamps do not cause simulated fills. After disconnect, require fresh quotes for every configured symbol before publishing again. |
| 3. Complete | Verify Kotak market data | Confirm account and market-data API eligibility with Kotak and verify that the supported feed provides the required fields. Confirm whether the timestamp describes the bid/ask update or only the last trade. Use a quote-only credential if available. Keep credentials out of Git and logs. |
| 4. In progress | Run a connected paper session | Subscribe to a small watchlist, verify timestamps and prices, and compare the morning report with the captured session log. |

Preserve exchange timestamps when assembling snapshots. Use unique snapshot IDs, label the separate paper configuration as external, and retain the India-time session rules. The adapter subscribes to market data only. Real-money trading stays disabled.

Kotak documents its Srishti WebSocket and a Python SDK with touchline and depth support. Verify the exact field mapping before connecting. [Kotak market-feed guide](https://www.kotakneo.com/bulletins/trade-api-market-feed-migration-15-september-2026/)

Run the offline adapter with `python quote_adapter.py --instruments instruments.json --input quotes.json --output output/latest_quotes.json`.
The instrument file is a JSON object such as `{"101":"DEMO_A"}`. The quote file
is a JSON array of objects with `instrument_id` (a string), `timestamp` (with an
offset), `bid`, `ask`, `bid_size`, and `ask_size`. Configure every symbol the
engine watches. The engine checks quote freshness when it reads the snapshot.

Publish `python quote_adapter.py --disconnect --output output/latest_quotes.json`
when the mock feed drops. Each invocation starts with a new batch. Supply all
configured instruments after reconnect. The adapter preserves `received_at`
when provided and defaults it to batch receipt time for offline fixtures.
The engine keeps the last accepted snapshot and records feed transitions in
the report events. Existing positions stay open until a valid quote allows an exit.

### Kotak field mapping to verify

Use the Python SDK's depth subscription for the first connected test. Its
`SFeedScrip` message exposes bid and ask rows and documents `last_update_time`
separately from `last_trade_time`. Use `last_update_time` as the candidate
source time and record local receipt time separately. The SDK uses zero for
an instrument without an update. Treat that as missing.

Before paper fills, capture a read-only sample and verify the timestamp's units,
exchange-time conversion, and behavior when the best bid, ask, or size changes
without a trade. Confirm the top price and quantity on each side against the
feed. [Kotak Python WebSocket guide](https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/guides/websocket.md#message-types)

### Local quote check

For the optional WebSocket check, register TOTP in Kotak and run during the Indian market session:

```powershell
& ./.venv/Scripts/python.exe -m pip install -r requirements-kotak.txt
& ./.venv/Scripts/python.exe kotak_quote_check.py --stream
```

Set NEO_CONSUMER_KEY, NEO_MOBILE_NUMBER, NEO_UCC, and NEO_MPIN in the local .env or enter missing values at masked prompts. Always enter the current authenticator code at its prompt. Kotak's standard API login
creates a trading-capable session. This command uses it solely to subscribe to
market depth and prints up to ten distinct depth samples. It does not write an
engine snapshot or submit orders.

The quote checker defaults to Kotak's REST Quotes API. Run
`python kotak_quote_check.py` and enter only the replacement API token locally.
The `--stream` option selects the WebSocket test and requires TOTP and MPIN.
[Official REST Quotes docs](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/quotes.md)

To reuse the token locally, set `NEO_CONSUMER_KEY=` in the Git-ignored root
`.env` file. Paste the replacement token after the equals sign, without quotes.
If the key is blank, the checker uses the masked token prompt.

The checker writes timestamps, stages, and sanitized results to
`output/kotak_quote_check.log`. It prints this path on failure.

### Connected checks

On December 3, 2026, the market-data WebSocket authenticated but returned no
usable depth before the after-hours snapshot timed out. The authenticated
holdings request succeeded, which verifies portfolio read access. REST Quotes rejected the token. Market-depth
delivery and source timestamp behavior still need an in-session check.

Run `python kotak_quote_check.py --snapshot` during Indian market hours to verify a usable depth quote and its timestamp.

Run `python kotak_quote_check.py --holdings` for a read-only portfolio check.
The checker prints symbols and quantities in the terminal. The log records
request status without portfolio contents.

### Offline work before the market-hours check

The incremental batch publisher now accepts one normalized quote at a time.
It publishes when every configured symbol has a fresh, newer quote and
clears pending quotes when a disconnect is reported. The mock tests cover
stale cached quotes, repeated updates, and reconnects.

The publisher is ready for a feed client to call. The Kotak message mapping,
live reconnect hooks, and a connected overnight paper run remain pending.

### In-session depth verified

On December 3, 2026 at 10:54 p.m. New York time (December 4 in India),
the WebSocket authenticated and the depth stream completed. The checker
observed the quote update time advance with a bid/ask depth change while the
last trade time stayed fixed. The next step is wiring the stream into the paper
adapter and checking timestamp conversion before permitting simulated fills.

### Connect depth to the paper engine

Use an external paper config and a JSON object mapping each NSE cash instrument
token to its matching watchlist symbol. Start the feed and the existing paper
watcher in separate terminals using the same snapshot path:

```powershell
python kotak_quote_check.py --paper-feed --config paper.json --instruments instruments.json --output output/latest.json --feed-seconds 120
python night_trader.py watch --config paper.json --input output/latest.json --output output/connected-paper
```

The feed prompts for TOTP and publishes only complete fresh watchlists. It
marks the file disconnected when it closes. Restart the feed with a fresh
login after a disconnect. The first connected smoke test uses the previously
verified instrument and pauses entries while checking timestamp conversion.

The December 3 New York time smoke test passed around 11:01 p.m. One configured
NSE instrument delivered live depth to the paper watcher. The engine accepted
source and receipt timestamps and recorded the disconnect after the two-minute
feed closed. Entries were paused, with zero fills and zero open positions.
A longer live-data paper session with the user's rules is still pending.

### First overnight session with live quotes

The December 4 India session produced three simulated buys and three stop
exits across TRIDENT, YESBANK, and HCC. All positions closed. Ending paper
equity was INR 198.83 from INR 200.00, a loss of INR 1.17 including INR 0.28
in modeled fees.

The feed stopped at approximately 12:16 a.m. New York time after a
PermissionError. The watcher recorded the disconnect and wrote the final
report. Full-session feed coverage remains unverified. The error log did not
identify the failing file operation.

A Windows test reproduced the same error class when replacing a snapshot
while a reader held it open. The original failure did not identify its
operation, so this establishes a plausible cause. Atomic writes now retry
brief Windows sharing or access errors. Tests verify recovery after the lock
is released and preservation of the last snapshot if the lock persists.
Full-session live coverage still needs a rerun.

The follow-up file audit covered snapshot reads and dashboard reports. Windows
snapshot reads now retry brief sharing failures. The watcher keeps processing
if an intermediate report cannot be written, and the API returns HTTP 503
when a report is locked. A persistent final report failure is still reported
as a failed export. Use a separate output directory and snapshot file for
each independent paper session.

The watcher now records whether it reached the configured close with recent
quotes for every watchlist symbol. A run that stops early, accepts no usable
quotes, or has a stale final quote set is reported as incomplete. The outcome
appears in the run log, saved HTML report, and dashboard. A complete outcome
checks coverage at the close. Earlier interruptions still appear in feed history.
