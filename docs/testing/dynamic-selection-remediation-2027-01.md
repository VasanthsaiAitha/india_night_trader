# Dynamic Selection remediation and extension — January 1, 2027

Offline work only. PAPER research; no broker contact, no external market
downloads, no production database modifications, no commits.

The later [checkpoint review](development-checkpoint-2027-01.md) independently confirms the core scanner fixes and identifies remaining gaps in dashboard coverage, replay timing and daily adjustment. The verification totals below are from the earlier run.

## 1. Independent verification of the prior remediation

The prior session reported all fixes complete. Re-verifying its claims against
the code and the original January 1 SQLite records found **six confirmed
defects**, plus two claims that did not survive inspection.

### Confirmed defects (all fixed)

| # | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| D1 | Session-age off-by-one | Gate counted `as_of` itself (same-day → 1); `_freshness` counted days after it (same-day → 0). Same truth, two answers. | Single `_session_age()`: same-day = 0, weekends/holidays add nothing. |
| D2 | `instruments_with_historical_evidence` aliased `evaluated` | Reported **2** when every symbol lacked history | Counted per candidate at the point evidence exists. |
| D3 | `coverage_percentage` = **100.0%** with zero fresh evidence | `stale_daily_evidence` omitted *missing* data | Measured from tallies. |
| D4 | `instruments_actually_scored` read an unwritten counter | `note_missing("no_score_possible")` had 0 write sites | Measured when a composite score is produced. |
| D5 | `quote_budget_exhausted=True` at budget 0 | `0 >= 0`; conflated "unconfigured" with "spent" | `*_budget_state`: `not_configured` / `available` / `exhausted` / `circuit_broken`. |
| D6 | **0 of 13** coverage metrics reached the dashboard | Status route dropped `coverage_report`; panel never rendered it | Route exposes the metrics; panel renders them. |

D2–D4 meant the coverage report was **structurally present but numerically
wrong** — it could not distinguish an empty universe from a fully covered one.

### Claims that did not survive verification

**Transaction-cost "double weighting" did not exist.** The base weights are
unchanged (`risk_adjusted` 0.15, `cost_efficiency` 0.05) and each cost is counted
once per factor. The change altered the *spread basis*: the earlier
`spread / 2` under-counted a round trip, which crosses the bid/ask spread twice.
Docstrings corrected to describe what the code actually does.

**The 591 vs 675 reconciliation.** From `output/research/research.sqlite3`:

| Strategy | BUY |
| --- | --- |
| momentum | 272 |
| opening_range | 228 |
| vwap | 91 |
| **Total** | **591** |

The review's own per-strategy figures sum to **591**, so its claimed 675 had no
source. There is no 84-signal cohort in the records. Across BUY, HOLD and SELL, distinct
`(strategy, symbol, side)` groups = 104 and distinct `(strategy, symbol)`
pairs = 42; completed trades = 12 across 4 symbols. **591 is the count
the records support.**

The "13 new tests" figure **is** accurate (5 + 2 + 2 + 2 + 1 + 1).

## 2. Ranked admission shadow (Phase 2)

`backend/analytics/ranked_admission_shadow.py` replays frozen decision cycles
under two policies with identical concurrency, daily-entry, budget and risk
limits:

* **A · first eligible** — mirrors `PaperStrategySession._can_enter`.
* **B · ranked** — ranks the simultaneous candidate set, then allocates slots.

Verified behaviour: policy A admits the arrival-order candidate while policy B
admits the highest scorer; displacement and promotion are recorded; stale and
future evidence are rejected under both; tie-breaking is deterministic; an
unscored candidate never outranks a scored one; a cycle cannot observe a later
one.

**No hypothetical P&L is emitted.** `profitability_claimed` is always `false`.
Replacement trades would need chronological replay of later prices that does not
exist, so any profit figure would be fabricated.

## 3. Incremental daily-data pipeline (Phase 3)

`backend/market_data/daily_pipeline.py` — isolated SQLite daily store, no broker
and no downloads.

Verified: 30-row ingest; re-ingest produces **0** new rows; `resume=True` skips
stored sessions and accepts only the new one; weekend, exchange-holiday,
future-dated and inconsistent-OHLC rows are each rejected with an explicit
reason; a 1:2 split yields an adjustment factor of 2 on prior prices and 1
afterwards; historical identity resolves point-in-time; coverage detects a
completely missing token; gaps persist for retry.

Calendar reasons are reported *before* the `as_of` horizon so a future-dated
holiday names the holiday rather than the horizon.

## 4. Staged scanning (Phase 4)

`backend/market_data/staged_scanner.py` — seven configurable stages with
measured, attributed drop-off.

Verified: seven stages in fixed order; non-EQ symbols and token-less records
attributed; missing history attributed; `NO SUITABLE_STOCKS` reachable with 58
instruments in the universe and zero candidates; `shortlist_size=5` advisory
with 59 candidates returned and **no truncation**.

One real issue surfaced during this work and was fixed: completeness was
computed against a hardcoded 90-day divisor, which rejected every fixture with
fewer than 54 candles. It now measures against the sessions the evidence window
actually spans.

## 5. Dashboard (Phase 5)

The coverage panel renders all metrics; the freshness panel shows the last daily
candle date, trading-session age and status; the admission panel shows the
first-eligible vs ranked comparison with an explicit no-profit disclosure.
`GET /status` history rows now carry the coverage metrics.

## 6. Verification (Phase 6)

| Suite | Result |
| --- | --- |
| Backend (`unittest discover -s tests`) | **798 OK** in 568.4 s |
| New module tests | **46 OK** |
| Architecture (`tests/architecture`) | **6 OK** |
| Dashboard build (`tsc --noEmit && vite build`) | **73 modules OK** |
| Edge Playwright `dynamic-selection.spec.ts` | **3 passed** |

Budgets tested: ₹100, ₹200, ₹1,000, ₹10,000, ₹100,000.

### Measured (Windows x64 dev host — actual)

| Universe | Scan time | Scored | Peak RSS |
| --- | --- | --- | --- |
| 100 | 0.26 s | 100 | 84.7 MB |
| 500 | 1.34 s | 500 | 84.7 MB |
| 1,000 | 2.59 s | 1,000 | 84.7 MB |
| 2,500 | 6.0–6.8 s | 2,500 | 84.7 MB |

### Estimated for Oracle Cloud ARM64 (2 OCPU, 12 GB) — NOT tested

* 2,471 × 250 sessions × ~60 B ≈ **37 MB** daily OHLCV; pipeline DB projected
  under ~150 MB with indexes.
* Full-universe daily refresh ≈ 2,471 requests; at ~10 req/min ≈ **4.1 h**,
  which is why staged filtering must precede any intraday request.
* Peak RSS projected well below 12 GB; request latency dominates, not memory.

**No Oracle ARM64 measurement has been performed.** These are projections from
dev-host numbers and require verification on target.

## 7. Safety

PAPER research only; disabled by default; no broker contact; no external market
downloads; no production database modifications; no changes to baseline strategy
decisions; Entry Validation Shadow preserved; LIVE_AUTO disabled; recording
disabled; no commits or pushes.

## 8. Open items

* The ranked-admission experiment replays caller-supplied cycles; it is not yet
  driven by a recorded live session.
* The daily pipeline has no authorized production source; it is verified against
  synthetic fixtures only.
* No intraday/quote provider is configured, so intraday factors remain missing.
* Oracle Cloud ARM64 compatibility is unverified.