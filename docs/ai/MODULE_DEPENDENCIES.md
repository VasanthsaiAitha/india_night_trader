# Module dependencies

API handlers call services, and the dashboard consumes API contracts. Strategies use candle data and emit `Signal` values. The PAPER engine consumes snapshots or signals and owns simulated execution. Supervised execution calls the Kotak gateway after policy checks. Accounting calculates charges and reconciles statement evidence against the journal.

Keep HTTP imports out of business modules. Keep broker write adapters out of strategy and PAPER execution. Review any change touching authorization, verified cash, calendar, holdout or storage paths. See the [baseline dependency audit](../architecture/modular-monolith.md) for existing coupling.
