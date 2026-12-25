# Project context

India Night Trader is a local Windows application for researching Indian equities, simulating execution and explicitly supervising individual Kotak Neo orders. The project aims to validate a reproducible research-to-PAPER workflow with independently supervised execution.

Python, FastAPI, Uvicorn and SQLite support a React 19, TypeScript and Vite dashboard. Python unittest and Playwright cover offline workflows.

PAPER simulates orders and is the default. LIVE_TEST requires exact operator authorization for every broker write. LIVE_AUTO is disabled. MIS is intraday and CNC is delivery. Net is buying power, while verified cash is a separate funding check. An instrument master defines the eligible universe. A holdout reserves dates from December 4, 2026 for untouched evaluation.

See [system overview](../architecture/system-overview.md) and [safeguards](../../AGENTS.md).
