# India Night Trader — paper prototype

A small, runnable first step toward managing Indian-market activity during US nighttime. It evaluates explicit buy, stop and target rules, simulates fills and costs, persists decisions across restarts, and creates a morning report.

**This version cannot place real trades.** It has no broker connector, API keys, network access, or live-trading switch. The included prices and symbols are synthetic. It is an execution simulator, not a validated investment strategy. The sample rupee amounts are demonstration settings, not recommendations for your capital.

## Try it

Requires Python 3.10 or newer. There are no third-party Python packages to install.

1. Extract this folder.
2. Open a terminal in this folder.
3. Run:

```sh
python night_trader.py replay --input data/demo_quotes.jsonl --output output
```

On a system where Python is called `python3` or `py`, use that command instead.

4. Open `output/report.html` in your browser. The report includes a timezone selector, a paper-trade journal, open positions, a value chart and blocked-action logs. A generated example is included in `example_report.html`.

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
