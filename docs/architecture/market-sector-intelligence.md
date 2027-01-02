# Market and Sector Intelligence (Phase 1-6)

Research-only shadow engine that evaluates overall market conditions, sector
performance and individual stock strength before recommending trading
opportunities. Implemented as a deterministic, optional, research-only shadow
engine: PAPER only, disabled by default, no AI or LLM dependency, no external
market downloads, no broker contact, no real orders.

## Objectives

Enable the application to evaluate:

* overall market conditions (direction, NIFTY 50, BANK NIFTY, INDIA VIX,
  breadth, advance/decline, momentum, gaps, volatility)
* sector performance (momentum, relative performance vs NIFTY, breadth,
  volatility, rankings)
* individual stock relative strength (vs NIFTY, vs sector, relative volume,
  trend consistency, volatility-adjusted strength, liquidity, transaction costs)
* strategy-condition compatibility (ORB, Momentum, VWAP)
* dynamic scanner integration across four research modes

All rules are research hypotheses. `NO SUITABLE STRATEGY` and `NO SUITABLE
STOCKS` are valid outcomes. Nothing is fabricated: missing or stale evidence
yields absence.

## Components

| Module | Responsibility |
| --- | --- |
| `backend/analytics/intelligence_common.py` | Shared deterministic helpers (EMA, rate of change, volatility, bands, advance/decline, scoring) |
| `backend/analytics/market_intelligence.py` | Phase 1 — `MarketIntelligenceEngine`: market direction, NIFTY/BANKNIFTY/VIX conditions, breadth, volatility classification |
| `backend/analytics/sector_intelligence.py` | Phase 2 — `SectorIntelligenceEngine`: dated sector membership, official vs calculated proxies, momentum, rankings, relative vs NIFTY, breadth |
| `backend/analytics/stock_relative_strength.py` | Phase 3 — `StockRelativeStrengthEngine`: per-stock vs NIFTY/sector strength, relative volume, trend, volatility-adjusted strength, liquidity, transaction costs |
| `backend/analytics/strategy_compatibility.py` | Phase 4 — `StrategyCompatibilityEngine`: ORB/Momentum/VWAP suitability under market conditions, volatility overlay |
| `backend/analytics/market_sector_scanner.py` | Phase 5 — `MarketSectorScanner`: four-mode scanner comparison (baseline / market / sector / combined), promotions, displacements, ranking changes, missing evidence |
| `backend/api/routes/market_sector_intelligence.py` | Phase 6 — authenticated `/api/dashboard/market-sector-intelligence/*` routes (status, run, scan) |
| `dashboard/src/features/market-sector-intelligence/MarketIntelligence.tsx` | Market Intelligence dashboard page |
| `tests/test_market_intelligence.py` | Phase 1 synthetic regressions |
| `tests/test_sector_intelligence.py` | Phase 2 synthetic regressions |
| `tests/test_stock_relative_strength.py` | Phase 3 synthetic regressions |
| `tests/test_strategy_compatibility.py` | Phase 4 synthetic regressions |
| `tests/test_market_sector_scanner.py` | Phase 5 synthetic regressions |

## Phase 1 — Market Intelligence

Supported evidence: NIFTY 50, BANK NIFTY, INDIA VIX, market breadth,
advance/decline ratio, index momentum, opening gaps, trend direction,
historical volatility.

Classifies market conditions as:

* Strong bullish
* Bullish
* Sideways
* Bearish
* Strong bearish
* Insufficient evidence

Volatility is classified separately (Low / Normal / Elevated / High / Extreme /
Insufficient evidence) and never conflated with direction.

Every index contribution is evidence-gated: a stale or missing index is
reported as unavailable, and the overall condition falls back to
`Insufficient evidence` when NIFTY 50 evidence is absent.

## Phase 2 — Sector Intelligence

Supports Banking, IT, Pharmaceuticals, Automobile, FMCG, Metals, Energy,
Infrastructure, Realty and Financial services.

Calculates sector momentum, relative performance against NIFTY, breadth,
volatility and sector rankings.

Uses **dated sector membership**: a symbol counts in a sector only when its
membership row covers the evaluation date (point-in-time, no look-ahead).
Distinguishes **official indices** (NIFTY BANK, NIFTY IT, ...) from
**calculated proxies** (equal-weighted rebased series from a fixed, dated member cohort), which are
reported explicitly as `calculated`/`is_proxy`. Never fabricates unavailable
data: a sector without an official index or enough member evidence is marked
unavailable.

## Phase 3 — Stock Relative Strength

Calculates where evidence exists:

* Stock versus NIFTY performance (same momentum window, matching timestamps)
* Stock versus sector performance
* Relative volume (last vs average)
* Trend consistency (fraction of up days)
* Volatility-adjusted strength (momentum / volatility)
* Liquidity (average volume score)
* Transaction costs (modeled round-trip bps)

Matching timestamps and comparable periods are enforced. Composite score is
computed only over available factors; missing evidence is reported.

## Phase 4 — Strategy Compatibility

Evaluates market-condition compatibility for ORB, Momentum and VWAP, with
explainable suitability assessments. All rules are research hypotheses. A
volatility overlay can block a strategy (e.g. Momentum blocked at Extreme
volatility). `NO SUITABLE STRATEGY` is a valid outcome.

## Phase 5 — Dynamic Scanner Integration

Integrates with the existing dynamic stock selection scanner
(`DynamicScanner`). Ranked admission remains a separate replay over timestamped signal cycles. The daily comparison does not generate admission events. Compares four independent
research modes over the same universe and budget:

* A. Existing baseline ranking (no market/sector evidence)
* B. Market intelligence only
* C. Sector intelligence only
* D. Combined market and sector intelligence

Shows promotions, displacements, ranking changes, missing evidence and
rejection reasons per mode. Preserves original trading decisions: the shadow
comparison never touches the baseline PAPER session, trades, positions, risk
limits or orders.

## Phase 6 — Dashboard

A Market Intelligence page displays:

* Market direction (condition)
* NIFTY and BANK NIFTY conditions
* INDIA VIX
* Sector strength heatmap (official vs calculated proxy)
* Market breadth (advances / declines / ratio)
* Strongest and weakest sectors
* Stock relative strength
* Strategy compatibility
* Data freshness and coverage
* Shadow comparisons (four-mode scan)

Registered backend routes and mounted frontend. No placeholder endpoints or
fabricated values.

## Safety properties

* Disabled by default: nothing runs unless the operator explicitly confirms
  `research_only_confirmed`.
* PAPER research only: no broker contact, no external downloads, no orders.
* The market-data, strategies, execution, brokers, risk and analytics trading
  packages do not import the intelligence modules; the intelligence modules
  import only `backend.core`, `backend.market_data.cache` and
  `backend.accounting.charges` (read-only).
* Dynamic scan scores use a 0–100 scale. Stock strength uses a signed score and a fixed factor denominator so dropping a factor cannot increase the composite. These are uncalibrated research hypotheses.

## Acceptance audit

PR #4 merged at `b389349`. The intelligence branch originally started at `6c7f877`, where the 35 TejHQ tests had yet to be introduced. The original arithmetic was 808 + 52 = 860. After retaining the original work in a stash and fast-forwarding the branch, the final offline suite passed all 896 tests (843 baseline + 52 original intelligence methods + 1 mounted-route regression). Headless Edge passed all 40 tests. [Verification results](../testing/test-results.md#market-and-sector-intelligence-acceptance)

The status request returns the disabled research state without running a scan. Both POST routes require explicit confirmation and a completed pre-holdout date. The dated comparison uses local evidence for market direction and sector momentum. The four modes reuse the same provider observations. The baseline uses existing scanner normalization; sector modes reserve the sector factor weight if a candidate lacks that evidence. Market direction is a uniform long-only factor across the universe, so it can change threshold admission without changing order by itself. The combined mode applies each factor once. Ranked-admission replay still requires timestamped signal arrivals, strategy events and position evidence.

Breadth uses matched consecutive exchange sessions and a signed net advance fraction. Relative returns require matching dated windows. CAGR or intraday timing cannot be inferred from these closes. The EMA window, directional thresholds, volatility bands, equal-weight proxy, factor weights and strategy compatibility rules are research hypotheses. INDIA VIX is quoted in annualized percentage points and contributes to the separate volatility classification. Scanner fee and spread calculations retain the existing implementation. Stock-strength cost bps are a displayed model assumption. The route reads existing cache prices without applying a second split adjustment; a consistently adjusted input series with recorded provenance is still required for real comparative research across corporate-action dates.

### Scoring hypotheses and synthetic comparison

The default trend is a 20-session EMA, momentum spans five sessions and historical volatility is the 20-return population standard deviation. Opening gaps reach their directional factor cap at 25 bps. NIFTY trend, momentum and gap carry weights of 0.25, 0.20 and 0.10. BANK NIFTY trend and net breadth carry 0.15 and 0.20. The directional composite normalizes the available directional weights. INDIA VIX bands use 13, 18, 25 and 35 points, with the more severe of the VIX and realized-volatility bands reported. The directional bands use ±0.20 and ±0.60. The dynamic scanner applies one 0.10 market factor and one 0.05 sector factor when enabled. These thresholds and the ORB, Momentum and VWAP compatibility matrix need independent research calibration.

The synthetic scanner probe used the same three candidates and 1,000 INR budget for all modes. The market fixture was bullish. The two assigned sector returns were +2% for Energy and −2% for IT.

| Mode | CHEAP-EQ | RICH-EQ | MID-EQ |
| --- | ---: | ---: | ---: |
| Baseline | 62.6858 | 59.3339 | 59.2847 |
| Market only | 67.0757 | 64.1182 | 64.0747 |
| Sector only | 65.0180 | 55.6256 | 55.5794 |
| Combined | 68.9049 | 60.5561 | 60.5150 |

RICH-EQ has no sector assignment. The sector-only score fell from its baseline rather than improving from an omitted factor. A regression appends a later daily snapshot to an input and compares all four results against the original scan.

## Local data and access gates

| Input | Observed locally | Authorized preparation path |
| --- | --- | --- |
| NIFTY 50, BANK NIFTY and INDIA VIX | No matching index rows in the inspected historical cache. | Obtain licensed dated index closes and an authorized historical identity mapping. Import with the existing local historical dataset workflow. |
| Sector indices | No matching NSE index rows. | Use the same licensed local index workflow, with a separate series for each sector. |
| Historical sector membership | No verified membership input was found for this run. | Provide dated classifications from an authorized archive, with the actual effective intervals and known-at evidence. Paste the dated mapping into the dashboard. |
| NSE equity master | Snapshots dated December 10, 28 and 31, 2026 exist. All postdate the December 3 research cutoff. | Supply an authorized master archived on or before the analysis date, named `YYYY-MM-DD.json`. |
| Daily equity prices | 2,348 daily rows in the inspected local cache. Coverage is partial. | Use an authorized, consistently adjusted local dataset. The separate TejHQ pilot remains disabled pending source rights. |
| Intraday market data | 1,772 minute rows in the same cache. Session completeness and index coverage are unverified. | Import an authorized timestamped local capture if an intraday study is needed. The current comparator uses daily evidence. |

Set `NIGHT_TRADER_INTELLIGENCE_CACHE` to an isolated authorized historical cache and `NIGHT_TRADER_INTELLIGENCE_MASTER_ROOT` to the directory of dated instrument snapshots before starting the local backend. No approved capture is needed to run synthetic verification. The historical dataset workflow and the TejHQ pilot have independent authorization and provenance requirements. [Historical dataset workflow](../guides/historical-dataset-research.md) · [TejHQ pilot guide](../guides/market-data-pilot.md)
