# Strategy Integration Plan: Live PAPER Monitoring

**Status:** Planned. No real orders. LIVE_AUTO disabled. PAPER default.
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

### What's missing or unverified

1. **Cache depth:** Only 40/2,435 symbols have daily data. With the ₹25 max-price gate, only 1 stock shortlisted on the 40-symbol sample. Full-universe ranking needs a large daily backfill (~61 batches at batch 40).
2. **Intraday coverage:** Strategy signals (especially ORB) need complete 1-min sessions. The strict `minute_day_reconciles()` guard currently confirms **zero** no-trade minutes on live data because Kotak's multi-day 1-min responses are slightly inconsistent with daily bars.
3. **No live PAPER strategy loop:** Nothing connects Strategy Intelligence signals or backtest results into a running PAPER session. The Dec 10 paper run used discovery shortlist + quote-driven pullback rules, not ORB/momentum/VWAP signals.
4. **Real-data strategy comparison:** `compared_symbols: 0` on live full-mode attempt. The only persisted comparison (Dec 18) shows 0 trades for all three strategies.
5. **Charge model:** Backtest/comparison charges are modeled estimates, not contract-note verified.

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

### Phase C — Strategy Signal Feed into PAPER Engine (Code Change)

**Goal:** Connect Strategy Intelligence signals to a running PAPER session so the engine can propose entries/exits based on ORB, Momentum, or VWAP signals.

**Design:**
- New module: `paper_strategy_bridge.py` (or extend `discovery.py`)
  - Reads the current shortlist from `market_ranking.py`.
  - For each candidate, loads the latest session's minute bars (or daily bars for daily-only mode).
  - Runs all three registered strategies via `strategy.py`.
  - Produces a signal feed: `[{symbol, strategy, signal, entry, stop, target, confidence}, ...]`.
- Extend `PaperEngine` (or create a wrapper) to accept an external signal feed:
  - On each quote tick, check if a signal exists for the symbol.
  - If signal is BUY and conditions met (fresh quote, budget available, no open position), propose an entry.
  - If signal is SELL and a position is open, propose an exit.
  - **PAPER only.** No broker writes. Signals are proposals, not orders.
- Budget/risk integration:
  - Use existing `Journal.capital()` for allocated/reserved/deployed/remaining.
  - Enforce max position size, daily loss limit, and entry count limits.
  - Reserve capital on signal proposal; release on session end or exit.
- **Files to create/modify:**
  - `paper_strategy_bridge.py` (new)
  - `tests/test_paper_strategy_bridge.py` (new)
  - `night_trader.py` or `paper_engine.py` (extend to accept signal feed)
  - `report_api.py` (new endpoint to expose signal feed to dashboard)
- **Safeguards:** PAPER default; no real orders; no bypass of funding safeguards; `live_execution.py` unchanged.

### Phase D — Entry and Exit Decision Logic (Code Change)

**Goal:** Translate strategy signals into concrete entry/exit decisions with risk management.

**Design:**
- Extend `paper_strategy_bridge.py` with a `DecisionEngine`:
  - **Entry decision:** Signal is BUY + fresh quote (≤60s, same IST date) + budget available + no open position + within entry window (09:15–14:30 IST) + not after MIS cutoff (15:05 IST).
  - **Exit decision:** Open position + (signal is SELL OR stop hit OR target hit OR MIS cutoff reached).
  - **Position sizing:** Risk-based (e.g., ₹1,000 risk per trade, stop distance determines quantity). Respect max position size and capital reservation.
  - **Slippage model:** Adverse slippage (5 bps default) on entry and exit fills.
  - **Charge model:** Use `accounting.estimate_charges("MIS", ...)` for modeled estimates.
- **PAPER fill simulation:** Use the same walk-forward logic as `backtest.py` but on live quote ticks.
- **Acceptance:** A PAPER session that starts, evaluates signals, proposes entries/exits, simulates fills, and produces a closing report with P&L, win rate, and exit reasons.

### Phase E — Budget and Risk Management Integration (Code Change)

**Goal:** Ensure the PAPER strategy loop respects budget caps, daily limits, and risk controls.

**Design:**
- Use existing `Journal.capital()` for per-day allocation tracking.
- Add strategy-specific risk controls:
  - `max_concurrent_positions` (default 1 for MIS).
  - `max_daily_entries` (default 1, configurable via policy).
  - `max_daily_loss` (e.g., ₹50; stop new entries after loss limit hit).
  - `max_position_size` (e.g., ₹10,000; cap per-position cost).
- Integrate with existing `Policy` dataclass:
  - Add `strategy_budget_inr`, `strategy_max_entries`, `strategy_max_loss` fields.
  - Validate against verified cash and Net on each entry proposal.
- **Acceptance:** PAPER session enforces all limits; no double-spend; no entry after loss limit; no position over max size.

### Phase F — Strategy Performance Reporting (Code Change)

**Goal:** Produce a closing report with strategy-specific metrics.

**Design:**
- Extend the existing paper report (`night_trader.py` replay output) with:
  - Per-strategy breakdown: trades, win rate, avg R, P&L, charges, drawdown.
  - Exit reason breakdown: stop, target, MIS cutoff, session close.
  - Signal accuracy: how many signals resulted in profitable trades.
  - Comparison across strategies (if multiple ran in the same session).
- New endpoint: `GET /api/dashboard/strategy-performance?date=<YYYY-MM-DD>` serving the report.
- Dashboard component: `StrategyPerformance.tsx` displaying the report.
- **Acceptance:** Report generated after session close; dashboard displays per-strategy metrics.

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
2. **Intraday coverage** (Phase B): Need at least one complete 1-min session that passes the reconciliation guard.
3. **Signal feed integration** (Phase C): No code exists yet to connect strategy signals to the PAPER engine.
4. **Decision logic** (Phase D): No code exists yet to translate signals into entry/exit decisions.
5. **Risk controls** (Phase E): Strategy-specific limits not yet implemented.
6. **Performance reporting** (Phase F): Strategy-specific report not yet implemented.
7. **Charge verification**: Modeled charges not yet reconciled with contract notes.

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

- Backend: `python -m unittest discover -s tests` (must pass before each phase).
- Browser: `npx playwright test` from `dashboard/` (unchanged specs).
- All tests must pass before considering a phase complete.

## Definition of Done

Documentation must reflect actual implementation and verified test results. Distinguish planned from implemented. Never document unverified functionality as completed. Each phase must be documented in PROJECT_STATUS.md, ROADMAP.md, and CHANGELOG.md before completion.