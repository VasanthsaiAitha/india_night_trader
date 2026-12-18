# Reuse and integration assessment: day-trader-skill (MIT)

Source: https://github.com/Jakeschincariol/day-trader-skill (MIT, Copyright 2026 Jake Schincariol).
Assessed against India Night Trader's Phase 1 goal: market-driven stock discovery and technical analysis for NSE equities, INR, IST, Indian trading sessions.

## 1. What the external repo contains

Plain standard-library Python (no pip dependencies), each skill is `SKILL.md` + one `.py` file that also runs standalone via argparse. The seven modules relevant to this task:

| Module | Job | Relevant functions |
|---|---|---|
| `trader-scanner/scan.py` | Chart scanner: universe from Nasdaq Trader lists, daily setups from closes, opening-range breakouts on 5-min bars | `rsi`, `find_setups`, `scan_daily`, `session_bars`, `usable`, `orb_candidate`, `orb_hit`, `scan_orb`, `parse_symdir`, `build_universe` |
| `trader-entry/entry.py` | Entry timer: bar-by-bar trigger detection, `orb` and `level` setups | `evaluate`, `entry_doc`, `describe`, `watch_loop`, `SimClock` |
| `trader-exit/exit.py` | Exit planner: stop (or-mid, or-low, price, pct, atr) and target (1R/2R/price) | `compute`, `atr_of`, `session_bars`, `plan`, `resolve_flat_by` |
| `trader-timemachine/timemachine.py` | Time machine: Monte Carlo replay (10,000 runs) + history replay on past sessions | `build_pool`, `simulate`, `history_replay`, `verdict`, `lean`, `time_machine` |
| `trader-risk/check.py` | Pre-trade risk check: PASS/BLOCK per order against limits | `check`, `window_check`, `day_trades`, `account`, `fingerprint` |
| `trader-budget/size.py` | Position sizing: max loss / position cap / max order / cash, bracket order | `size_trade`, `bracket_order`, `share_for`, `round_cent` |
| `trader-alerts/alerts.py` | Price alerts + NYSE clock: above/below/pct/time/opening_bell | `evaluate`, `market_status`, `rules_from_plan`, `get_quotes` |

Data flow in the original: `scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker`.

## 2. US-market-specific assumptions (must be adapted)

Every module hard-codes US market structure:

| Assumption | External value | India Night Trader value |
|---|---|---|
| Session | NYSE 09:30–16:00 ET | NSE 09:15–15:30 IST |
| Time zone | US Eastern (DST -4/-5) | IST UTC+5:30, no DST |
| Calendar | NYSE holidays 2026/2027 | NSE calendar (`NSE_CALENDAR` in `live_execution.py`) |
| Symbols | US tickers 1–5 letters, `.` class suffix | NSE `SYMBOL-EQ`, numeric instrument token |
| Currency | USD, cents | INR, paise (already used by `night_trader.py`) |
| Bars | 5-minute (Yahoo), daily spark | 1-minute / 5-minute NSE candles from our cache |
| Data source | Yahoo Finance (query2/query1) | Kotak authenticated history + our historical market data cache (`market_data_cache.py`); NSE best-effort only |
| Broker | Alpaca `place_stock_order` | Existing Kotak execution engine (`live_execution.py`, `kotak_live.py`) — preserved, never called by these modules |
| PDT rule | 3 day trades / 5 business days | Not applicable to NSE; dropped |
| Prices | floats, `$`, cents | `paise` integers |
| Order shape | Alpaca bracket (`order_class: bracket`) | Kotak `place_order` (single leg); these modules only *propose* orders, never place them |

## 3. Reusable functions (US logic, market-agnostic math)

These survive adaptation with only market constants swapped:

- Time helpers (`to_eastern`, `trading_day`, `session`, `parse_now`) → IST + NSE calendar
- Wilder's RSI / ATR (`rsi`, `atr_of`) → pure math, reusable as-is
- Daily setups from closes (`find_setups`, `breakout_20d`, `bull_flag`, `reclaim_ma20`, `oversold`, `oversold_bounce`) → reusable
- Opening range: `session_bars`, `usable`, `orb_candidate`, `orb_hit` → reusable with IST session
- Entry evaluation (`evaluate`) → reusable, statuses `triggered`/`waiting`/`expired`/`no-data`
- Stop/target computation (`compute`, `resolve_flat_by`) → reusable, `or_mid`/`or_low`/`pct`/`atr` stops
- Monte Carlo pool + replay (`build_pool`, `simulate`) → reusable; seed 19 for repeatability
- History replay (`history_replay`) → reusable; re-runs the rule on every past full session
- Risk check engine (`check`, `window_check`, `day_trades`) → reusable; limits in INR, PDT dropped
- Position sizing (`size_trade`, `bracket_order`) → reusable; paise, budget in INR
- Alert evaluation (`evaluate`, `market_status`) → reusable; IST times

## 4. Market data replacement (requirement 4)

The external modules read Yahoo Finance. That dependency is **replaced** with:

1. **`market_data_cache.py`** (this repo, Phase 1) — persistent SQLite OHLCV cache, pluggable `HistoricalSource`:
   - `KotakHistoricalSource` — authenticated Kotak history (no SDK held by the cache; operator-supplied fetch callable)
   - `NseHistoricalSource` — best-effort NSE public endpoint (observed to return a bot-challenge HTML page to scripted clients; records failures, never fabricates)
   - Operator-supplied CSV source for offline/replay use
2. Rate limits respected per source; missing/duplicate/invalid candles validated; future candles never stored.

The trader modules read from the cache (or an offline fixtures directory) — never from Yahoo. No news dependency (SEC EDGAR, House Clerk, `trader-news`, `trader-analyst`, `trader-pelosi` are **not** ported; requirement 6).

## 5. What is preserved, untouched

- The existing Kotak order execution engine (`live_execution.py`, `kotak_live.py`, `dashboard_orders.py`, `accounting.py`, `kotak_session.py`) is **not modified**. The trader modules only propose orders (JSON); they never call `place`, `modify`, or `cancel`.
- `PAPER` remains the default; `LIVE_AUTO` remains disabled; no real orders are submitted.
- Sunday's supervised MIS testing workflow and all existing MIS safeguards (`require_mis_current`-style date scoping, RMS preflight, verified cash) are preserved.

## 6. Integration points with this repo

| External file | India Night Trader mapping |
|---|---|
| `trader/universe.txt` | `output/discovery/<date>.json` (existing discovery master cache) |
| `trader/watchlist.json` | new `output/trader/watchlist.json` (scanner output) |
| `trader/entry.json` | new `output/trader/entry.json` |
| `trader/plan.json` | new `output/trader/plan.json` |
| `trader/orders.json` | new `output/trader/orders.json` (proposed only; risk-checked, never placed by these modules) |
| `trader/timemachine.json` | new `output/trader/timemachine.json` |
| `trader/prices.json` | alerts quote cache (optional) |
| `trader/config.json` | new `output/trader/config.json` (INR limits, IST session) |
| `trader/state/` | risk verdicts + alert state under `output/trader/state/` |

## 7. MIT license attribution (requirement 7)

The adapted modules are derivative works of the MIT-licensed `day-trader-skill`. Each adapted Python module carries:

- the MIT license header (Copyright 2026 Jake Schincariol)
- a note that it was adapted for NSE equities / INR / IST by India Night Trader
- the original MIT license text preserved in `docs/architecture/reuse-assessment.md` and referenced from each module

## 8. Comparison to the existing opening-range breakout

The existing implementation (`opening_range.py`, `historical_opening_range.py`) is a 15-minute opening-range breakout on **1-minute** candles, replayed through `PaperEngine`, with a fixed 20-session baseline (Sep 22 – Dec 2, 2026) and holdout from Dec 4, 2026. Baseline: 12 closed simulated trades, net −₹7.51 after modeled costs, ₹15.18 max drawdown.

The adapted scanner/entry/exit/timemachine is the same **opening-range breakout** idea (range = first N minutes, first completed close above range high = entry), expressed as reusable pure functions, with:
- configurable range minutes, IST session, NSE calendar
- stop = or-mid / or-low / pct / atr; target = 1R / 2R / price
- Monte Carlo replays + history replay on past full sessions (analogous to `historical_opening_range.py` but distribution-based)
- It is **compared against**, not a replacement for, the existing replay until validated on Indian data with realistic charges and untouched holdout sessions (requirement 9/10).

## 9. Look-ahead bias and holdout (requirement 10)

- All indicator/replay functions consume candles only up to and including the requested date/bar; nothing fabricates future candles (`market_data_cache.load_candles` is bounded by `to_date`).
- Holdout sessions (per the existing strategy-validation split, Dec 4 onward) are never used to tune thresholds; they are reserved for untouched evaluation.
- Coverage excludes sessions with missing/invalid candles rather than silently interpolating (consistent with the existing coverage audit).

## 10. Implementation plan (incremental)

1. `market_data_cache.py` (Phase 1, already written): fix test bugs, run backend tests.
2. `trader/nse_market.py`: shared IST/NSE time, calendar, session, paise helpers (adapted from the four duplicated `eastern_offset` blocks).
3. `trader/scanner.py`: NSE universe from discovery master + opening-range scan (adapted `scan_orb`/`orb_hit`).
4. `trader/entry.py`: bar-by-bar entry evaluation (adapted `evaluate`).
5. `trader/exit.py`: stop/target plan (adapted `compute`/`atr_of`).
6. `trader/timemachine.py`: Monte Carlo + history replay (adapted `simulate`/`history_replay`).
7. `trader/risk.py`: PASS/BLOCK pre-trade check (adapted `check`, INR, PDT dropped).
8. `trader/budget.py`: position sizing + proposed bracket order (adapted `size_trade`, Kotak order shape, never places).
9. `trader/alerts.py`: price alerts + IST clock (adapted `evaluate`/`market_status`).
10. Tests for each module + backend regression; browser tests unchanged.
11. Update docs, `AI_HANDOFF.md`, `PROJECT_STATUS.md`, `ROADMAP.md`, `CHANGELOG.md`.
