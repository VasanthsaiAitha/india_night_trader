# Known issues

- Cached daily and minute aggregates disagree for several pre-holdout sessions. See the evidence and reproduction prerequisites in [market data](../architecture/market-data.md#minute-reconciliation-investigation-phase-b).
- Opening-range entry/exit and completion through market close remain unverified in prospective live PAPER. See [strategy validation](../testing/strategy-validation.md).
- Independent PAPER portfolios remain pending live-market verification. Recorded-session views, exports, setup inputs and a browser-driven process restart have real-backend offline coverage. Nine synthetic full-day market regimes and a short four-size synthetic resource profile pass offline; long-duration resource behavior remains pending. See [strategy research](../architecture/strategy-research.md) and [test results](../testing/test-results.md).
- Contract-note charges, some broker lifecycle cases and broader historical coverage remain pending. See [project status](../PROJECT_STATUS.md).
- The managed broker dashboard has a pre-existing error handler that references `sqlite3.Error` without importing `sqlite3`. The refactor preserves that source behavior. This was identified by static inspection.
- See the [baseline audit](../architecture/modular-monolith.md) for local test environment observations.
- PAPER recovery requires a valid same-date checkpoint, the original configuration and a session still before its configured close. Legacy reports and overnight positions require manual review. See the [Phase 5 review](../testing/phase-5-independent-review.md).
