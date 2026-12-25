# Modular monolith refactor

The isolated branch starts at `35c6594353df66a4063fe4a0db4c3ad9f1054c6f`. The original checkout has a separate uncommitted PAPER bridge change. The branch baseline excludes it.

## Baseline inventory

| Surface | Entry points |
| --- | --- |
| Local dashboard | `start-dashboard.cmd`, `report_api:app`, `dashboard/src/main.tsx` |
| PAPER | `night_trader.py`, `paper_session.py`, `run_paper_full_day.py`, `start-paper-full-day.cmd` |
| Research | `backtest.py`, `compare_strategies.py`, `market_data_cache.py`, `market_ranking.py` |
| Supervised execution | `live_test.py`, dashboard order preview and confirmation |
| Tests | Python unittest and Playwright, with temporary state and broker doubles |

FastAPI and Uvicorn serve the API. React, TypeScript and Vite serve the dashboard. SQLite stores local state. Kotak Neo is an optional broker dependency. The [documentation index](../README.md) maps the existing guides and verification history. The baseline has no GitHub Actions workflows.

The flat Python source tree shares calendar rules through `live_execution.py` and filesystem helpers through `night_trader.py`. Static inspection found an accounting/live execution import cycle. Checkout-relative locations derive from `__file__` in the API, PAPER CLI, broker session and diagnostic modules. Some CLI paths are intentionally relative to the caller's working directory. Preserve both behaviors when moving implementations.

## Baseline verification

- Backend unittest discovery passed 374 tests.
- TypeScript and the Vite production build passed using the installed lockfile versions copied into the isolated worktree after offline npm installation reported a cache miss.
- Playwright started loopback servers with disposable state. Sandboxed Edge exited during launch. Outside the sandbox, the six-worker run passed 15 tests and timed out on five. The one-worker retry passed all 20 tests.
- Windows process inspection found test processes and no matching separate application process at the time of inspection.

## Shared foundations

`backend/core/paths.py` anchors checkout-relative defaults at the repository root. Existing working-directory-relative arguments and environment overrides retain their original resolution. Dedicated core modules own clock and calendar values, paise conversion and atomic file publication. Both execution modes and research can import these without depending on an execution engine.

The targeted backend suite passed 133 tests covering PAPER engine, file interruptions, supervised execution and market cache.
