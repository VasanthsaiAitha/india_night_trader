# Module dependencies

See the [dependency diagram and migration map](../architecture/modular-monolith-migration.md) for the package layout.

| Caller | Main dependencies and interfaces |
| --- | --- |
| API routes | HTTP access checks and domain services. `backend.main:app` composes the routers. |
| Strategies | Market candle values and core time. `Strategy` emits `Signal` values and `load_strategy()` resolves a registered name. |
| Backtesting | Cached historical candles, point-in-time bounds, signal contracts and charge estimates. |
| PAPER execution | Validated candles, strategies, report publishing and the read-only quote provider. The read-only provider can initialize the SDK with a consumer key for quotes. |
| Supervised execution | Risk policy, funding validation, journal and Kotak gateway. `SupervisedExecution` owns the authorization and write flow. |
| Persistence | Existing SQLite schema and migration statements. `Journal` supplies transactions and accounting views. |
| Core | Standard-library time, paths, file publication and paise conversion. |

Keep HTTP imports out of domain code. Keep broker authentication, broker write adapters and supervised execution out of PAPER and strategy imports. The architecture suite enforces the critical dependencies and legacy entry-point identity. Review changes touching authorization, verified cash, calendar, holdout, or storage paths.
