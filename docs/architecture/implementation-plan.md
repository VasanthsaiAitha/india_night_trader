# Implementation Plan: Market-Driven Stock Discovery & Technical Analysis

This plan replaces the arbitrary instrument-token ordering with market-driven stock ranking,
adds technical indicators, screening, shortlisting, a "Why this stock?" dashboard section,
an extensible strategy interface, replay/backtesting, and holdout protection.

Branch: `12/18_brach-for-additional-work-` (NOT main). No real orders. LIVE_AUTO disabled.
PAPER default.

## Phase 1 — COMPLETE: Historical Market Data Infrastructure

**Files:** `market_data_cache.py`, `tests/test_market_data_cache.py`

Implemented:
- Persistent SQLite OHLCV cache at `output/market-data/historical_cache.sqlite3`
- Pluggable `HistoricalSource`: `KotakHistoricalSource` (authenticated, operator-supplied fetch callable — never holds the Kotak SDK), `NseHistoricalSource` (best-effort free NSE endpoint, records failures instead of fabricating)
- Incremental daily updates: only missing trading dates are fetched; idempotent upserts
- Validation: missing, duplicate, invalid OHLC, negative volume, future candles rejected
- Indicators: average volume, ATR (Wilder), volatility (std dev of returns), RSI, EMA, VWAP, opening-range (high/low/midpoint/width)
- Coverage tracking across the eligible NSE universe (`universe_coverage`)
- Rate limiter with Retry-After support per source
- Look-ahead bias prevention: `load_candles` bounded by `to_date`; indicators never read ahead
- 33 backend tests, all passing

**Not modified:** `live_execution.py`, `kotak_live.py`, `dashboard_orders.py`, `accounting.py` — live execution workflow preserved.

## Phase 2 — Market-Driven Stock Ranking & Screening

**Goal:** Replace arbitrary instrument-token ordering with market-driven ranking.

Design decisions (from analysis):
- Reuse `discovery.master()` for the eligible NSE universe (cached under `output/discovery/<date>.json`)
- New module: `market_ranking.py` — ranks instruments by a configurable composite score
- Ranking factors: liquidity (avg volume, relative volume), volatility (ATR%, range), data quality (coverage completeness), price/budget fit, spread/friction
- Each stock gets: ranking score, indicator values, rejection reason (if screened out)
- Screening gates: budget, liquidity, volatility, data quality — all configurable
- Shortlist: configurable 50-100 stocks
- Output: ranked list + per-stock score + indicators + rejection reasons, persisted as JSON

Files to create:
- `market_ranking.py` — ranking engine, screener, shortlist builder
- `tests/test_market_ranking.py` — unit tests

No changes to `live_execution.py` or order placement.

## Phase 3 — Technical Indicators on the Cache (already largely done)

RSI, EMA, VWAP, ATR, average volume, relative volume, opening-range are all in `market_data_cache.py`.
These feed Phase 2 ranking and Phase 4 strategy interface.

## Phase 4 — Extensible Strategy Interface

**Goal:** Interface for future opening-range, momentum and VWAP strategies.

Design:
- New module: `strategy.py` — abstract `Strategy` base class
  - `indicators(candles) -> dict` — compute indicator values
  - `signal(candles, indicators) -> "BUY"/"SELL"/"HOLD"` — generate signal
  - `entry_stop_target(candles, indicators) -> dict` — proposed entry/stop/target
  - `name`, `description`, `min_candles` metadata
- Concrete strategies:
  - `OpeningRangeStrategy` — first-N-minutes range breakout (reuses existing opening_range.py logic)
  - `MomentumStrategy` — EMA/RSI-based momentum
  - `VWAPStrategy` — VWAP reversion/trend
- Each strategy is pure (no order placement), returns a signal proposal only
- No look-ahead: only candles up to and including the current bar

Files to create:
- `strategy.py` — strategy interface + concrete implementations
- `tests/test_strategy.py`

## Phase 5 — Historical Replay & Backtesting

**Goal:** Backtest strategies on cached historical data with transaction charges and slippage.

Design:
- New module: `backtest.py` — replay engine
  - Replays day-by-day over the cached universe
  - For each day, applies strategy signals, simulates fills with slippage
  - Applies NSE transaction charges via `accounting.estimate_charges` (MIS/CNC)
  - Tracks equity curve, drawdown, win rate, avg R
- Holdout protection: a configurable holdout window (e.g., Dec 4 onward) is NEVER used for tuning
  - Baseline/validation on pre-holdout data
  - Holdout reserved for untouched evaluation
- No look-ahead: signals at bar t use only candles <= t

Files to create:
- `backtest.py`
- `tests/test_backtest.py`

## Phase 6 — Dashboard "Why this stock?" Section

**Goal:** Add a "Why this stock?" section to the dashboard showing ranking score, indicators, rejection reasons.

Design:
- Read the shortlist JSON produced by Phase 2
- New dashboard endpoint(s) to serve per-stock explanation
- React component displaying score breakdown + indicator values + rejection reason

Files:
- `dashboard/src/WhyThisStock.tsx` (or add to existing Discovery panel)
- `report_api.py` endpoint additions (if needed)
- `dashboard_backend.py` additions

No order placement. Read-only.

## Phase 7 — Documentation & Handoff Updates

Update:
- `docs/AI_HANDOFF.md` — add discovery/ranking/strategy/backtest sections
- `docs/PROJECT_STATUS.md` — add discovery rows
- `docs/ROADMAP.md` — mark discovery milestone
- `docs/CHANGELOG.md` — Phase entries
- `docs/README.md` — index additions if needed
- `AGENTS.md` — safeguards already present; no weakening

## Safeguards (never weaken)

- PAPER default; LIVE_AUTO disabled
- No real orders; no bypass of funding safeguards
- Do not modify `live_execution.py`, `kotak_live.py` unnecessarily
- Preserve Sunday's supervised MIS testing workflow
- No paid APIs, no live-news dependencies, no Ollama
- Holdout data preserved and untouched
- Look-ahead bias prevented

## Testing

- Backend: `python -m unittest discover -s tests`
- Browser: `npx playwright test` from `dashboard/` (unchanged specs)
- All tests must pass before considering a phase complete

## Definition of done (per AGENTS.md)

Documentation must reflect actual implementation and verified test results. Distinguish planned from implemented. Never document unverified functionality as completed.
