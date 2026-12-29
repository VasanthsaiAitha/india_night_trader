# Architecture

See the [system diagram and API contracts](../architecture/system-overview.md) and [module dependencies](MODULE_DEPENDENCIES.md).

Market data feeds validated candles into ranking and signal generation. A PAPER controller sends signals to its simulated decision engine and publishes a report for the dashboard. In `independent` evaluation mode each strategy has its own `DecisionEngine` book sharing one frozen quote snapshot, and reports persist to the separate research journal; `shared` remains the default. A supervised live action starts with operator preview and confirmation. Execution revalidates date, funds, risk and session before the Kotak gateway calls the broker. Reconciliation records broker outcomes in the journal.

See the [strategy research platform architecture](../architecture/strategy-research.md), the [breaking news intelligence architecture](../architecture/news-intelligence.md) and the [package diagram and migration map](../architecture/modular-monolith-migration.md).

Breaking news intelligence is an isolated research package (`backend/news`) with its own SQLite journal (`output/news/news.sqlite3`) and authenticated `/api/news/*` routes. It imports no strategy/broker/order/execution code, and trading packages never import news. Classification and scoring are deterministic heuristics with explicit non-probability disclosures; optional local AI is loopback-only, supplementary and disabled by default. Point-in-time research preserves publication and first-observation times and reverts later corrections.

Breaking news intelligence is an isolated research package (`backend/news`) with its own SQLite journal (`output/news/news.sqlite3`) and authenticated `/api/news/*` routes. It imports no strategy/broker/order/execution code, and trading packages never import news. Classification and scoring are deterministic heuristics with explicit non-probability disclosures; optional local AI is loopback-only, supplementary and disabled by default. Point-in-time research preserves publication and first-observation times and reverts later corrections.
