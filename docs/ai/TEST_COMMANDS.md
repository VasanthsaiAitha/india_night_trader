# Test commands

Use [local setup](../guides/local-setup.md) to install Python and dashboard dependencies. Tests use disposable state and mocks. Clear inherited `NIGHT_TRADER_*` variables in your test shell.

| Task | Command and directory |
| --- | --- |
| Backend suite | From root, `python -B -m unittest discover -s tests -q` |
| Strategy tests | From root, `python -B -m unittest discover -s tests -p test_strategy.py -q` |
| Import boundaries and path compatibility | From root, `python -B -m unittest discover -s tests/architecture -q` |
| TypeScript and production build | From dashboard, `npm run build` |
| Browser regression and isolated dashboard startup | From dashboard, `npm run test:e2e -- --workers=1`. Set `E2E_PYTHON` when using an external venv and `PLAYWRIGHT_CHANNEL=msedge` for installed Edge. |
| Offline PAPER replay | From root, `python -B night_trader.py replay --config config.example.json --input data/demo_quotes.jsonl --output output/refactor-smoke` |
| Diagnostic usage | From root, `python -B trace_historical_candles.py --help` or `python -B overnight_demo.py --help` |

For the interactive Windows launcher see [local setup](../guides/local-setup.md). See [test results](../testing/test-results.md) and the [baseline audit](../architecture/modular-monolith.md).
