# System overview

```mermaid
flowchart LR
  UI["React dashboard"] --> API["Loopback FastAPI"]
  API --> PAPER["Python paper watcher"]
  API --> SESSION["In-memory Kotak session"]
  SESSION --> KOTAK["Kotak Neo API"]
  SESSION --> FEED["REST depth paper snapshots"]
  WS["Standalone Kotak WebSocket adapter"] --> PAPER
  FEED --> PAPER
  PAPER --> STATE[("Paper SQLite")]
  PAPER --> REPORT["JSON and HTML reports"]
  REPORT --> API
  CLI["Supervised terminal"] --> KOTAK
  CLI --> LIVE[("Live execution journal")]
  API --> REVIEW["Single-use order review"]
  REVIEW --> SESSION
  SESSION --> LIVE
  API --> SETUP[("Browser paper settings")]
  LIVE --> API
```

Python runs the paper engine, replay, Kotak SDK integration and FastAPI endpoints. Uvicorn serves the local API. React 19, TypeScript and Vite provide the dashboard. Playwright covers browser workflows. The Kotak dependency is pinned to `kotakneoapi==3.0.13`. The paper engine stores currency in integer paise. Live broker amounts use Decimal and decimal text. The terminal and dashboard share a journal and an exclusive broker-session ownership lock, so disconnect the dashboard before a terminal order workflow.

| Component | Entry point |
|---|---|
| Replay, watch and report | `night_trader.py` |
| Browser-managed paper worker and broker session | `backend.main:app` (legacy `report_api:app`), `backend/api/dashboard.py`, `backend/execution/paper/session.py` |
| Independent external WebSocket feed | `kotak_quote_check.py`, `kotak_paper_feed.py`, `quote_adapter.py` |
| Supervised real execution and broker session | `dashboard_orders.py`, `accounting.py`, `live_test.py`, `live_execution.py`, `kotak_live.py`, `kotak_session.py` |
| Dashboard | `dashboard/src/main.tsx`, paper setup and controls, live execution and Kotak session panels |
| Strategy research | `opening_range.py`, `historical_opening_range.py`, `trace_historical_candles.py` |
| Strategy research platform | `backend/research/service.py`, `backend/analytics/strategy_research.py`, `backend/persistence/research_journal.py`, `backend/reporting/strategy_morning.py`, `backend/api/routes/strategy_research.py` | Independent/shared PAPER portfolios, Decimal analytics, SQLite research journal, 15-section morning reports and read/control API; dashboard `STRATEGY RESEARCH` section. See [strategy research](strategy-research.md). |
| Automated PAPER strategy and live validation | `paper_strategy_bridge.py`, `paper_strategy_controller.py`, `live_market_data.py` (read-only consumer-key 1-minute bars and quotes; no sign-in or order endpoints) |
| Breaking news intelligence | `backend/news/providers.py`, `backend/news/service.py`, `backend/news/research.py`, `backend/persistence/news_journal.py`, `backend/api/routes/news.py` | Research-only news ingestion from verified free RSS feeds, isolated `output/news/news.sqlite3` storage, deterministic symbol matching/classification/scoring, optional loopback-only AI (mock-tested only) and look-ahead-safe point-in-time research. Not connected to strategies or execution; dashboard `NEWS INTELLIGENCE` section. See [news intelligence](news-intelligence.md). |

## Local API

The read-only `/api/market-data/*` dashboard routes report the isolated TejHQ pilot and process-local provider request state. They use the standard dashboard control header and loopback origin checks. [Market data architecture](market-data.md#tejhq-historical-watchlist-pilot)

| Method and route | Behavior |
|---|---|
| GET `/api/report` | Read generated paper report. Returns 503 when missing or temporarily inaccessible. |
| GET `/api/session` | Paper watcher state and browser-managed paper capital; includes strategy status, data/quote sources, scan counts and live PAPER verification per strategy for automated sessions. |
| POST `/api/session/{action}` | Start, pause, resume or stop the paper watcher. Requires the local paper control header. |
| GET, POST `/api/dashboard/paper` | Read or save the browser-managed paper configuration. |
| GET `/api/dashboard/kotak` | Session metadata, last funds snapshot and current live allocation. |
| POST `/api/dashboard/kotak/{action}` | Sign in, refresh, disconnect, request a fresh quote or save a budget. Actions are `signin`, `refresh`, `disconnect`, `quote` and `budget`. The first and last accept JSON with `totp` and `budget` respectively. |
| POST `/api/dashboard/orders/preview` | Review product, action and applicable limit or order ID. Returns a 45-second challenge. |
| POST `/api/dashboard/orders/confirm` | Consume preview_id and typed confirmation once. Revalidate and reconcile the exact action. |
| POST `/api/dashboard/statements` | Match operator-entered statement charges and signed net to completed CNC or dated MIS fills. Local journal update only. |
| GET `/api/live-test` | Sanitized journal, holdings, positions, fills and health. |
| POST `/api/live-test/halt` | Persist the emergency stop latch. |
| POST `/api/live-test/orders/{order_id}/request-cancel` | Save cancellation intent for an eligible open order. Broker cancellation requires a separate confirmed action. |
| `/api/strategy-research/*` | 17 paths / 19 operations for strategy configuration, live/persisted portfolio monitoring, Decimal metrics/comparison, equity history, trades/explain, signals, rejections, historical sessions, market-data health and 15-section JSON/CSV/HTML morning report exports/downloads. PAPER-only; reuses dashboard access controls; never a broker order path. See [strategy research](strategy-research.md). |
| `/api/news/*` | 8 paths: read-only GET `/api/news/status`, `/api/news/feed`, `/api/news/events/{event_id}`, `/api/news/summary`, `/api/news/research/events`, `/api/news/research/symbols/{symbol}` (never contact providers), plus explicit POST `/api/news/refresh` (cooldown 429/conflict 409) and operator-authorized POST `/api/news/import` (`authorized: true`). Reuses dashboard loopback/header/origin checks and returns `Cache-Control: no-store`. Research context only; see [news intelligence](news-intelligence.md). |

Browser configuration and broker endpoints require the dashboard control header and loopback. Their POST actions also require the same origin. Local live control POST routes require the live-test control header. The default API bind is loopback in the documented launch command. Order previews and confirmations require an armed backend and an authenticated dashboard session.

See [database schema](database-schema.md), [session management](session-management.md) and the [package migration and dependency diagram](modular-monolith-migration.md).

Research morning report export summaries return an ordered list of 15 section identifiers through the `section_id` field. See the [research API](strategy-research.md#api-apistrategy-research).

The research metrics response includes holding seconds, win and loss streaks, average realized R, capital utilization and daily loss-limit usage. Persisted research trades may include `planned_risk_paise`. See [Strategy Research financial metric definitions](strategy-research.md#remaining-financial-metrics).
