# File map

| Feature | File path | Responsibility | Main symbols |
| --- | --- | --- | --- |
| API | `backend/main.py` | Local FastAPI entry point | `app` |
| Dashboard services | `backend/api/dashboard.py` | PAPER and Kotak state | `DashboardPaper`, `DashboardKotak` |
| Broker session | `backend/brokers/kotak/session.py` | SDK session and recovery | `KotakSession`, `BrokerRequests` |
| Broker gateway | `backend/brokers/kotak/client.py` | Broker payload normalization and calls | `KotakGateway` |
| Discovery | `backend/market_data/discovery.py` | PAPER shortlist | `Discovery` |
| History | `backend/market_data/cache.py`, `backend/market_data/historical.py` | Candle storage and bounded pilot | `HistoricalCache`, `HistoricalJob` |
| Ranking | `backend/market_data/ranking.py` | Score and screen candidates | `MarketRanker` |
| Strategies | `backend/strategies/registry.py` | Signal contract and registry | `Signal`, `Strategy`, `load_strategy` |
| Backtesting | `backend/backtesting/engine.py`, `backend/backtesting/comparison.py` | Walk-forward research | `Backtester`, `DEFAULT_HOLDOUT_FROM` |
| PAPER | `backend/execution/paper/engine.py`, `backend/execution/paper/session.py` | Simulate fills and manage watcher | `PaperEngine`, `PaperSession` |
| Automated PAPER | `backend/execution/paper/strategy_bridge.py`, `backend/execution/paper/controller.py` | Signal decisions and worker | `DecisionEngine`, `StrategyPaperSessionController` |
| Live risk and execution | `backend/execution/live/engine.py`, `backend/api/orders.py` | Revalidate and reconcile approved actions | `SupervisedExecution`, `Policy`, `verified_cash` |
| Journal and accounting | `backend/execution/live/engine.py`, `backend/accounting/charges.py` | SQLite ledger and statement reconciliation | `Journal`, `estimate_charges` |
| Dashboard | `dashboard/src/main.tsx` | UI composition | `App` |
| Shared foundations | `backend/core/` | Paths, exchange calendar, atomic writes and money conversion | `ROOT`, `NSE_CALENDAR`, `atomic_write`, `paise` |
| Live journal | `backend/persistence/live_journal.py` | SQLite connect, schema migration, capital and order views | `Journal`, `LIVE_DB` |
| Funding and policy | `backend/risk/funding.py`, `backend/risk/policy.py` | Cash evidence, limits and MIS risk assessment | `verified_cash`, `Policy`, `mis_risk` |
| Dashboard features | `dashboard/src/features/` | PAPER, live trading, research and report contracts | `PaperSessionSetup`, `LiveExecutionTest`, `StrategyIntelligence`, `HistoricalData` |
| Offline utilities | `scripts/diagnostics/trace_historical_candles.py`, `scripts/utilities/overnight_demo.py` | Trace supplied candles and replay a synthetic demo | `main` |
| Dependency regression | `tests/architecture/test_boundaries.py` | Imports and path compatibility | `ArchitectureTests` |
