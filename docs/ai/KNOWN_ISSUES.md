# Known issues

## Development checkpoint blockers

Ranked admission trusts caller freshness and resets the daily entry cap per cycle. The incremental daily pipeline can apply a later split to earlier candles, applies one factor to the whole range and skips older gaps in resume mode. Backfilling an older row can replace the identity returned for a newer date. Dashboard coverage exposes the core counts but omits scored coverage percentage. Recorder capacity, authorized dataset intake and Oracle ARM64 remain open validation items.

[Independent checkpoint review](../testing/development-checkpoint-2027-01.md)


- The Dynamic Selection Shadow runs offline from cached daily evidence only: no intraday/quote provider is configured, so intraday factors are reported missing and excluded from scores; market direction and sector strength require operator-supplied evidence; and no chronological replay exists, so no profitability interpretation is supported. See [dynamic selection](../architecture/dynamic-selection.md#known-limitations).
- Cached daily and minute aggregates disagree for several pre-holdout sessions. See the evidence and reproduction prerequisites in [market data](../architecture/market-data.md#minute-reconciliation-investigation-phase-b).
- Independent PAPER completed through close on December 29 and exercised opening-range entry and exit. The maximum accepted-quote gap was 104.973 seconds, two simulated cutoff exits were recorded 185.714 ms after 15:05 IST, and the minimum measured API request interval was 6.485 seconds against 6.500 seconds configured. See the [December 29 closeout](../testing/dec-29-pre-merge.md#december-29-closeout-and-merge).
- Serial live scans can delay open-position quote observation by up to the modeled serial-scan gap (97.5 seconds at 14 symbols, 136.5 seconds at 20 symbols in the zero-latency scheduler model), and live `_evaluate_live_symbol` has no candle-age freshness threshold (health exposes `last_completed_candle_bar_at` without a limit). Fills and exits still require accepted fresh quotes, scans stop starting at 15:02 IST for a 15:05 deadline, and missing exit quotes force `incomplete` with the checkpoint retained. Proposed pacing/freshness improvements are documented but not implemented. See [Phase 5.5 performance](../testing/phase-5-5-performance.md).
- News Intelligence uses a curated 81-profile NSE universe and uncalibrated heuristic scores. Scheduled collection is blocked for all four built-in providers pending authorization. The optional loopback AI remains mock-tested. See [news architecture](../architecture/news-intelligence.md).
- Contract-note charges, some broker lifecycle cases and broader historical coverage remain pending. See [project status](../PROJECT_STATUS.md).
- The managed broker dashboard has a pre-existing error handler that references `sqlite3.Error` without importing `sqlite3`. The refactor preserves that source behavior. This was identified by static inspection.
- See the [baseline audit](../architecture/modular-monolith.md) for local test environment observations.
- PAPER recovery requires a valid same-date checkpoint, the original configuration and a session still before its configured close. Legacy reports and overnight positions require manual review. See the [Phase 5 review](../testing/phase-5-independent-review.md).
