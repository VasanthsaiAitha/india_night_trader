# Strategy Integration Plan: Live PAPER Monitoring

**Status:** Phases C, D, E, F and prospective live PAPER validation are implemented. Dashboard automation and mocked tests pass. Historical replay still has the Phase A/B data blockers. A live read-only PAPER validation session ran on December 24, 2026 with real consumer-key market data; per-strategy verification is recorded in [strategy validation](../testing/strategy-validation.md). No real orders. LIVE_AUTO disabled. PAPER default.
**Branch:** `12/18_brach-for-additional-work-` (NOT main).

This plan outlines how to connect the existing market-driven discovery, strategy signals (ORB, Momentum, VWAP), backtesting infrastructure, and budget/risk management into a running PAPER session that can generate entry/exit decisions for supervised review.

## Current State

### What exists and works

| Component | Status | Evidence |
|---|---|---|
| `market_data_cache.py` | Implemented, daily live-verified | 4,120 rows, 40 symbols, daily data through 2026-12-03, 12 broker-confirmed absences |
| `market_ranking.py` | Implemented, mock-tested | Composite scoring (liquidity 0.35, volatility 0.25, data quality 0.20, value 0.20), screening gates, rejection reasons |
| `strategy.py` | Implemented, mock-tested | ORB (09:15–09:29 IST window), Momentum (EMA/RSI), VWAP (session-VWAP reversion); all pure, read-only |
| `backtest.py` | Implemented, mock-tested | Walk-forward replay, next-bar same-session entry, 15:05 IST MIS cutoff, adverse slippage, NSE charges |
| `compare_strategies.py` | Implemented | Runs all three strategies on identical data; comparison artifact exists but shows 0 trades (pre-rework data) |
| `discovery.py` | Implemented | `set_ranking_order()` wires ranking into PAPER scans; open positions preserved |
| Strategy Intelligence endpoint | Implemented | `GET /api/dashboard/strategy-intelligence` serves top-20 candidates with signals, charges, coverage |
| StrategyIntelligence.tsx | Implemented | Dashboard component with candidate table, per-stock signals, charge estimates |
| Historical Data dashboard | Implemented | `HistoricalJob` with daily-only default, gradual expansion 1→40, full-mode with minute reconciliation |
| `paper_strategy_bridge.py` | Implemented, mock-tested; live-exercised | Historical (default) and prospective live signal feeds, risk `DecisionEngine` and `PaperStrategySession` for PAPER-only simulated entries/exits; 47 tests in `tests/test_paper_strategy_bridge.py` |
| `live_market_data.py` | Implemented, mock-tested and read-only live-verified | `KotakReadOnlyMarketData`: consumer-key `historical/details` 1-minute bars and `NeoAPI.quotes` snapshots, default 6.5-second request pacing (mock-tested; the Dec 24 run used earlier 0.75 s pacing and observed HTTP 429/cooldown), identity/staleness/shape validation, no cache writes, no sign-in or order endpoints; 12 mocked tests in `tests/test_live_market_data.py` |
| `paper_strategy_controller.py` | Implemented, mock-/synthetic-tested; live-exercised | Worker-backed `StrategyPaperSessionController` with fresh-quote validation, pause/stop, periodic live rescans, 15:05 IST cutoff exit, report/status provenance and per-strategy verification; 15 controller/API tests in `tests/test_paper_strategy_session.py` |
| Strategy automation dashboard | Implemented, browser-mocked-tested | **Paper Session Setup → Strategy automation** saves optional `strategy` config including `signal_mode` and bounded `live_symbols`, starts the session, and shows live mode/data/quote sources and per-strategy verification. **Session report** shows scans, metrics, provenance, verification, reasons, events and fills. `strategy-session.spec.ts` covers historical and live flows. |

### What's missing or unverified

1. **Cache depth:** Only 40/2,435 symbols have daily data. With the ₹25 max-price gate, only 1 stock shortlisted on the 40-symbol sample. Full-universe ranking needs a large daily backfill (~61 batches at batch 40).
2. **Intraday coverage:** Strategy signals (especially ORB) need complete 1-min sessions. The strict `minute_day_reconciles()` guard currently confirms **zero** no-trade minutes on live data because Kotak's multi-day 1-min responses are slightly inconsistent with daily bars. The current cache has no complete 375-minute session, so a live controller scan logs insufficient coverage/rejections instead of fabricating signals.
3. **Prospective live market-hours strategy run:** a bounded read-only PAPER validation ran on December 24, 2026 using the real consumer-key market-data provider. Its observed signals, simulated fills, rejections and per-strategy verification statuses (including any unverified entry/exit legs) are recorded in [strategy validation](../testing/strategy-validation.md). This is separate from historical replay; it does not unblock historical signal validation.
4. **Real-data historical strategy comparison:** `compared_symbols: 0` on the live full-mode attempt. The only persisted comparison (Dec 18) shows 0 trades for all three strategies. Historical replay still requires a complete reconciled session.
5. **Charge model:** Backtest/comparison and paper strategy charges are modeled estimates, not contract-note verified.

## Integration Plan

### Phase A — Expand Daily Data Coverage (Operational, No Code Changes)

**Goal:** Populate the cache with enough daily data to produce a meaningful shortlist.

- Run `HistoricalJob` daily-only batches through the existing dashboard: 1→5→10→20→40 stocks.
- Expected: ~61 batches at batch 40 to cover all 2,435 instruments (with 429 cooldowns).
- Each batch respects the 180-day daily API limit; date ranges auto-split.
- Monitor cache growth via the dashboard's coverage statistics.
- **Acceptance:** At least 500 symbols with daily data; shortlist produces 10+ candidates.
- **Risk:** Rate limiting (HTTP 429) slows progress; 60-second cooldowns are automatic.
- **No code changes required.** Uses existing `HistoricalJob` and `MarketRanker`.

### Phase B — Resolve Intraday Coverage Guard (Investigation + Possible Fix)

**Goal:** Enable full-mode minute data collection so ORB and VWAP strategies can operate on real sessions.

- **Investigation:** Compare Kotak's multi-day vs single-day 1-min payloads for the same symbol/date. Identify why 3 of 9 sessions fail `minute_day_reconciles()`.
- **Options (operator decision required):**
  1. Keep the strict guard (accept partial coverage, only compare symbols with complete sessions).
  2. Add richer skip-reason diagnostics to identify which rows are skipped and why.
  3. Investigate whether Kotak's daily volume basis differs from summed minute volume (e.g., off-market trades, corporate actions).
  4. Widen the volume tolerance from 1% to 2% (requires operator approval; weakens the guard).
- **Do not weaken the guard without explicit operator approval.**
- **Acceptance:** At least one symbol with a complete 1-min session that passes `minute_day_reconciles()` and produces a non-empty strategy comparison.

### Prospective Live PAPER Validation (Code Change) — **Implemented and Live-Exercised**

**Goal:** Validate strategy monitoring prospectively on real market data while keeping historical replay and the research holdout separate.

**Implemented:**
- `strategy.signal_mode` is explicit: `historical` (default) keeps the dated-master and complete-session requirements; `live` evaluates today's read-only 1-minute bars for the session date. `strategy.live_symbols` optionally restricts live scanning to a validated NSE EQ watchlist of at most 20 unique symbols; an empty watchlist falls back to live current-master ranking.
- `live_market_data.py` supplies `KotakReadOnlyMarketData`. It calls consumer-key read-only `historical/details` (`1min`, single-day `fromdate`/`todate`) and `NeoAPI.quotes`; it never signs in, never calls order endpoints and never writes the historical cache. Bars with missing timestamp offsets, invalid OHLC, duplicate timestamps, wrong trade dates or timestamps outside 09:15–15:30 IST are rejected; malformed or identity-mismatched quotes are rejected. Requests are paced at 6.5 seconds by default to stay below the observed historical endpoint throttle (about 10 requests/minute), and HTTP 429 starts a 60-second cooldown that records explicit rejection reasons instead of retrying rapidly or fabricating data.
- `StrategySignalFeed` accepts a live candle callback and `live_symbols`. In live mode it evaluates today's live minute bars even when the session is partial, records per-candidate provenance (`source`, observed time, `bar_count`, `skipped_rows`, first/last bar timestamps, first/last close, high/low/volume, `cache_written: false`, `holdout_touched: false`) and does not apply today's universe or quotes to historical holdout decisions.
- `StrategyPaperSessionController` constructs or uses the read-only provider in live mode, fetches live quotes only through it (never signed-in `DashboardPaper.broker_quotes`), rescans periodically (`live_scan_seconds`, default 60 seconds; large watchlists may make one paced scan exceed that interval), and still enforces fresh quote validation, risk/budget limits, long-only simulated fills and the 15:05 IST cutoff. Live provider failures or zero observed bars leave the session outcome `incomplete` with explicit reasons.
- The report `strategy` extension and `/api/session` expose `signal_mode`, `data_source`, `quote_source`, `scan` live counts and `verification`: per-strategy `signal`, `actionable_signal`, `entry` and `exit` statuses, evaluations/side counts, observed bars, market-data symbol evidence, summary lists and disclosures. A status is `verified` only when the corresponding live evaluation or simulated fill was actually observed; HOLD-only runs, rejected SELL-without-position signals, provider errors and unclosed positions remain `unverified`.
- The dashboard **Paper Session Setup** adds Signal mode and live watchlist controls; **Paper session controls** and **Session report** display live mode, data/quote sources, sampled count, verification statuses, per-symbol live provenance and disclosures.

**Acceptance:** A bounded live PAPER session during NSE market hours records real read-only minute bars and quotes, explicit signals/rejections and simulated entry/exit fills with verification statuses and without writing historical cache rows or submitting real orders. Results are recorded in [strategy validation](../testing/strategy-validation.md).

**Observed live run (December 24, 2026, bounded and stopped before close → `incomplete`):** final scan 14/14 watchlist symbols with 232 live 1-minute bars each (09:15–13:06 IST), 0 skipped bars, 14/14 validated quotes, 14 evaluated / 0 scan rejections. Five simulated round trips (10 fills) closed: Momentum and VWAP entry/exit `verified`; all three `signal`/`actionable_signal` verified; opening-range entry/exit remain **`unverified`** (no ORB entry fill; BUY signals blocked after max concurrent/daily-entry limits; SELL-without-position rejected). Modeled gross −₹126.13, estimated fees ₹43.59, net −₹169.72; virtual equity ₹1,00,000 → ₹99,830.28; historical cache SHA-256 unchanged; `paper_only=true`, `real_orders_submitted=0`, `live_auto_enabled=false`, holdout untouched. The run loaded the old 0.75 s pacing and hit HTTP 429/cooldown before the final scan; 6.5 s default pacing and full-close completion remain to be live-observed.

### Phase C — Strategy Signal Feed into PAPER Engine (Code Change) — **Implemented, mock-tested**

**Goal:** Connect Strategy Intelligence signals to a running PAPER session so the engine can propose entries/exits based on ORB, Momentum, or VWAP signals.

**Implemented in `paper_strategy_bridge.py`:**
- `StrategySignalFeed` ranks the dated NSE instrument universe once with `MarketRanker` at the resolved point-in-time signal date (latest completed NSE session before today and before the Dec 4 holdout).
- For each shortlisted candidate, it loads the historical cache minute bars for that date and evaluates only complete sessions: all 375 expected regular-session minutes must be present as traded candles or broker-confirmed no-trade absences. Missing/incomplete sessions and failures are returned with explicit rejection reasons; no candles are fabricated.
- Runs the selected registered strategies via `strategy.py` and produces per-symbol signals with entry, stop, target, confidence and reasons.
- **Files created:** `paper_strategy_bridge.py`, `paper_strategy_controller.py`, `live_market_data.py`; tests in `tests/test_paper_strategy_bridge.py` (47), `tests/test_paper_strategy_session.py` (15) and `tests/test_live_market_data.py` (12).
- **Safeguards:** PAPER default; no broker SDK import or real orders; no bypass of funding safeguards; `live_execution.py` unchanged.

### Phase D — Entry and Exit Decision Logic (Code Change) — **Implemented, mock-tested**

**Goal:** Translate strategy signals into concrete entry/exit decisions with risk management.

**Implemented in `paper_strategy_bridge.py` `DecisionEngine` and `PaperStrategySession`:**
- **Entry decision:** Signal is BUY + within entry window (09:15–14:30 IST or configured tighter entry cutoff) + before MIS cutoff (15:05 IST) + fresh validated quote + budget available + no open position + within concurrent/daily entry limits + not after daily loss limit.
- **Exit decision:** Open position + (signal is SELL OR stop hit OR target hit OR scheduled exit OR 15:05 IST MIS cutoff reached OR configured close); pauses block new entries but not exits.
- **Position sizing:** Risk-based (risk per trade, entry/stop fees and stop distance determine quantity, capped by max position size and available cash).
- **Slippage model:** Adverse slippage (5 bps default, configurable) on entry and exit fills.
- **Charge model:** Uses `accounting.estimate_charges("MIS", ...)` for modeled estimates.
- **PAPER fill simulation:** Simulates long-only BUY/SELL fills with slippage; no short selling, no broker writes.
- **Acceptance:** PAPER session evaluates signals, proposes entries/exits, simulates fills, and produces a performance report with P&L, win rate, per-strategy stats and exit reasons. Covered by mock tests and a fake-clock controller test.

### Phase E — Budget and Risk Management Integration (Code Change) — **Implemented, mock-tested**

**Goal:** Ensure the PAPER strategy loop respects budget caps, daily limits, and risk controls.

**Implemented in `paper_strategy_bridge.py` `DecisionEngine` and `paper_strategy_controller.py`:**
- Strategy-specific risk controls:
  - `max_concurrent_positions` (default 1 for MIS; 1–100 validated).
  - `max_daily_entries` (from paper config `max_entries_per_day`).
  - `daily_loss_inr` (from paper config; stops new entries after loss limit hit).
  - `max_position_inr` (from paper config; caps per-position cost).
  - `risk_per_entry_inr` (paper config; sizes positions from stop distance).
- Starting paper budget is the validated `starting_cash_inr`; capital is reserved on proposal, released on exit, and daily spending/entry counts are tracked.
- Dashboard save validates the optional `strategy` block (`enabled` boolean, non-empty unique registered strategies, `max_concurrent_positions` integer 1–100) and rejects changes while a session is running/stopping. An empty `rules` map is accepted only when `strategy.enabled` is true.
- **Acceptance:** PAPER session enforces all limits; no double-spend; no entry after loss limit; no position over max size. Verified by mock tests.

### Phase F — Strategy Performance Reporting (Code Change) — **Implemented in existing report API/dashboard, mock-tested**

**Goal:** Produce a closing report with strategy-specific metrics.

**Implemented:**
- The controller's `report.json` report keeps the existing PAPER report schema (`mode`, `data_label`, `state`, `equity`, `starting_cash`, `fills`, `events`, `curve`, `session_outcome`) and adds a `strategy` extension with signal/execution dates, signal/data/quote sources, point-in-time or live scan counts, candidate provenance and reasons, per-strategy performance (`trades`, win rate, gross/net P&L, fees, exit reasons), open position count, recorded rejections and — in live mode — `verification`.
- `GET /api/report` returns this report with `Cache-Control: no-store`. `GET /api/session` exposes placeholder-free strategy status (`signal_as_of`, `signal_mode`, `data_source`, `quote_source`, scan counts/errors, performance summary, open positions, rejections count, outcome, `verification` when live).
- The dashboard **Session report** renders a **Strategy performance** card with metrics, per-strategy table, exit reasons, selection/rejection reasons, recorded rejections, strategy decisions/fills, live provenance and live verification status; **Paper session controls** shows live mode sources and verification when running.
- **Acceptance:** Report is generated during and after a bounded live run, and the dashboard displays per-strategy metrics and verification (browser route tests). See [strategy validation](../testing/strategy-validation.md) for the actual live run record.

### Phase G — Supervised MIS Integration (Future, Requires Operator Approval)

**Goal:** After PAPER strategy monitoring is verified, connect to supervised MIS execution.

**Prerequisites:**
- PAPER strategy loop produces consistent results over multiple sessions.
- Operator reviews and approves the strategy logic.
- Account and instrument MIS eligibility confirmed with Kotak.
- Broker cutoff and charges verified.
- **Do not enable LIVE_AUTO.** Each MIS entry/exit still requires explicit operator authorization.

**Design:**
- Extend `paper_strategy_bridge.py` to optionally emit supervised MIS order proposals.
- Each proposal goes through the existing `SupervisedExecution.preview()` → operator authorization → `place()` workflow.
- One-time challenge per action. Separate BUY and SELL authorizations.
- **Acceptance:** A supervised MIS entry/exit driven by a strategy signal, with full operator authorization.

## Remaining Blockers for Live PAPER Strategy Monitoring

1. **Cache depth** (Phase A): Need ~500+ symbols with daily data before the shortlist is meaningful.
2. **Intraday coverage** (Phase B): Need at least one complete 1-min session that passes the reconciliation guard. Current cache has none.
3. ~~**Signal feed integration** (Phase C): No code exists yet to connect strategy signals to the PAPER engine.~~ **Implemented** in `paper_strategy_bridge.py`.
4. ~~**Decision logic** (Phase D): No code exists yet to translate signals into entry/exit decisions.~~ **Implemented** in `paper_strategy_bridge.py` `DecisionEngine`.
5. ~~**Risk controls** (Phase E): Strategy-specific limits not yet implemented.~~ **Implemented** in `paper_strategy_bridge.py` `DecisionEngine`.
6. ~~**Performance reporting** (Phase F): Strategy-specific report not yet implemented.~~ **Implemented** in the strategy report extension and dashboard card; dedicated historical performance endpoint/component not built.
7. **Live market-hours verification:** automated live PAPER monitoring has been exercised (see [strategy validation](../testing/strategy-validation.md)); any strategy status still marked `unverified` there, plus full-close completion rather than a bounded stop, remain pending. Historical replay blockers are unchanged.
8. **Charge verification:** Modeled charges not yet reconciled with contract notes.

## Safeguards (Never Weaken)

- PAPER default; LIVE_AUTO disabled.
- No real orders; no bypass of funding safeguards.
- Do not modify `live_execution.py`, `kotak_live.py` unnecessarily.
- Preserve the supervised MIS testing workflow.
- No paid APIs, no live-news dependencies, no Ollama.
- Holdout data preserved and untouched (≥ 2026-12-04).
- Look-ahead bias prevented.
- Do not merge experimental strategy code into main.

## Testing

- Backend: `python -m unittest discover -s tests` (must pass before each phase). Current full suite results are in [test results](../testing/test-results.md).
- Browser: `npx playwright test` from `dashboard/` (`workers: 2` in config; use `--workers=1` on a slow or contended host). Current results are in [test results](../testing/test-results.md).
- All tests must pass before considering a phase complete. Live verification is tracked separately in [strategy validation](../testing/strategy-validation.md) and is never inferred from mocks.

## Definition of Done

Documentation must reflect actual implementation and verified test results. Distinguish planned from implemented. Never document unverified functionality as completed. Each phase must be documented in PROJECT_STATUS.md, ROADMAP.md, and CHANGELOG.md before completion.


## Automated PAPER strategy session

A prior report with unresolved simulated positions is preserved. Start rejects reuse of that report path. A separate setup creates a separate report. Historical external-quote mode uses signed-in Kotak depth for execution while ranking and signal generation use the latest permitted completed session before the holdout. Explicit live mode uses today's read-only consumer-key 1-minute bars and quotes for signals and simulated execution, without writing cache rows or touching the holdout, and records per-strategy verification status.

## Independent evaluation preparation

The strategy bridge validates `evaluation_mode` as `shared` or `independent` and defaults to `shared`. On December 24, 2026 the controller was wired to `IndependentPaperSession` for `independent` (one isolated PAPER book per strategy sharing one frozen quote snapshot) while `shared` keeps the legacy single book; the prepared December 28 full-day launcher config stays in default shared evaluation. See [strategy research](strategy-research.md). Independent portfolios are offline-tested; a live-market independent PAPER run remains pending.
