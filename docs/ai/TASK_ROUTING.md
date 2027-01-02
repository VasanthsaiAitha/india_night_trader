# Task routing

Start with the relevant row. Look up exact paths and symbols in the [file map](FILE_MAP.md).

| Task | Read first | Targeted tests |
| --- | --- | --- |
| Kotak authentication and recovery | Broker session, gateway and dashboard session service | `test_broker_recovery.py`, `test_dashboard_backend.py` |
| Funding or order limits | Live risk, accounting and dashboard order preview | `test_live_execution.py`, `test_margin_preview.py` |
| Momentum, VWAP or opening-range signals | Strategy registry and relevant signal implementation | `test_strategy.py`, `test_backtest.py` |
| PAPER execution | PAPER engine, bridge and controller | `test_engine.py`, `test_paper_strategy_bridge.py`, `test_paper_strategy_session.py` |
| PAPER entry validation shadow | Entry evidence observer, controller checkpoint, research journal and dashboard | `test_entry_validation_shadow.py`, `test_strategy_research_api.py`, `strategy-research.spec.ts` |
| Historical data and discovery | Cache, historical pilot, ranking and discovery | `test_market_data_cache.py`, `test_historical_coverage.py`, `test_discovery.py` |
| Dynamic stock selection shadow | `backend/market_data/dynamic_scan.py`, `backend/analytics/dynamic_selection_shadow.py`, `backend/api/routes/dynamic_selection.py`, `dashboard/src/features/dynamic-selection` | `test_dynamic_selection.py`, `test_entry_validation_shadow.py`, `tests/architecture/test_boundaries.py` |
| Ranked admission, daily pipeline, staged scanning | `backend/analytics/ranked_admission_shadow.py`, `backend/market_data/daily_pipeline.py`, `backend/market_data/staged_scanner.py` | `test_ranked_admission_and_pipeline.py`, `test_dynamic_selection.py`, `tests/architecture/test_boundaries.py` |
| TejHQ watchlist pilot | `backend/market_data/providers/pilot.py`, `backend/market_data/providers/tejhq_provider.py`, `backend/api/routes/market_data.py` | `test_provider_integration.py`, `market-data-health.spec.ts` |
| Supervised execution | Live execution, gateway and dashboard order confirmation | `test_live_execution.py`, `supervised-orders.spec.ts` |
| Accounting | Charge and reconciliation functions, journal | `test_accounting.py`, `test_live_execution.py` |
| Reporting | PAPER report producer, API and dashboard report consumer | `test_report_api.py`, `paper-report.spec.ts` |
| Strategy research platform | Independent/shared PAPER portfolios, Decimal analytics, research journal, morning reports, API and dashboard | `test_independent_portfolios.py`, `test_strategy_research_analytics.py`, `test_strategy_research_journal.py`, `test_strategy_morning_report.py`, `test_strategy_research_api.py`, `strategy-research.spec.ts` |
| Dashboard | Relevant feature and API route | Corresponding spec in `dashboard/e2e` |
| Research API and browser integration | Research routes, service and real-backend fixture | `strategy-research-integration.spec.ts` |

| PAPER process restart | Checkpoint persistence, controller startup and quote validation | `test_paper_checkpoint.py`, `test_live_market_data.py` |

| Dashboard restart or financial metrics | PAPER checkpoint, research analytics and browser fixture | `paper-recovery.spec.ts`, `test_strategy_research_analytics.py` |
| Breaking news intelligence | News providers, persistence, matching, classification/scoring, research and API under `backend/news`, `backend/persistence/news_*`, `backend/api/routes/news.py`, and `dashboard/src/features/news-intelligence` | `test_news_providers.py`, `test_news_persistence.py`, `test_news_matching.py`, `test_news_intelligence.py`, `test_news_service.py`, `test_news_research.py`, `test_news_api.py`, `test_news_quality.py`, `news-intelligence.spec.ts`, `tests/architecture/test_boundaries.py` |
| Market and sector intelligence | `backend/analytics/intelligence_common.py`, `backend/analytics/market_intelligence.py`, `backend/analytics/sector_intelligence.py`, `backend/analytics/stock_relative_strength.py`, `backend/analytics/strategy_compatibility.py`, `backend/analytics/market_sector_scanner.py`, `backend/api/routes/market_sector_intelligence.py`, `dashboard/src/features/market-sector-intelligence` | `test_market_intelligence.py`, `test_sector_intelligence.py`, `test_stock_relative_strength.py`, `test_strategy_compatibility.py`, `test_market_sector_scanner.py`, `tests/architecture/test_boundaries.py` |
