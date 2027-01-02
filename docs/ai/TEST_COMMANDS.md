# Test commands

For Phase 7, run `python -B -m unittest tests.test_execution_reliability tests.test_live_market_data tests.test_paper_strategy_session tests.test_independent_portfolios -q` and `python -B -m scripts.utilities.benchmark_execution_reliability`. Use the [performance record](../testing/phase-7-performance.md) and [supervised validation runbook](../testing/phase-7-live-validation.md).

For Phase 6.3, use `python -B -m unittest discover -s tests -p "test_news*.py" -q`. The news Playwright spec includes one real-backend case using an authorized synthetic import, provider collection disabled, and the lifespan scheduler. Set `NIGHT_TRADER_NEWS_SCHEDULER_POLL_SECONDS=5` when running the browser suite.

The [December 29 pre-merge review](../testing/dec-29-pre-merge.md) records verification results. Pass the dated config to the offline readiness check with `--config config.paper-full-day-2026-12-29.json`.

Use [local setup](../guides/local-setup.md) to install Python and dashboard dependencies. Tests use disposable state and mocks. Clear inherited `NIGHT_TRADER_*` variables in your test shell.

| Task | Command and directory |
| --- | --- |
| Backend suite | From root, `python -B -m unittest discover -s tests -q` |
| Strategy tests | From root, `python -B -m unittest discover -s tests -p test_strategy.py -q` |
| Strategy research modules | From root, `python -B -m unittest tests.test_independent_portfolios tests.test_strategy_research_analytics tests.test_strategy_research_journal tests.test_strategy_morning_report tests.test_strategy_research_api -q` |
| PAPER entry validation shadow | From root, `python -B -m unittest tests.test_entry_validation_shadow tests.test_strategy_research_api -q` |
| Dynamic selection shadow | From root, `python -B -m unittest tests.test_dynamic_selection -q` (offline synthetic fixtures; no broker or network) |
| Ranked admission, daily pipeline, staged scanning | From root, `python -B -m unittest tests.test_ranked_admission_and_pipeline -q` (offline; synthetic universes and a disposable SQLite file) |
| TejHQ watchlist pilot | From root, `python -B -m unittest tests.test_provider_integration -q`. From dashboard, `node ./node_modules/@playwright/test/cli.js test e2e/market-data-health.spec.ts --workers=1`. The real API starts with a disposable synthetic pilot and provider collection disabled. |
| Import boundaries and path compatibility | From root, `python -B -m unittest discover -s tests/architecture -q` |
| TypeScript and production build | From dashboard, `npm run build` |
| Browser regression and isolated dashboard startup | From dashboard, `npm run test:e2e -- --workers=2` (config sets `workers: 2`; use `--workers=1` on a slow or contended host when 5-second action timeouts occur under parallel workers). Set `E2E_PYTHON` to an external venv Python and `PLAYWRIGHT_CHANNEL=msedge` for installed Edge. |
| Synthetic full-day regimes and profile CLI | From root, `python -B -m unittest tests.test_paper_full_day_regimes -q` runs the nine-regime matrix. For a JSON resource profile, run as a module from the repo root: `python -B -m tests.test_paper_full_day_regimes --symbols 5 --poll-seconds 30` (direct script paths fail to import `backend`). |
| Strategy research browser spec only | From dashboard, set `E2E_PYTHON` if needed then `npx playwright test e2e/strategy-research.spec.ts` |
| Breaking news intelligence modules | From root, `python -B -m unittest tests.test_news_providers tests.test_news_persistence tests.test_news_matching tests.test_news_intelligence tests.test_news_service tests.test_news_research tests.test_news_api tests.test_news_quality tests.test_news_automation tests.test_news_monitoring -q` (offline: fake fetcher/analyzer and temporary SQLite; no provider network requests). |
| News intelligence browser spec only | From dashboard, set `E2E_PYTHON` if needed then `npx playwright test e2e/news-intelligence.spec.ts` (the harness sets an isolated `NIGHT_TRADER_NEWS_ROOT` and `NIGHT_TRADER_NEWS_PROVIDERS=none`). |
| Offline PAPER replay | From root, `python -B night_trader.py replay --config config.example.json --input data/demo_quotes.jsonl --output output/refactor-smoke` |
| Diagnostic usage | From root, `python -B trace_historical_candles.py --help` or `python -B overnight_demo.py --help` |

For the interactive Windows launcher see [local setup](../guides/local-setup.md). See [test results](../testing/test-results.md) and the [baseline audit](../architecture/modular-monolith.md).
- The real-backend research browser case runs from dashboard with `npm run test:e2e -- strategy-research-integration.spec.ts --workers=1`. Playwright provisions temporary dashboard, execution and research directories.

- From root, run `python -B -m unittest discover -s tests -p test_paper_checkpoint.py -v` for subprocess crash, FastAPI restart, and accelerated full-day cases.

- From dashboard, run `npm run test:e2e -- paper-recovery.spec.ts --workers=1` for a real Vite/FastAPI process restart and financial display check. The fixture creates its own loopback servers and isolated SQLite files.
- Run `python -B -m scripts.utilities.simulate_paper_pacing` for Phase 5.5 pacing.
- Run `python -B -m unittest tests.test_paper_operational_readiness -q` for PAPER health and export containment.
- Run `check-paper-readiness.cmd` for local prerequisites (set `PAPER_PYTHON` when the worktree has no `.venv`).
- Run `run-paper-soak.cmd --seconds 900 --symbols 5 --mode independent` for the synthetic smoke preset, `--seconds 3600` for one hour or `--seconds 22500` (the default) for 6 h 15 min. Set `--seconds 0` for accelerated fixture execution. `run-paper-soak.cmd` honors `PAPER_PYTHON`.
- Run `python -B -m scripts.utilities.fault_campaign_paper` for combined synthetic quote/candle/rate-limit/missing-cutoff faults; use `--scenario combined_day` or `cutoff_missing` and `--output <temp-path>` for one case or a JSON file. Results are temporary evidence unless an operator explicitly saves them.
- Run `start-paper-full-day.cmd --validate-only` from the provisioned main checkout for dated-master validation. The research worktree has no `.venv` or dated master, and `start-paper-full-day.cmd` does not honor `PAPER_PYTHON`.
- Set `E2E_API_PORT` and `E2E_DASHBOARD_PORT` to unused loopback ports if the Playwright defaults are occupied.
- Set `NIGHT_TRADER_NEWS_ROOT` to a disposable directory and `NIGHT_TRADER_NEWS_PROVIDERS=none` for offline news work. Do not run live provider refreshes against the default `output/news/news.sqlite3` from tests; live feed checks are explicit operator actions, and the optional local AI analyzer is mock-tested with a fake HTTP transport.
- For the targeted migration and portfolio regression, run `python -B -m unittest tests.test_accounting tests.test_news_persistence tests.test_news_monitoring.SchemaMigrationTests tests.test_independent_portfolios -q`. Use disposable journals for `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.
- For a serial browser run on Windows, invoke `node ./node_modules/@playwright/test/cli.js test --workers=1` from `dashboard` after selecting the test Python. The suite starts isolated loopback services and uses synthetic news.
