# Architecture decisions

| Decision | Rationale and evolution |
|---|---|
| Python, FastAPI, React, TypeScript and Vite | Retain one backend language and reuse the tested paper engine. Keep the dashboard typed. |
| Local SQLite and atomic snapshot/report publishing | Separate paper simulation, dashboard settings and live order evidence. Use transactions for state and durable live intents. |
| Timezone separation | Schedule in India time. Dashboard and reports support US-time review independently of US daylight saving. |
| Simulate first | Synthetic and external-quote paper runs established the workflow. Early Kotak integrations were read-only. The later isolated LIVE_TEST path supports manually authorized CNC orders. |
| Backend-owned browser workflows | The browser sets paper configuration and views state. Backend workers and Kotak sessions outlive browser tabs. |
| Local credentials and a single supervised broker session owner | Keep trade credentials in memory, maintain IPv4 binding, and require exact-action authorization in the session-owning interface. |
| Preserve research comparability | Keep a fixed 20-session baseline and a later holdout. Missing or invalid candles exclude a session instead of silently changing the signal. |

See the [changelog](../CHANGELOG.md) for the order of delivery and the [risk controls](risk-management.md) for current boundaries.

## December 9 supervised execution

Use one shared execution engine and journal for CNC and MIS, with product-specific inventory and uniqueness constraints. A single backend owns short-lived browser reviews. Human approval is mandatory even during cutoff escalation. Preserve the raw broker position and compute delivery reconciliation separately.
