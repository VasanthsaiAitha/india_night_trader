# Changelog

## December 8, 2026

- Verified the first supervised real CNC buy. YESBANK filled one share at ₹17.61 against a ₹17.63 limit. Settlement and the separate sell verification remain pending.
- Added local session reuse, read-only dashboard TOTP sign-in, session health and expiry display, SQLite-backed paper settings and live daily allocation, and browser paper controls. One browser login supported two later live broker refreshes.
- Resolved the dual-stack IP mismatch by forcing the managed Kotak HTTP transport to IPv4. Added margin-first affordability checks and a separate cash-only gate accounting conservatively for broker pay-ins, payouts and used margin.
- Audited the documentation and added permanent documentation maintenance instructions to AGENTS.md.

## Earlier milestones

- Added supervised CNC execution, durable order intents, broker-fill reconciliation, emergency stop and manual recovery controls.
- Added the WebSocket paper feed and Windows sharing retry behavior after interrupted external paper runs.
- Added opening-range replay, historical candle validation and the fixed 20-session baseline.
- Established the Python paper engine, local SQLite state, offline HTML reports and React dashboard.
