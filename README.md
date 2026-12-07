# India Night Trader — paper prototype

## Project goal

India Night Trader should monitor the Indian market while you sleep in the US, act on your rules, and give you a morning report.

For the first usable version, acting on your rules means using real Kotak quotes to simulate entries and exits within your watchlist and risk limits, pausing simulated fills when the feed is unusable, and recording fills, open positions, P&L, and feed interruptions for review. The paper engine runs with the browser closed. Real-money trading stays disabled.

The overnight workflow has been verified with synthetic quotes. Kotak portfolio access and WebSocket authentication have been verified separately. See the [roadmap](docs/architecture/roadmap.md) and [progress tracker](docs/architecture/progress.md) for the remaining work.

## Try it

Requires Python 3.10 or newer. There are no third-party Python packages to install.

1. Extract this folder.
2. Open a terminal in this folder.
3. Run:

```sh
python night_trader.py replay --input data/demo_quotes.jsonl --output output
```

On a system where Python is called `python3` or `py`, use that command instead.

4. Open `output/report.html` in your browser. The report includes a timezone selector, a paper-trade journal, open positions, a value chart and blocked-action logs.

Running the replay a second time with the same output directory does not buy the same shares again: snapshot IDs and state persist in SQLite. If you change the configuration, choose a new output directory so experiments cannot silently reset or mix their limits.

## What is implemented

- INR accounting in integer paise; explicit India-time session dates.
- Buy only within the configured limit after modeled adverse slippage.
- Position sizing by available cash, position notional, planned stop risk, and displayed quote size.
- A conservative daily planned-risk budget. Each entry consumes its planned risk for the whole day, even if it later profits.
- A separate daily loss threshold, based on estimated liquidation value, that latches for the rest of the configured date.
- Stop and target exits, a scheduled paper-session exit, and partial exits when supplied bid size is small.
- Validation of quote freshness, timestamp ordering, snapshot IDs, complete watchlist data and bid/ask prices.
- Persistent event/fill logs and atomic state updates. Duplicate IDs and reused quote timestamps cannot create repeated fills.
- A `PAUSE_ENTRIES` file pauses new entries while exit rules continue to be evaluated.
- Reports visibly retain unclosed positions. They never assume an exit happened when data was missing.

## How the demonstration behaves

`DEMO_A` and `DEMO_B` are fictional symbols. The input includes an out-of-session snapshot, two entries, a stale-data rejection, a partial target exit, and a gap through a stop. A gap can lose more than the configured planned risk; that is deliberate. Sample profits or losses do not establish a strategy's quality.

The report shows Philadelphia/New York time by default using the browser's timezone database. The engine always uses India time (UTC+05:30), so US daylight-saving changes do not move its Indian schedule.

## Change the sample rules

Copy `config.example.json` to a new file. Edit `starting_cash_inr`, `max_position_inr`, `risk_per_entry_inr`, `daily_loss_inr` and the watchlist's `buy_limit`, `stop` and `target`. Require `0 < stop < buy_limit < target`. Keep `mode` as `paper`; other modes are rejected.

The only included session date is **2026-12-02**, for a reproducible demo. Its 09:15–15:15 window is a chosen simulation window, not a claim that all NSE securities close at 15:15. The 15:10 paper exit leaves time for subsequent snapshots. Add only dates/times you have checked against the official exchange calendar and the relevant instrument's trading session. Unknown dates are blocked. Do not treat Monday–Friday alone as an Indian exchange calendar.

Fees default to 10 basis points of each fill and slippage to 5 basis points, solely to demonstrate nonzero costs. Replace the model before using its results for decisions: actual brokerage, STT, GST, exchange charges, stamp duty, DP fees and income taxes are not calculated here.

## Use a continuously updated file for paper simulation

An external price-data process can atomically replace a JSON file with the latest complete watchlist snapshot. This project does **not** supply that price-data process or fetch live Kotak quotes.

```json
{
  "id": "unique-feed-snapshot-id",
  "observed_at": "2026-12-02T09:20:00+05:30",
  "quotes": [
    {
      "symbol": "DEMO_A",
      "timestamp": "2026-12-02T09:20:00+05:30",
      "bid": 99.70,
      "ask": 99.80,
      "bid_size": 100,
      "ask_size": 100
    }
  ]
}
```

Include one fresh quote for **every** configured symbol. All timestamps must include an offset. Use source timestamps; never refresh a stale market quote's timestamp merely because you read it again. Use a new ID and strictly newer quote timestamps for each accepted update. Sizes are integer shares in this prototype, not derivative lots.

```sh
python night_trader.py watch --config my-paper-config.json --input latest_quotes.json --output paper_session --duration-seconds 36000
```

The program waits for the explicitly configured session on the current Indian date, polls the file, evaluates paper trades, writes reports, and stops at the configured close or duration limit. It does not run itself on subsequent days. The computer must stay awake. Reload the HTML file to see newly saved reports. Only one watch process should own a given output directory.

To pause new entries, create an empty file named `PAUSE_ENTRIES` in this project folder. Delete it to resume. This does not cancel or close positions. Ctrl+C stops the process and writes a final report. If the feed fails or data is incomplete, no simulated fills occur; an open position remains open.

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests cover restart deduplication, stale/future/naive timestamps, missing data, wide spreads, configuration changes, price limits, partial fills, zero liquidity, gap losses, daily loss latching, pause behavior and safe report rendering.

Install `requirements.txt` to include the backend HTTP test. It starts FastAPI
on a temporary local port, runs the bundled paper replay, and checks report
availability, lock recovery, and read-only behavior.

## Limits of this version

It does not scan the entire exchange, interpret news, track IPO/bonus dates, send notifications, authenticate to Kotak, or submit/modify/cancel live orders. It does not model exchange queue position, circuit limits, market impact or actual settlement. Simulated top-of-book fills are optimistic about queue availability even with slippage and size caps. A feed outage prevents simulated exits too. Account value may use the last accepted, now-stale quote; inspect feed health and timestamps.

No strategy performance claim has been made or tested. Historical backtests with out-of-sample evaluation and forward paper testing remain necessary before any live deployment.

## Before a broker-connected version

1. Confirm the correct FEMA/account classification with Kotak and the linked bank. A resident account label does not by itself establish continued resident eligibility while living abroad. NSE states that NRI cash-equity investors must take/give delivery and cannot do intraday cash-equity trading.
2. Confirm which Neo API features your specific account can use, permitted products, authentication/session requirements, and authorization for selling holdings.
3. Add a read-only quote adapter using Kotak's official SDK. Validate instrument tokens and exchange timestamps, then run forward paper sessions.
4. Define the actual intended capital, maximum acceptable loss, watchlist and holding period. Replace demonstration settings and the simplified cost model.
5. A separately reviewed execution service would need broker order-state reconciliation, idempotency, partial-fill handling, monitoring and recovery. Prompt text and an AI response are not sufficient order controls.

Kotak's published rules require a whitelisted static IP for order APIs and a session created from that same IP. Do not store broker credentials in this project, a chat, or a report.

## Sources reviewed on December 2, 2026

- Original research project: https://github.com/jakeschincariol/day-trader-skill — this prototype is original code; it does not install or copy that project's skills.
- Kotak official SDK: https://github.com/Kotak-Neo/kotak-neo-python
- Kotak static-IP requirements: https://www.kotakneo.com/platform/kotak-neo-trade-api/static-ip-details/
- NSE NRI FAQ, particularly questions 24 and 34: https://www.nseindia.in/static/trade/members-faqs-nri-trading-account
- RBI Master Direction — Deposits and Accounts, Part II paragraph 6.10: https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=10198

RBI's cited paragraph concerns resident bank accounts becoming NRO accounts when residential status changes. NSE's FAQ separately addresses the trading-account category. Ask the broker/bank to assess your particular situation.

## Serve the paper report locally

Run the replay above to create `output/report.json`, then start the API:

```sh
python -m pip install -r requirements.txt
python -m uvicorn report_api:app --host 127.0.0.1 --port 8000
```

Open [the paper report endpoint](http://127.0.0.1:8000/api/report).
It returns HTTP 503 until the first report exists. If the engine uses a
different output directory, set `NIGHT_TRADER_REPORT` to that directory's
`report.json` before starting the API.

## Open the React dashboard

With the paper API running on port 8000, open a second terminal:

```sh
cd dashboard
npm ci
npm run dev
```

Open the local URL Vite prints. The dashboard refreshes every five seconds and shows the last accepted snapshot in New York time.

## Run a synthetic overnight session

On an awake host, run the command below with the intended session date in India:

```sh
python overnight_demo.py YYYY-MM-DD
```

The runner uses the bundled synthetic quotes at their scheduled India times and
writes the report to `output/overnight-YYYY-MM-DD/report.html`. Redirect standard
output to a log file if running in the background. Use a fresh run directory for
each attempt.

If the host wakes too late to process a scheduled snapshot, the runner records
it in the report and log, marks the session incomplete, and exits with status 1.

### Set up a paper session in the dashboard

Open **Paper Session Setup** to enter an India session date, session times, risk
limits, and watchlist prices. Choose the quote source and download the JSON
config. Pass its path to the engine with `--config` and use a fresh output
directory for the new session.

The settings form exports a config for one session date. Start the session from
the terminal with the matching quote input.

### Browser end-to-end test

With the Python API dependencies installed, run from the dashboard directory:

```sh
npm ci
npx playwright install chromium
npm run test:e2e
```

On Windows, set `$env:PLAYWRIGHT_CHANNEL='msedge'` before running the test to
use an existing Edge install. The test starts isolated FastAPI and Vite
servers, runs the synthetic Python replay, and checks the dashboard through
the real API, including report availability and recovery. Set `E2E_PYTHON`
if you use a Python executable outside the project's `.venv`.

### Enable the local paper watcher controls

Set these three variables before starting one local FastAPI process:

```powershell
$env:NIGHT_TRADER_SESSION_CONFIG = 'C:\path\to\paper-session.json'
$env:NIGHT_TRADER_SESSION_FEED = 'C:\path\to\latest-quotes.json'
$env:NIGHT_TRADER_SESSION_OUTPUT = 'C:\path\to\session-output'
python -m uvicorn report_api:app --host 127.0.0.1 --port 8000
```

The dashboard can start or stop the paper watcher and pause or resume new
entries. Paused sessions still evaluate exits. Stop waits for the watcher to
write its report and leaves any open paper positions visible. Existing
session state remains in SQLite.

Start the quote source separately. Kotak credentials and TOTP stay in the
local terminal. Stopping the paper watcher leaves a separately launched
feed running until its own stop or timeout.

## Replay automatic opening-range rules

```powershell
python opening_range.py --cash 200 --price-cap 25 --output output/opening-range-demo
```

The bundled one-minute candles are synthetic examples labeled TRIDENT, YESBANK,
and HCC. The replay uses the first 15 opening candles to set the range.
Two consecutive closes above the range confirm a breakout. The simulator
considers an entry at the next candle's open, subject to the opening-range
price limit and a strict simulated fill price below the user cap. The
opening-range low is the stop. The target is the entry limit plus twice the
distance from the limit to the stop. The paper engine sizes the position with
its existing cash, risk, fees, and liquidity checks.

The replay evaluates fills and exits at supplied candle opens with a modeled
one-paise spread and 100 displayed shares per side. The sample covers selected
minutes and skips intrabar execution. Review the **Strategy decisions** filter
in the generated HTML report to see why each symbol entered or was skipped.

### Run the fixed 20-session historical study

Save Kotak's one-minute candle arrays as `TRIDENT.json`, `YESBANK.json`, and
`HCC.json` in a local output folder. Pass that folder to the study:

```powershell
python historical_opening_range.py --source output/opening-range-history/raw --output output/opening-range-history/study
```

The study uses the latest 20 sessions through December 3, 2026 with a valid
candle for every watchlist symbol and minute in the configured 09:15–15:15
IST session. It carries the initial ₹200 forward and retains the strict ₹25
entry cap. The report lists omitted dates and marks all fills as estimates.
Reserve December 4 onward for holdout evaluation.

For a data-quality report without replaying trades, pass `--coverage-only`
with the same candle input folder and an output directory. The coverage report
shows the affected symbol, issue category, and exact time or time range in IST.
