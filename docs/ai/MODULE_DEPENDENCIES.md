# Module dependencies

See the [dependency diagram and migration map](../architecture/modular-monolith-migration.md) for the package layout.

| Caller | Main dependencies and interfaces |
| --- | --- |
| API routes | HTTP access checks and domain services. `backend.main:app` composes the routers. |
| Strategies | Market candle values and core time. `Strategy` emits `Signal` values and `load_strategy()` resolves a registered name. |
| Backtesting | Cached historical candles, point-in-time bounds, signal contracts and charge estimates. |
| PAPER execution | Validated candles, strategies, report publishing, the read-only quote provider and isolated per-strategy books (`IndependentPaperSession` reuses `DecisionEngine`/`StrategySignalFeed` with one frozen quote snapshot). |
| Strategy research | PAPER reports, research journal, Decimal analytics and 15-section reporting. The API routes reuse dashboard access controls and never import broker or order code; `backend.research` and `backend.analytics` reach no broker/API modules. |
| Breaking news intelligence | Standard library, `httpx`, core time/paths and its own SQLite journal (`NewsJournal`). `backend/news` imports no trading (`strategies`, `execution`, `brokers`, `risk`, `accounting`) or HTTP (`fastapi`, `backend.api`) modules; trading packages never import `backend.news`; `backend.api.routes.news` reuses dashboard access checks. News output is research context only and never feeds strategies, risk controls or orders. |
| Supervised execution | Risk policy, funding validation, journal and Kotak gateway. `SupervisedExecution` owns the authorization and write flow. |
| Persistence | Existing SQLite schema and migration statements. `Journal` supplies transactions and accounting views; `ResearchJournal` stores deduplicated PAPER research records and export metadata in a separate database. |
| Core | Standard-library time, paths, file publication and paise conversion. |

Keep HTTP imports out of domain code. Keep broker authentication, broker write adapters and supervised execution out of PAPER and strategy imports. The architecture suite enforces the critical dependencies and legacy entry-point identity. Review changes touching authorization, verified cash, calendar, holdout, or storage paths.
- The real-browser research fixture seeds the PAPER controller from synthetic candles. The React dashboard reads the real FastAPI research routes and isolated SQLite journal.

The PAPER controller owns checkpoint writes. Recovery state and the owner lease live in the session output directory independently of research history and supervised execution.

The finance dashboard reads Decimal analytics from the research API. The PAPER entry engine captures the planned risk, the checkpoint preserves it across restart, and the research journal projects the optional value into trade history.

The news intelligence module stores research-only external headlines in a separate `output/news/news.sqlite3` journal. Its optional AI analyzer only accepts loopback endpoints and stores supplementary evidence; deterministic classification/scoring and all trading behavior remain independent of AI and news. The architecture suite verifies that news and trading packages remain decoupled.
