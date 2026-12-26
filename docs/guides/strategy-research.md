# Strategy Research dashboard guide

The **STRATEGY RESEARCH** section is PAPER-only research software. It never
submits broker orders, never auto-promotes a strategy and keeps virtual
accounts separate. `LIVE_AUTO` remains disabled and PAPER remains the
default. See the [architecture](../architecture/strategy-research.md) for
formulas, schema and safety boundaries.

## Configure evaluation mode

1. Open **Paper Session Setup**, choose **Strategy automation** and select
   strategies, quote source, signal mode and watchlist as before.
2. Set **Evaluation mode** to **Shared** (default `shared`, one legacy book) or
   **Independent PAPER portfolios** (`independent`). In independent mode each
   selected strategy has its own virtual sleeve with defaults ₹1,00,000
   starting capital, ₹25,000 max position, ₹1,000 risk per entry, ₹2,000 daily
   loss, 5 entries/day and 2 concurrent positions. Optional per-strategy
   overrides accept only positive amounts and counters 1–100.
3. Save the setup, then edit/save in the **Strategy Research** configuration
   panel or `POST /api/strategy-research/config`. Saving is refused while a
   session is running/stopping or if no setup is saved. Shared mode rejects
   portfolio overrides.

## The eight research panels

- **Session configuration** — shows saved/default mode, strategies, signal
  mode, live watchlist, resolved per-strategy settings and paper-only
  disclosures; edits the strategy block only.
- **Live strategy monitor** — current state, evaluation/signal mode, data and
  quote source, scan summary, rejection count and one card per portfolio
  (cash, equity, realized/unrealized P&L, fees, open positions, closed trades,
  status). Empty/disabled states are explicit.
- **Side-by-side comparison** — independent rows per portfolio with Decimal
  metrics, evidence level and comparison status. When any portfolio has no
  closed-trade evidence, ranking is withheld and reasons are shown; no
  strategy is promoted.
- **Visual analytics** — per-portfolio equity curve, drawdown and P&L/fee
  metrics from persisted history. Missing curves/metrics are shown as
  unavailable rather than zero-filled.
- **Trade explorer** — closed round trips filterable by strategy, symbol and
  exit reason; select a trade for details.
- **Why this trade?** — explains entry/exit for the selected trade from
  persisted evidence: matching observed signal, fills, related rejections,
  entry/exit fee accounting and a disclosure that slippage is embedded and
  charges are estimated.
- **Historical session explorer** — lists persisted sessions with
  classification (`synthetic_paper`, `historical_cache_paper`, `live_paper`,
  `historical_replay`) and completion status; selects a session for every
  other panel and displays session detail/export controls.
- **Market data health** — per-symbol provenance (source, observed time, bar
  count, first/last bar, skipped/rejected rows, cache-written/holdout-touched,
  rejection/error) and explicit missing-data notices.

## Export a morning report

Use **Export morning report** (or `POST /api/strategy-research/reports/export`)
for the selected or latest session. Each export writes new
`morning_report.json`, `morning_report.csv` and `morning_report.html` files
under a unique `output/research/reports/<session_id>/` directory (previous
exports are never overwritten), records metadata in the research journal and
survives restart. The report has exactly 15 sections covering metadata/
provenance, outcome, configuration, market data, scan, portfolio settings,
metrics, comparison, open positions, closed trades, fills, signals,
rejections, equity/drawdown and estimated charges/disclosures. Incomplete
sessions are marked explicitly. Use the download links to fetch JSON, CSV or
HTML attachments.

## Data and safety limits

- One market-data fetch per update is shared read-only across all books;
  stale/missing/invalid data is explicit and never fabricated.
- Fees and slippage are modeled estimates; actual contract-note charges are
  pending. Analytics count entry+exit fees once on completed round trips and
  never deduct embedded slippage twice.
- Historical cache data, synthetic tests and live read-only PAPER runs are
  classified separately. The December 4 holdout is never touched and no later
  quote is applied to historical decisions.
- Recorded-session views, exports, independent-portfolio setup inputs and a browser-driven backend process restart have real-backend offline verification using synthetic controller fixtures. Live-market independent PAPER validation and contract-note charges remain pending.

## Recover a running PAPER setup

Use the same saved configuration and output directory. After restarting the dashboard backend on the same India trading date and before scheduled close, select **Start session** in the existing PAPER controls. The controller restores the saved portfolio state and keeps entries paused. The normal stop, target and cutoff checks use newly accepted quotes. Review the restored positions and limits before selecting **Resume entries**.

A legacy open report without a checkpoint, an invalid checkpoint, changed configuration or overnight open exposure requires review of the preserved evidence. Recovery does not run past the configured close. The dated full-day launcher retains its original launch window.

For isolated testing, set `NIGHT_TRADER_RESEARCH_ROOT` to a disposable directory. See [checkpoint recovery](../architecture/paper-checkpoint.md).

The **Visual analytics** panel shows holding time in seconds, mean realized R, longest win/loss streaks, deployed capital utilization and daily loss limit use. Reports based on older evidence may show Unavailable. The browser recovery test exercises the existing **Start Paper Session**, **Resume New Entries** and **Stop Session** controls through a real backend restart.
