# Dynamic Selection Shadow — operator guide

## What it is

An optional, research-only evaluation that records which stocks a dynamic
scanner would select independently for a virtual budget, using the eligible
dated NSE equity universe. It is a shadow: it never changes the fixed 14-symbol
baseline watchlist, baseline trades, positions, risk limits or orders. PAPER
research only; LIVE_AUTO stays disabled; no broker is contacted by the scanner.

Ranking scores are 0–100 indices used to order candidates. They are **not**
probabilities of profit. NO SUITABLE STOCKS is a valid outcome for any budget.

## Running a research scan

1. Start the dashboard backend as usual.
2. Open **Dynamic Selection** in the dashboard navigation.
3. Choose a virtual budget (₹100 / ₹200 / ₹1,000 / ₹10,000 / ₹100,000 or custom).
4. Optionally keep the pre-filled baseline symbols for the fixed-vs-dynamic
   comparison, or clear it.
5. Tick the research-only confirmation checkbox and click **Run research scan**.

The run reads only the locally cached NSE master (`output/discovery/`) and the
local historical candle cache. It makes no broker request and no external
download. Results appear immediately and are persisted as JSON snapshots under
`output/dynamic-selection/<date>/` (ignored directory).

The same run is available through the authenticated API:

```
POST /api/dashboard/dynamic-selection/run
{"budget_inr": 200, "baseline_symbols": ["HDFCBANK-EQ"], "research_only_confirmed": true}
GET  /api/dashboard/dynamic-selection
```

Both require the usual local dashboard header. The run endpoint returns HTTP
422 without the confirmation flag and HTTP 503 when no dated master snapshot
exists on or before the evaluation date.

## Reading results

* **Overview**: master size, eligible instruments, instruments actually
  evaluated, selected/rejected counts and the outcome (`CANDIDATES SELECTED`
  or `NO SUITABLE STOCKS`).
* **Candidate rankings**: rank, score, reference price, affordable quantity,
  estimated round-trip costs, ATR% and per-strategy suitability. Open a
  candidate for the full explanation: factor-by-factor scores and notes,
  estimated costs and budget utilization, risk indicators, strategy suitability
  reasons, data freshness and missing information.
* **Rejected stocks**: the explicit rejection reason (budget, liquidity,
  completeness, volatility, stale quote, wide spread, thin depth, duplicate
  symbol, insufficient history).
* **Market and sector conditions**: shown only when operator-supplied evidence
  exists; otherwise explicitly reported as not supplied (never fabricated).
* **Fixed vs dynamic comparison**: selection overlap with the supplied baseline
  symbols. Selections only — no profitability claim.

## Budget scenarios

| Budget | Expected behaviour |
| --- | --- |
| ₹100 | Only sub-₹100 names affordable; most of the universe rejected with "Budget below one share plus modeled costs". |
| ₹200 | Baseline PAPER allocation; small budgets are dominated by cost efficiency. |
| ₹1,000 | Mid-priced names become affordable. |
| ₹10,000 | Large caps become affordable at small quantities. |
| ₹100,000 | Full baseline-style budget; affordability no longer filters large caps. |

## Safety rules

* PAPER research only. No orders, no broker writes, no LIVE_AUTO.
* The scanner module and the shadow module import no broker, API or execution
  packages (architecture-enforced).
* Discovery requests never touch the PAPER session loop; monitoring and exits
  are unaffected.
* Quote/intraday providers default to a zero call budget. Any future live
  provider must be explicitly authorized, budgeted and circuit-broken.
* The market data recorder stays disabled; this feature writes only its own
  isolated JSON snapshots.

## Testing

```
python -B -m unittest tests.test_dynamic_selection -q
python -B -m unittest tests.test_entry_validation_shadow -q   # compatibility
python -B -m unittest discover -s tests/architecture -q        # boundaries
```

From `dashboard/`: `npm run build` and, for browser regressions,
`npm run test:e2e`. All tests use synthetic fixtures; no broker network
request or credentials are exercised.

## Current limitations

* No intraday/quote evidence in the default run (no provider configured);
  intraday factors are reported missing and excluded from scores.
* Market direction and sector strength need operator-supplied evidence.
* Runs are on-demand research evaluations. The dashboard compares one saved scan at its original timestamp in recorded evaluation order. If a saved scan predates arrival-order capture, run a new scan. Admission changes are shown with their decision-cycle times. Multi-cycle API callers supply `observed_at` per candidate and may supply `exit_at` to release a slot. Without an exit timestamp, the position stays open.
* Daily pipeline adjustments use the requested end of day as the horizon. Supply `available_on` for corporate actions only when the source establishes historical availability.
* Chronological replay against recorded sessions is required before any
  profitability interpretation; none is claimed here.
