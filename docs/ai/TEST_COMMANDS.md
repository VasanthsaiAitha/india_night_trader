# Test commands

Use [local setup](../guides/local-setup.md) for dependencies. Use disposable state and mocks. Clear inherited `NIGHT_TRADER_*` variables in the test shell before starting.

| Task | Command and directory |
| --- | --- |
| Backend suite | From root, `python -B -m unittest discover -s tests -q` |
| Strategy tests | From root, `python -B -m unittest discover -s tests -p test_strategy.py -q` |
| TypeScript and production build | From dashboard, `npm run build` |
| Browser regression | From dashboard, `npm run test:e2e`. Set `E2E_PYTHON` when using an external venv and `PLAYWRIGHT_CHANNEL=msedge` for installed Edge |
| Isolated dashboard and API startup | Browser regression starts both loopback servers using test paths |

See [test results](../testing/test-results.md) and the [refactor baseline](../architecture/modular-monolith.md).
