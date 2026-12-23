# Strategy Integration Plan: Live PAPER Monitoring

**Status:** Phases C, D, E and the strategy report view are implemented and mock-tested. No real orders. LIVE_AUTO disabled. PAPER default. No live market-hours strategy session has been verified yet.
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
| `paper_strategy_bridge.py` | Implemented, mock-tested | Pure signal feed, risk `DecisionEngine` and `PaperStrategySession` for PAPER-only simulated entries/exits; 43 tests in `tests/test_paper_strategy_bridge.py` |
| `paper_strategy_controller.py` | Implemented, mock-/synthetic-tested | Worker-backed `StrategyPaperSessionController` with fresh-quote validation, pause/stop, 15:05 IST cutoff exit and report writer; 10 controller/API tests in `tests/test_paper_strategy_session.py` |
| Strategy automation dashboard | Implemented, browser-mocked-tested | **Paper Session Setup → Strategy automation** saves optional `strategy` config and starts the session; **Session report** shows strategy scan, metrics, reasons, events and fills. `strategy-session.spec.ts` covers both flows. |

### What's missing or unverified

1. **Cache depth:** Only 40/2,435 symbols have daily data. With the ₹25 max-price gate, only 1 stock shortlisted on the 40-symbol sample. Full-universe ranking needs a large daily backfill (~61 batches at batch 40).
2. **Intraday coverage:** Strategy signals (especially ORB) need complete 1-min sessions. The strict `minute_day_reconciles()` guard currently confirms **zero** no-trade minutes on live data because Kotak's multi-day 1-min responses are slightly inconsistent with daily bars. The current cache has no complete 375-minute session, so a live controller scan logs insufficient coverage/rejections instead of fabricating signals.
3. **Live market-hours strategy run:** The automated loop is exercised only with mocked data, synthetic quotes and a fake clock. It has not been run against live Kotak quotes during market hours.
4. **Real-data strategy comparison:** `compared_symbols: 0` on live full-mode attempt. The only persisted comparison (Dec 18) shows 0 trades for all three strategies.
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

### Phase C — Strategy Signal Feed into PAPER Engine (Code Change) — **Implemented, mock-tested**

**Goal:** Connect Strategy Intelligence signals to a running PAPER session so the engine can propose entries/exits based on ORB, Momentum, or VWAP signals.

**Implemented in `paper_strategy_bridge.py`:**
- `StrategySignalFeed` ranks the dated NSE instrument universe once with `MarketRanker` at the resolved point-in-time signal date (latest completed NSE session before today and before the Dec 4 holdout).
- For each shortlisted candidate, it loads the historical cache minute bars for that date and evaluates only complete sessions: all 375 expected regular-session minutes must be present as traded candles or broker-confirmed no-trade absences. Missing/incomplete sessions and failures are returned with explicit rejection reasons; no candles are fabricated.
- Runs the selected registered strategies via `strategy.py` and produces per-symbol signals with entry, stop, target, confidence and reasons.
- **Files created:**
  - `paper_strategy_bridge.py` (new)
  - `paper_strategy_controller.py` (new; PAPER-only worker controller)
  - `tests/test_paper_strategy_bridge.py` (new, 43 tests)
  - `tests/test_paper_strategy_session.py` (new, 10 controller/API tests)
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
- The controller's `report.json` report keeps the existing PAPER report schema (`mode`, `data_label`, `state`, `equity`, `starting_cash`, `fills`, `events`, `curve`, `session_outcome`) and adds a `strategy` extension with signal/execution dates, point-in-time scan counts and candidate reasons, per-strategy performance (`trades`, win rate, gross/net P&L, fees, exit reasons), open position count and recorded rejections.
- `GET /api/report` returns this report with `Cache-Control: no-store`. `GET /api/session` exposes strategy status (`signal_as_of`, scan counts/errors, performance summary, open positions, rejections count, outcome).
- The dashboard **Session report** renders a **Strategy performance** card with metrics, per-strategy table, exit reasons, selection/rejection reasons, recorded rejections and strategy decisions/fills. This uses the existing report endpoint and `main.tsx`; there is no separate `/api/dashboard/strategy-performance` endpoint or `StrategyPerformance.tsx` component.
- **Acceptance:** Report is generated during and at configured close, and the dashboard displays per-strategy metrics (verified with mocks and browser route stubs). No live market-hours session report has been verified.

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
7. **Live market-hours verification:** Automated strategy session, quote validation and controller report completion are mock-/synthetic-tested only; run a supervised PAPER session during market hours after complete minute data exists.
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

- Backend: `python -m unittest discover -s tests` (must pass before each phase). Current full suite: 353 tests OK.
- Browser: `npx playwright test` from `dashboard/` (current: 18 Playwright tests).
- All tests must pass before considering a phase complete.

## Definition of Done

Documentation must reflect actual implementation and verified test results. Distinguish planned from implemented. Never document unverified functionality as completed. Each phase must be documented in PROJECT_STATUS.md, ROADMAP.md, and CHANGELOG.md before completion.


## Automated PAPER strategy session

A prior report with unresolved simulated positions is preserved. Start rejects reuse of that report path. A separate setup creates a separate report. Live-quote mode uses Kotak read-only depth for execution, while ranking and signal generation use the latest permitted completed session before the holdout.
