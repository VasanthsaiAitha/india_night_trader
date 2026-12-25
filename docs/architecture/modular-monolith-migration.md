# Refactor migration report

See the [baseline audit](modular-monolith.md) and [rolling handoff](../ai/LAST_SESSION.md) for verification.

## Directory structure

| Baseline | Refactored |
| --- | --- |
| Flat Python modules at repository root | `backend/` owns application implementations, with compatibility modules at the original import or CLI paths |
| FastAPI routes and startup in `report_api.py` | `backend/main.py` composes the API, and `backend/api/routes/` owns HTTP route groups |
| Dashboard screens in `dashboard/src/` | `dashboard/src/features/` owns screens, `components/` owns shared controls and `services/` owns dashboard request headers |
| CLI diagnostics at repository root | Selected implementations in `scripts/diagnostics/` and `scripts/utilities/` retain original CLI entry points |
| Existing regression tests in `tests/` and `dashboard/e2e/` | Existing regression layout plus `tests/architecture/` and an offline CI workflow |
| Documentation and historical AI handoff | Task-based agent navigation in `docs/ai/`, with operational history retained |

## Module boundaries

```mermaid
flowchart TD
  UI[React dashboard] --> API[FastAPI routes and composition root]
  API --> PAPER[PAPER controller and engine]
  API --> RESEARCH[Discovery and historical research]
  API --> LIVE[Supervised live execution]
  RESEARCH --> HISTORY[Validated candles and ranking]
  PAPER --> HISTORY
  PAPER --> STRATEGY[Signal strategies]
  STRATEGY --> HISTORY
  PAPER --> REPORT[Report publication]
  LIVE --> RISK[Funding and policy]
  LIVE --> JOURNAL[SQLite journal]
  LIVE --> BROKER[Kotak gateway]
  API --> SESSION[Kotak session]
  SESSION --> BROKER
```

Strategies emit signals from candle data. PAPER execution consumes snapshots or signals and can use read-only prospective quotes. Supervised execution rechecks operator approval, risk and funding before any write through the gateway. The journal owns SQLite access and schema evolution. Shared calendar, money and checkout path logic live in core modules.

Python compatibility modules alias the implementation module so existing imports and mocks share state. CLI wrappers invoke the relocated implementation. The existing Windows launcher continues to target `report_api:app`. Configuration examples, report template and existing database/cache locations remain at their original paths.

## Original-to-new file migration

| Original | Implementation |
| --- | --- |
| `discovery.py` | `backend/market_data/discovery.py` |
| `historical_dashboard.py` | `backend/market_data/historical.py` |
| `live_market_data.py` | `backend/market_data/live_feed.py` |
| `market_data_cache.py` | `backend/market_data/cache.py` |
| `market_ranking.py` | `backend/market_data/ranking.py` |
| `paper_screen.py` | `backend/market_data/screening.py` |
| `quote_adapter.py` | `backend/market_data/quote_adapter.py` |
| `strategy.py` | `backend/strategies/registry.py` |
| `opening_range.py` | `backend/backtesting/opening_range.py` |
| `historical_opening_range.py` | `backend/backtesting/historical_opening_range.py` |
| `backtest.py` | `backend/backtesting/engine.py` |
| `compare_strategies.py` | `backend/backtesting/comparison.py` |
| `night_trader.py` | `backend/execution/paper/engine.py` |
| `paper_session.py` | `backend/execution/paper/session.py` |
| `paper_strategy_bridge.py` | `backend/execution/paper/strategy_bridge.py` |
| `paper_strategy_controller.py` | `backend/execution/paper/controller.py` |
| `accounting.py` | `backend/accounting/charges.py` |
| `live_execution.py` | `backend/execution/live/engine.py` |
| `margin_preview.py` | `backend/risk/margin_preview.py` |
| `mis_recovery.py` | `backend/execution/live/recovery.py` |
| `kotak_live.py` | `backend/brokers/kotak/client.py` |
| `kotak_session.py` | `backend/brokers/kotak/session.py` |
| `kotak_paper_feed.py` | `backend/brokers/kotak/paper_feed.py` |
| `kotak_quote_check.py` | `backend/brokers/kotak/quotes.py` |
| `report_api.py` | `backend/main.py` |
| `dashboard_backend.py` | `backend/api/dashboard.py` |
| `dashboard_orders.py` | `backend/api/orders.py` |
| `dashboard/src/Discovery.tsx` | `dashboard/src/features/paper-trading/Discovery.tsx` |
| `dashboard/src/PaperSessionControls.tsx` | `dashboard/src/features/paper-trading/PaperSessionControls.tsx` |
| `dashboard/src/PaperSessionSetup.tsx` | `dashboard/src/features/paper-trading/PaperSessionSetup.tsx` |
| `dashboard/src/CashEvidence.tsx` | `dashboard/src/features/live-trading/CashEvidence.tsx` |
| `dashboard/src/KotakSessionPanel.tsx` | `dashboard/src/features/live-trading/KotakSessionPanel.tsx` |
| `dashboard/src/LiveExecutionTest.tsx` | `dashboard/src/features/live-trading/LiveExecutionTest.tsx` |
| `dashboard/src/MisMargin.tsx` | `dashboard/src/features/live-trading/MisMargin.tsx` |
| `dashboard/src/SupervisedOrder.tsx` | `dashboard/src/features/live-trading/SupervisedOrder.tsx` |
| `dashboard/src/TradeReview.tsx` | `dashboard/src/features/live-trading/TradeReview.tsx` |
| `dashboard/src/StrategyIntelligence.tsx` | `dashboard/src/features/strategy-intelligence/StrategyIntelligence.tsx` |
| `dashboard/src/HistoricalData.tsx` | `dashboard/src/features/historical-data/HistoricalData.tsx` |
| `dashboard/src/report.ts` | `dashboard/src/features/reports/report.ts` |
| `dashboard/src/style.css` | `dashboard/src/styles/style.css` |
| `trace_historical_candles.py` | `scripts/diagnostics/trace_historical_candles.py` |
| `overnight_demo.py` | `scripts/utilities/overnight_demo.py` |

The former strategy module also provides `base.py`, `opening_range.py`, `momentum.py`, `vwap.py` and shared price calculations under `backend/strategies/`. The former live execution module contributed `backend/risk/{funding,policy}.py` and `backend/persistence/{live_journal,live_schema}.py`. The API split introduced `backend/api/{configuration,dependencies}.py` and the PAPER, supervised and research routers. The PAPER engine and strategy controller share `backend/reporting/paper.py`.

## Agent navigation

[AGENTS.md](../../AGENTS.md) is the entry point. [Task routing](../ai/TASK_ROUTING.md) identifies the first files and tests to read. The [file map](../ai/FILE_MAP.md) adds symbols. State and handoff pages link to their canonical sources. [The historical handoff](../AI_HANDOFF.md) remains available at its original path.

## Final verification

On December 24, 2026, 378 backend tests, 20 Playwright tests with one Edge worker, TypeScript and the Vite build passed. The four architecture tests also passed in isolation. OpenAPI matched 20 paths and 22 operations. Both ASGI import paths, default SQLite locations, bundled PAPER replay and loopback startup were verified. Both Windows launcher files matched the baseline byte-for-byte. The interactive launcher and hosted CI execution remain unverified. See the [test record](../testing/test-results.md).

## Initial agent context

For the Kotak authentication task, the measured initial selection is 5,988 characters and 684 whitespace-delimited words. It includes the 31-line `AGENTS.md`, documentation index introduction, project status and roadmap openings, one task-routing row and the broker-related file-map rows. Estimated reading cost is about 1,500–2,000 tokens, depending on the model tokenizer. This estimate excludes source and tests subsequently selected by task routing.

## Phase commits

| Commit | Phase |
| --- | --- |
| `fa07b14` | Baseline audit |
| `cd590e7` | Agent navigation |
| `d2cab32` | Paths and shared primitives |
| `cde2f74` | Market data and history |
| `37773fc` | Strategies and backtesting |
| `7e61aef` | PAPER execution and reporting |
| `9988a6b` | Accounting, risk, journal and supervised execution |
| `4ad333e` | Kotak adapters and API composition |
| `9a3a600` | Dashboard organization |
| `1505da5` | Offline CI, architecture checks and diagnostics |

## Next development task

Wire independent PAPER evaluation into the controller and verify its per-strategy books. The relocated bridge already validates evaluation modes and provides shared reporting. The [roadmap](../ROADMAP.md) records remaining trading verification separately.
