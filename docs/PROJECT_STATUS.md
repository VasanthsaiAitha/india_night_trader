# Project status

As of December 8, 2026. The application runs locally on Windows. PAPER is the default and LIVE_AUTO is disabled.

| Area | Status | Evidence or remaining work |
|---|---|---|
| Paper engine, SQLite and reporting | Implemented and tested | Synthetic replay, risk controls, offline HTML, report API and browser tests. |
| Paper dashboard settings, budget and controls | Implemented and mock-tested | Save settings, start, pause, resume and stop. The watcher runs in the backend. |
| Kotak login, IPv4, funds and session reuse | Live-verified | One dashboard login supported two later read-only broker refreshes. The managed client resolved the dual-stack IPv6 mismatch by binding to IPv4. |
| Kotak REST depth and WebSocket paper feed | Live-verified in scoped runs | REST quotes and a WebSocket depth change were observed. The standalone feed drove simulated fills. Full-session reliability of the dashboard-managed REST worker remains pending. |
| Cash-only funding | Implemented, mock-tested and observed live | The raw broker pay-in rose after a same-day deposit. The supervised funding check excluded collateral and accepted verified cash. The formula is a conservative application rule. |
| Dynamic live budget and capital | Implemented and mock-tested | SQLite persists the allocation by India date. The dashboard reads capital and enforces fresh cash on saves. |
| Supervised YESBANK BUY | Live-verified | December 8 at 10:36:31 IST. One share filled at ₹17.61 against a ₹17.63 CNC limit. Order and trade books agreed. |
| YESBANK settlement and SELL | Pending | Latest verified evidence showed one share in positions and zero sellable. Require demat credit, sellable holdings, delivery authorization, a fresh limit and separate consent. |
| Modify, cancel and ambiguous-order recovery | Implemented and mock-tested | No production modification or cancellation verified. Emergency stop blocks new writes as described in the runbook. |
| Opening-range strategy research | Implemented offline | Historical baseline lost ₹7.51 after modeled costs. December 4 onward is reserved for holdout evaluation. |
| Auto discovery, MIS, multiple strategies, Ollama and Oracle Cloud | Planned | See the [roadmap](ROADMAP.md). |

The broker trade book does not supply complete actual charges. Reconcile charges with the contract note and ledger. No supported retail sandbox was verified. Local services stay available only while the host and backend remain running, and a restart requires fresh authentication.

See [test results](testing/test-results.md) and the [execution runbook](architecture/live-execution.md).
