# File map

| Feature | File path | Responsibility | Main symbols |
| --- | --- | --- | --- |
| API | `report_api.py` | Local FastAPI entry point | `app` |
| Dashboard services | `dashboard_backend.py` | PAPER and Kotak state | `DashboardPaper`, `DashboardKotak` |
| Broker session | `kotak_session.py` | SDK session and recovery | `KotakSession`, `BrokerRequests` |
| Broker gateway | `kotak_live.py` | Broker payload normalization and calls | `KotakGateway` |
| Discovery | `backend/market_data/discovery.py` | PAPER shortlist | `Discovery` |
| History | `backend/market_data/cache.py`, `backend/market_data/historical.py` | Candle storage and bounded pilot | `HistoricalCache`, `HistoricalJob` |
| Ranking | `backend/market_data/ranking.py` | Score and screen candidates | `MarketRanker` |
| Strategies | `backend/strategies/registry.py` | Signal contract and registry | `Signal`, `Strategy`, `load_strategy` |
| Backtesting | `backend/backtesting/engine.py`, `backend/backtesting/comparison.py` | Walk-forward research | `Backtester`, `DEFAULT_HOLDOUT_FROM` |
| PAPER | `backend/execution/paper/engine.py`, `backend/execution/paper/session.py` | Simulate fills and manage watcher | `PaperEngine`, `PaperSession` |
| Automated PAPER | `backend/execution/paper/strategy_bridge.py`, `backend/execution/paper/controller.py` | Signal decisions and worker | `DecisionEngine`, `StrategyPaperSessionController` |
| Live risk and execution | `live_execution.py`, `dashboard_orders.py` | Revalidate and reconcile approved actions | `SupervisedExecution`, `Policy`, `verified_cash` |
| Journal and accounting | `live_execution.py`, `accounting.py` | SQLite ledger and statement reconciliation | `Journal`, `estimate_charges` |
| Dashboard | `dashboard/src/main.tsx` | UI composition | `App` |
| Shared foundations | `backend/core/` | Paths, exchange calendar, atomic writes and money conversion | `ROOT`, `NSE_CALENDAR`, `atomic_write`, `paise` |
