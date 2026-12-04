# Architecture decisions

| Decision | Reason |
|---|---|
| Python-only backend with FastAPI | Reuse the tested paper engine and one backend language. |
| React + TypeScript + Vite | Build a dashboard with typed report data, filters, and refresh. |
| SQLite with the engine as sole writer | Keep session state local and preserve existing transaction behavior. |
| API reads published report.json | The dashboard can read a complete report independently of the engine. |
| Paper-only operation | Demo and overnight runs use simulated fills. |
| India time for scheduling, New York time for display | US daylight saving does not shift the Indian market schedule. |
| Future Kotak access is read-only | Confirm account and API eligibility before connecting a market data feed for paper sessions. |
