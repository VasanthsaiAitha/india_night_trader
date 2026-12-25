# Architecture

See the [system diagram and API contracts](../architecture/system-overview.md) and [module dependencies](MODULE_DEPENDENCIES.md).

Market data feeds validated candles into ranking and signal generation. A PAPER controller sends signals to its simulated decision engine and publishes a report for the dashboard. In `independent` evaluation mode each strategy has its own `DecisionEngine` book sharing one frozen quote snapshot, and reports persist to the separate research journal; `shared` remains the default. A supervised live action starts with operator preview and confirmation. Execution revalidates date, funds, risk and session before the Kotak gateway calls the broker. Reconciliation records broker outcomes in the journal.

See the [strategy research platform architecture](../architecture/strategy-research.md) and the [package diagram and migration map](../architecture/modular-monolith-migration.md).
