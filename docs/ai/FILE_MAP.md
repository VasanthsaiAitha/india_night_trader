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
| Strategy research platform | `backend/execution/paper/independent.py`, `backend/execution/paper/independent_session.py`, `backend/analytics/strategy_research.py`, `backend/persistence/research_journal.py`, `backend/persistence/research_schema.py`, `backend/reporting/strategy_morning.py`, `backend/research/models.py`, `backend/research/service.py`, `backend/api/routes/strategy_research.py` | Isolated per-strategy PAPER portfolios, Decimal metrics, research SQLite journal, 15-section reports and read/control API | `INDEPENDENT_PORTFOLIO_DEFAULTS`, `IndependentPaperSession`, `compute_metrics`, `compare_portfolios`, `ResearchJournal`, `build_morning_report`, `ResearchService` |
| Supervised execution | `backend/execution/live/engine.py`, `backend/api/orders.py` | Revalidate and reconcile approved actions | `SupervisedExecution` |
| Accounting | `backend/accounting/charges.py` | Charge estimates and statement reconciliation | `estimate_charges`, `record_statement_charges` |
| Dashboard | `dashboard/src/main.tsx` | UI composition | `App` |
| Shared foundations | `backend/core/` | Paths, exchange calendar, atomic writes and money conversion | `ROOT`, `NSE_CALENDAR`, `atomic_write`, `paise` |
| Live journal | `backend/persistence/live_journal.py` | SQLite connect, schema migration, capital and order views | `Journal`, `LIVE_DB` |
| Funding and policy | `backend/risk/funding.py`, `backend/risk/policy.py` | Cash evidence, limits and MIS risk assessment | `verified_cash`, `Policy`, `mis_risk` |
| Dashboard features | `dashboard/src/features/` | PAPER, live trading, research and report contracts | `PaperSessionSetup`, `LiveExecutionTest`, `StrategyIntelligence`, `HistoricalData` |
| Strategy Research UI | `dashboard/src/features/strategy-research/`, `dashboard/e2e/strategy-research.spec.ts` | Eight-panel research dashboard (config, monitor, comparison, analytics, trades/explain, sessions, market-data health) | `StrategyResearch`, `StrategyConfigPanel`, `LiveStrategyMonitor`, `ResearchComparison`, `VisualAnalytics`, `TradeExplorer`, `SessionExplorer`, `MarketDataHealthPanel` |
| Strategy research tests | `tests/test_independent_portfolios.py`, `tests/test_strategy_research_analytics.py`, `tests/test_strategy_research_journal.py`, `tests/test_strategy_morning_report.py`, `tests/test_strategy_research_api.py` | Offline coverage of independent portfolios, Decimal analytics, persistence, reports and API | `IndependentConfigTests`, `IndependentSessionTests`, `IndependentControllerTests`, `ComputeMetricsTests`, `ComparePortfoliosTests`, `MorningReportBuilderTests`, `StrategyResearchApiTests` |
| Offline utilities | `scripts/diagnostics/trace_historical_candles.py`, `scripts/utilities/overnight_demo.py` | Trace supplied candles and replay a synthetic demo | `main` |
| PAPER operational utilities | `scripts/utilities/check_paper_readiness.py`, `scripts/utilities/soak_paper.py`, `scripts/utilities/simulate_paper_pacing.py`, `scripts/utilities/fault_campaign_paper.py` | Offline readiness probe, wall-clock synthetic soak, deterministic pacing model and combined synthetic fault campaign | `main`, `run_scenario`, `validate_result` |
| Dependency regression | `tests/architecture/test_boundaries.py` | Imports and path compatibility | `ArchitectureTests` |
| Real research browser regression | `dashboard/e2e/strategy-research-integration.spec.ts` | Compare synthetic controller-derived SQLite evidence with actual API and exports | `research_replay.py` fixture |
| Breaking news intelligence (backend) | `backend/news/__init__.py`, `backend/news/config.py`, `backend/news/providers.py`, `backend/news/text.py`, `backend/news/matching.py`, `backend/news/grouping.py`, `backend/news/classification.py`, `backend/news/scoring.py`, `backend/news/ai.py`, `backend/news/formatting.py`, `backend/news/research.py`, `backend/news/service.py` | Free RSS providers, sanitization, deterministic matching/classification/scoring, optional loopback AI, look-ahead-safe research and service orchestration | `NewsSettings`, `NewsHTTPFetcher`, `parse_feed`, `SymbolMatcher`, `DEFAULT_UNIVERSE`, `classify_event`, `compute_scores`, `aggregate_events_for_symbol`, `LocalHTTPAnalyzer`, `ResearchService`, `NewsService` |
| News persistence | `backend/persistence/news_schema.py`, `backend/persistence/news_journal.py` | Isolated `output/news/news.sqlite3` schema, dedupe, corrections, provider/run/import audit and research queries | `SCHEMA`, `NewsJournal` |
| News API | `backend/api/routes/news.py`, `backend/main.py` | Authenticated `/api/news/*` surface, error mapping, no-store responses and lifespan wiring | `news_status`, `news_feed`, `news_event_detail`, `news_summary`, `news_refresh`, `news_import`, `news_research_events`, `news_research_symbol` |
| News dashboard and browser | `dashboard/src/features/news-intelligence/`, `dashboard/e2e/news-intelligence.spec.ts` | `NEWS INTELLIGENCE` view with overview, provider health, symbol conflicts, feed filters, event explanation and point-in-time research | `NewsIntelligence` |
| Breaking news tests | `tests/news_helpers.py`, `tests/test_news_providers.py`, `tests/test_news_persistence.py`, `tests/test_news_matching.py`, `tests/test_news_intelligence.py`, `tests/test_news_service.py`, `tests/test_news_research.py`, `tests/test_news_api.py`, `tests/test_news_quality.py` | Offline coverage of feeds/parsing, SQLite persistence, matching, classification/scoring, service/refresh/import, look-ahead research and authenticated API | `NewsTestCase` helpers; `*Tests` classes |

| PAPER checkpoint recovery | `backend/execution/paper/checkpoint.py`, `tests/test_paper_checkpoint.py` | Durable books, risk counters, process ownership and restart | `PaperCheckpoint`, `save_books`, `restore_books` |

| Dashboard crash recovery | `dashboard/e2e/paper-recovery.spec.ts`, `dashboard/e2e/fixtures/recovery_backend.py` | Browser start, real backend process kill, restart and finance display verification | `launch`, `run` |
