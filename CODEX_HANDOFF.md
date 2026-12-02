# India Night Trader — continuation context

Prepared December 2, 2026. Read this and README.md, then inspect the source before making changes. This is a project handoff and conversation summary, not a verbatim transcript.

## What the user wants

The user lives in the United States and has an Indian trading account with Kotak Neo. Indian market hours fall during their nighttime. They want to explore building a system that handles monitoring, news, decisions, orders and reports while they sleep. They shared https://github.com/jakeschincariol/day-trader-skill as inspiration.

The user explicitly said their Kotak account is currently registered as a **regular resident account**. This describes its registration, not a verified conclusion about their current FEMA eligibility. No broker/account access has been provided or used. Intended capital, acceptable losses, actual watchlist and desired holding period are still unknown. The assistant asked how much capital they eventually want the bot to manage; the user has not answered.

User-facing times have been discussed in Philadelphia/New York time. The software should schedule by Indian exchange time and convert only the display for the user's timezone.

The latest conversation:

- User: “what all it can do?”
- Explained the current paper-only capabilities and what remains missing.
- User: “do we have a back end and front end?”
- Explained that Python provides processing logic, HTML/CSS/JavaScript provides a generated report, and SQLite stores state. There is no web API or interactive control dashboard yet.
- User: “let me continue this chat in codex”.

Continue from this state. Do not assume the project is a working live trading system or that the user has chosen a particular web framework.

## Existing files

| File | Purpose |
| --- | --- |
| `night_trader.py` | Standard-library Python engine and replay/watch/report CLI |
| `config.example.json` | Demonstration rules, virtual funds and one explicit session date |
| `report_template.html` | HTML/CSS/JavaScript template for the generated report |
| `data/demo_quotes.jsonl` | Nine synthetic snapshots for fictional DEMO_A/DEMO_B instruments |
| `tests/test_engine.py` | Twenty unit/integration tests |
| `example_report.html` | Self-contained report generated from the synthetic demo |
| `README.md` | Run instructions, feed contract, limitations and sources |
| `VERIFICATION.md` | Checks actually completed and their limits |

No third-party Python dependencies are needed. Python 3.10+ is required; previous checks used Python 3.12.16. The package contains no credentials, brokerage SDK or network client.

## Run the existing prototype

From this folder:

```sh
python -m unittest discover -s tests -v
python night_trader.py replay --input data/demo_quotes.jsonl --output output
```

Use `python3` or `py` if that is the installed Python command. Open `output/report.html` locally to review the generated report.

The CLI also has `watch`, which polls an externally updated JSON snapshot file during an explicitly configured session. No price-data producer is bundled. The computer must remain awake, and no persistent deployment or recurring startup has been configured. The HTML file must be reloaded to display updates.

## Implemented behavior

- Long-only paper trading with integer-paise accounting.
- User-configured buy limits, stops and targets; quantity calculated from virtual cash, position notional, planned risk and supplied quote size.
- Illustrative adverse slippage and fees applied to simulated fills.
- Conservative planned-risk budget and a separate daily loss threshold that latches for that date. Neither represents a guaranteed maximum realized loss.
- Partial simulated exits and scheduled paper-session exits. Unfilled/open positions remain visible.
- Blocks on stale, missing, future, out-of-order and duplicate data; spread check before entry.
- SQLite transactions for atomic updates, restart persistence and snapshot deduplication. Config changes require a fresh experiment directory.
- A `PAUSE_ENTRIES` file pauses entries while allowing exit evaluation.
- Morning report with trade journal, P&L, open positions, feed-health events, a value chart and timezone/event filters.

## Important implementation details

- Example funds and thresholds are **not the user's budget**. The current virtual balance is INR 100,000, position cap INR 10,000, planned entry risk INR 200, daily loss threshold INR 500, and maximum two entries per day. They are demonstration values only.
- The only included session date is **2026-12-02**. Unknown dates are blocked. The example 09:15–15:15 window, 14:45 entry cutoff and 15:10 exit are chosen simulation settings, not a complete exchange calendar or a statement of all NSE market sessions.
- Snapshot/quote timestamps require offsets. India scheduling uses fixed UTC+05:30. The report uses the browser timezone database for America/New_York and Asia/Kolkata.
- `watch` requires all configured symbols to have fresh data. An incomplete feed blocks simulated exits too; do not imply that stops execute during an outage.
- Top-of-book sizes are only a rough fill cap. Exchange queue position, actual settlement, circuits, market impact, and the complete Indian fee/tax schedule are not modeled.
- No background service is currently running. No real orders have been submitted.

## Not built yet

- Web API connecting the engine to a frontend.
- Editable dashboard controls, streaming updates, start/stop buttons, or login.
- Kotak authentication, live market-data adapter or actual holdings synchronization.
- Broker order placement/modification/cancellation, order reconciliation or recovery.
- Exchange-wide scanning, a validated trading strategy, AI research, news/IPO/corporate-action monitoring.
- Notifications, always-on hosting, or recurring scheduling.

## Suggested next development milestone

If the user wants to proceed with the backend/frontend work, turn the existing simulator into a **local paper-trading web app**. Preserve and test the current engine rather than rewrite it unnecessarily. A Python API is a natural fit for the existing code; the frontend framework has not been selected.

Useful dashboard controls: view virtual balance/positions/trades, edit an experiment's watchlist and limits, start a sample replay or a paper session, pause new entries, inspect rejected data and download reports. Distinguish replay time from wall-clock time. Only one process should own a given simulation output directory. Changing settings must not silently reset risk history.

Keep demo data visibly labeled. Collect the user's capital, risk limits and holding period before selecting personalized defaults. A broker read-only data connection can be a later milestone once account eligibility is clarified. Do not describe unimplemented features as complete.

## Broker/account facts previously checked

The following were researched as of December 2, 2026; re-check official sources when implementing account integration:

- Kotak publishes Trade APIs and an official Python SDK.
- Kotak says order APIs require whitelisted static IPs and sessions created from the same IP.
- NSE's NRI FAQ states cash-equity intraday trades are not allowed for NRIs and addresses changing trading-account category when residential status changes.
- RBI's Deposits and Accounts direction separately addresses redesignating resident bank accounts as NRO after a qualifying residential-status change.

Do not determine legal residency just from an account label or physical presence in the US. The user was advised to confirm their classification and API eligibility with Kotak/their linked bank before any live deployment. This does not block independent simulator development.

Official references:

- https://github.com/Kotak-Neo/kotak-neo-python
- https://www.kotakneo.com/platform/kotak-neo-trade-api/static-ip-details/
- https://www.nseindia.in/static/trade/members-faqs-nri-trading-account
- https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=10198

## About the inspiration repository

The referenced day-trader-skill project was reviewed, not installed. Its broker script prepares order tickets rather than sending orders itself, its workflow requires per-order approval, and its calendar/data conventions primarily target US markets. It is not a ready-made unattended Kotak trader. The code in this package is an original prototype, not a fork of that repository.

## Verification already completed

- All 20 Python unit/integration tests passed.
- Synthetic replay produced five simulated fills and zero remaining positions; cash/realized-P&L reconciliation passed.
- JavaScript parsing and a lightweight DOM test checked the report rows, timezone conversion, event filtering and SVG creation.
- Real-browser visual layout was not verified because the previous runtime lacked a working Chromium executable. Verify it in the next environment if available.
- No live-market strategy performance, broker connection, credentials or live execution have been tested.

## Communication preferences

Use simple explanations and distinguish implemented, simulated and planned features. The user asks short, practical questions and benefits from step-by-step guidance. Continue useful independent development without repeatedly asking for permission for reversible work. Do not ask the user to paste account credentials or authentication codes into the conversation.
