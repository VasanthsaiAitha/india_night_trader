# Intelligent Dynamic Stock Selection (Shadow)

Research-only dynamic candidate selection for the eligible dated NSE equity
universe. Added as an isolated shadow evaluation: the fixed 14-symbol baseline
watchlist, baseline trades, positions, risk limits and orders are never changed.
See the [January 1 discovery audit](../testing/discovery-audit-2027-01.md) for
the pre-existing infrastructure this builds on and the [operator guide](../guides/dynamic-selection.md).

## Motivation

The January 1, 2027 session generated completed trades for only four of the
fourteen watchlist symbols. The audit showed all 14 symbols had complete candle
coverage and generated signals; the binding constraints were the entry admission
funnel (2 concurrent positions and 5 entries per portfolio per day, exhausted by
the first signal batch) plus a late 12:02 IST start and the 14:30 entry cutoff.
Ranking candidates by opportunity *before* admission limits are consumed is a
core goal of this phase.

## Components

| Module | Responsibility |
| --- | --- |
| `backend/market_data/dynamic_scan.py` | `DynamicScanner`: staged, explainable, offline candidate evaluation. Pure; no broker, API or execution imports. |
| `backend/analytics/dynamic_selection_shadow.py` | `DynamicSelectionShadow`: runs the scanner for a virtual budget, compares with a supplied baseline, persists isolated JSON snapshots under `output/dynamic-selection/<date>/`. |
| `backend/api/routes/dynamic_selection.py` | `GET /api/dashboard/dynamic-selection` (status/history) and `POST /api/dashboard/dynamic-selection/run` (explicit research run). Registered in `backend/main.py`. |
| `dashboard/src/features/dynamic-selection/DynamicSelection.tsx` | Dashboard panel: budget scenarios, run button, rankings, explanations, missing data, market/sector conditions, fixed-vs-dynamic comparison. |
| `tests/test_dynamic_selection.py` | 40 synthetic regressions (budgets, data quality, ranking, shadow isolation, API). |

## Staged filtering (scalable to Oracle Cloud ARM64, 2 OCPU, 12 GB)

1. **Stage 0 — eligibility (free).** The dated NSE master (EQ, `nse_cm`, unit
   lot, ISIN/symbol/tick validation) is re-checked defensively per record.
   No requests. Duplicate symbols are recorded and deduplicated.
2. **Stage 1 — cached daily evidence (free, local).** Point-in-time daily
   candles (bounded by `as_of`, no look-ahead) drive: budget affordability with
   modeled MIS expenses (`affordable_quantity` computes the largest quantity
   whose purchase plus modeled buy charges fits the budget), liquidity floors,
   data completeness and volatility bounds. Every rejection records a reason.
3. **Stage 2 — optional intraday evidence (expensive, budgeted).** Fresh
   two-sided quotes and intraday candles are only requested through injected
   providers, only for stage-1 survivors, under a per-scan call budget
   (`quote_call_budget`, `intraday_candle_call_budget`; default 0 = never call)
   and a circuit breaker that disables a provider after consecutive failures.
   A throttled or failing provider is never hammered and never stops the scan.
   This keeps discovery requests from delaying monitoring or exits: the PAPER
   controller is untouched and the default configuration makes zero live calls.
4. **Stage 3 — scoring and ranking.** Weighted composite over *available*
   factors only (see below), deterministic tie-break by symbol.

## Ranking factors

Base factors (weights sum to 1.0): liquidity (avg volume + relative volume),
trend strength (close vs EMA20, 5-day drift, RSI band), volatility fit (ATR%
sweet band 0.75%–5%, unlike the legacy ranker which monotonically prefers calm
stocks), intraday movement (session move + close position in day range),
opening-range behavior (width and breakout position), risk-adjusted opportunity
(modeled reward:risk after costs: target 2×ATR, stop 1×ATR), cost efficiency
(modeled round-trip cost in bps of turnover) and data quality.

Evidence-gated factors: market direction and sector strength are scored only
when the operator supplies explicit evidence (`market_evidence`, `sector_map`,
`sector_performance`). Without evidence they are unavailable, excluded from the
composite (weights renormalise over available factors) and listed under
`missing_information`. Nothing is fabricated.

Every candidate exposes: symbol, ranking score, per-factor availability/value/
score/note, eligibility status, data freshness (daily/intraday/quote ages),
estimated trading costs (reference price, available quantity, round-trip fees,
budget utilization), risk indicators (ATR%, volatility, RSI, spread bps),
selection or rejection reasons, missing information and per-strategy suitability.

**Scores are 0–100 ranking indices, never probabilities of profit.** Every
report carries this disclosure. NO SUITABLE STOCKS is a valid recorded outcome.

## Strategy compatibility (explainable, no LLM)

`strategy_fit` evaluates each candidate deterministically against the three
registered strategies' real requirements:

* `opening_range`: needs intraday candles with traded 09:15–09:29 IST bars;
  reports whether an opening range is defined and its width.
* `momentum`: needs ≥21 daily candles (EMA20/RSI14/ATR14); reports close vs
  EMA and the RSI band.
* `vwap`: needs ≥21 daily candles plus intraday candles for session VWAP.

Suitability is `true`, `false` or `null` (unknown — missing evidence). Unknown
is never reported as unsuitable, and suitability never places an order.

## Shadow guarantees

* Disabled by default: nothing runs until an explicit authenticated research run.
* The run endpoint requires `research_only_confirmed: true`, validates the
  budget and baseline payload, and reads only the local dated master and the
  local candle cache. No broker request, no external download, no order path.
* The shadow module has no reference to the session, controller, broker or
  order path; regression tests assert the imports and absence of order
  attributes. The PAPER controller, strategy bridge and Entry Validation Shadow
  are unchanged.
* Snapshots are isolated JSON files (naming-pattern-checked, atomic writes)
  under `output/dynamic-selection/<date>/`; no SQLite and no research journal
  writes.
* No hypothetical profitability is claimed: comparing selections against later
  outcomes would require chronological market data and replay, which is out of
  scope. The baseline comparison reports selection overlap only.

## Daily data freshness gate

`_daily_freshness_gate()` rejects evidence that cannot support a current
decision. Session age counts **completed NSE trading sessions strictly after**
the last candle and up to `as_of`, so same-day evidence is age 0 and a Friday
candle is age 0 on the following Monday (weekends add nothing).

* `max_daily_session_age` (default 3) bounds the age in trading sessions.
* Weekends and exchange holidays are skipped via the verified `NSE_CALENDAR`;
  a holiday that falls on `as_of` adds no session.
* Candles dated after `as_of` are excluded as future leakage and tallied
  separately from stale evidence.
* `historical_research_mode: true` is an explicit opt-in. It still **computes
  and reports** the true session age; it only declines to reject.

## Coverage metrics

`_build_coverage_report()` derives every figure from per-candidate tallies
recorded at the point each instrument is decided. No metric is an alias of a
larger population:

| Metric | Source |
| --- | --- |
| `instruments_with_historical_evidence` | counted when cached candles exist |
| `instruments_with_fresh_historical_evidence` | counted after the freshness gate passes |
| `instruments_actually_scored` | counted when a composite score is produced |
| `instruments_excluded_stale_evidence` / `_future_evidence` | counted at the gate |
| `*_budget_state` | `not_configured` \| `available` \| `exhausted` \| `circuit_broken` |

A zero provider budget reports `not_configured`, never `exhausted`. The
dashboard renders these metrics on both the run response and the status history.

## Ranking before admission (shadow)

`backend/analytics/ranked_admission_shadow.py` compares two admission policies
on caller-supplied candidate cycles. Both policies start with the same limits
and track their positions and entry counts separately. Quantity is the
supplied affordability check.

* First eligible admits candidates in arrival order.
* Ranked orders the cycle by score before allocating slots. Ties break by
  symbol and strategy. Scored candidates precede unscored candidates.

The first observation anchors each cycle. The API preserves all candidate
timestamps, and replay rejects later observations and cycles outside the
requested horizon. Cycle times must strictly increase. Both policies also
exclude candidates labeled stale, future or missing. A position occupies a
slot until its supplied `exit_at`. Without an exit timestamp it remains open.
Daily entries reset on the India date boundary. Each scan saves eligible symbols in evaluation order in `admission_order`.
The dashboard uses that synthetic arrival order with the original scan
timestamp and freshness labels. Older snapshots require a fresh scan before
comparison. Promotion and displacement entries carry `cycle_at` and compare
admissions within each cycle.

**No hypothetical P&L is emitted.** `profitability_claimed` is always `false`;
replacement trades would need chronological replay of later prices that does not
yet exist.

## Incremental daily-data pipeline

`backend/market_data/daily_pipeline.py` maintains an isolated SQLite daily store
(`output/daily-pipeline/`) from authorized local datasets and synthetic fixtures.
It contacts no broker and downloads nothing.

* Incremental updates by per-token high-water mark; `resume=True` makes an
  interrupted import safe to re-run.
* `(token, trade_date)` primary key prevents duplicates.
* Run IDs are independent of clock resolution. Same-source imports started in
  the same clock tick receive distinct audit records.
* Weekend, exchange-holiday, future-dated and inconsistent-OHLC rows are
  rejected with explicit reasons; calendar reasons are reported before the
  horizon so a future holiday names the holiday.
* Corporate actions are recorded with provenance and raw candles are preserved.
  An action must have been effective and available by the requested end date.
  Each action applies only to rows strictly before its effective date.
  `available_on` defaults to the India date of ingestion. Legacy actions use
  their recorded ingestion date. Authorized historical inputs can supply an
  earlier availability date supported by source evidence.
* Schema version 2 adds action availability and repairs legacy identity
  intervals from their start dates. Backfills insert between adjacent validity
  boundaries and preserve newer identities.
* Coverage compares expected and present sessions against the calendar. Gap
  recording retains up to 50 missing dates per token per call. Resume skips
  dates at or below the high-water mark. Older gaps need an explicit backfill.

## Staged scanning

`backend/market_data/staged_scanner.py` runs seven configurable research stages:
universe → fresh history → budget/liquidity → technical rank → intraday
shortlist → final ranking → strategy compatibility. Each stage reports entered,
passed, dropped and attributed drop reasons.

No stage hardcodes an output size. `shortlist_size` is advisory metadata for a
future intraday stage and never truncates the list. `NO SUITABLE_STOCKS` remains
a valid result and no stage is forced to emit candidates.

## Measured performance (this machine, not Oracle)

Synthetic daily-only scans, 40 candles per instrument, `python -B`:

| Universe | Scan time | Scored | Peak RSS |
| --- | --- | --- | --- |
| 100 | 0.26 s | 100 | 84.7 MB |
| 500 | 1.34 s | 500 | 84.7 MB |
| 1,000 | 2.59 s | 1,000 | 84.7 MB |
| 2,500 | 6.0–6.8 s | 2,500 | 84.7 MB |

These are **actual measurements on a Windows x64 dev host**, not on the target.
Linear extrapolation to a 2,471-instrument universe is ~6 s of compute for the
daily-only stages.

**Estimates for Oracle Cloud ARM64 (2 OCPU, 12 GB) — not tested:**

* 2,471 instruments × 250 sessions × ~60 bytes ≈ **37 MB** for daily OHLCV;
  the pipeline DB including indexes is projected under ~150 MB.
* Full-universe **daily** refresh at 180-day broker windows ≈ 2,471 requests;
  at the documented ~10 req/min this is ~4.1 h, which is why staged filtering
  must precede any intraday request.
* Peak RSS is projected well under the 12 GB ceiling; the dominant cost is
  request latency, not memory.

**No Oracle ARM64 measurement has been performed.** The figures above are
projections from dev-host measurements and require verification on target.

## Known limitations

* The default run has no intraday/quote evidence (no provider configured), so
  intraday factors are reported missing; rankings rely on daily evidence.
  Wiring an authorized rate-limited provider is a future supervised step.
* Market direction and sector strength require operator-supplied evidence; no
  provider exists yet.
* The scanner does not yet consume the live PAPER session loop; it is an
  on-demand research evaluation. Any future in-session integration must run in
  a separate thread with its own rate budget and never gate exits.
* Budget affordability uses the last daily close as the reference price; live
  quote-based affordability applies only when a quote provider is configured.
* The ranked-admission experiment replays caller-supplied cycles. It is **not**
  yet driven by a recorded live session, so no replacement-trade outcome can be
  evaluated until chronological replay evidence exists.
* The daily pipeline has no authorized production source yet; it is verified
  against synthetic fixtures only.
* Oracle Cloud ARM64 figures are estimates derived from Windows x64 dev-host
  measurements and are unverified on the target platform.
