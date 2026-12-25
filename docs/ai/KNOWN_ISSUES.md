# Known issues

- Cached daily and minute aggregates disagree for several pre-holdout sessions. See the evidence and reproduction prerequisites in [market data](../architecture/market-data.md#minute-reconciliation-investigation-phase-b).
- Opening-range entry/exit and completion through market close remain unverified in prospective live PAPER. See [strategy validation](../testing/strategy-validation.md).
- Independent PAPER strategy portfolios, Strategy Research live API flows and the Strategy Research dashboard against a real running backend remain pending live/browser verification (the UI currently has mocked-API Playwright coverage). See [strategy research](../architecture/strategy-research.md) and [test results](../testing/test-results.md).
- Contract-note charges, some broker lifecycle cases and broader historical coverage remain pending. See [project status](../PROJECT_STATUS.md).
- The managed broker dashboard has a pre-existing error handler that references `sqlite3.Error` without importing `sqlite3`. The refactor preserves that source behavior. This was identified by static inspection.
- See the [baseline audit](../architecture/modular-monolith.md) for local test environment observations.
