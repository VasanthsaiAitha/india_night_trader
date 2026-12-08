# Test results

Documentation audit verification on December 8, 2026 against the application at commit `c48a093`.

| Check | Result |
|---|---|
| Python unittest discovery | **62 passed**, Python 3.12.14 |
| Dashboard TypeScript and Vite production build | **Passed**, Node.js 22.17.0 |
| Playwright in Microsoft Edge | **5 passed** |
| Production evidence retained from supervised test | YESBANK one-share buy verified in order and trade books. One dashboard authentication supported two later read-only broker refreshes. |
| Production evidence pending | Settled YESBANK holdings and supervised sell, production modification and cancellation, and full market-session coverage for dashboard-managed external quotes. |

Backend suites cover simulation and risk, historical candle coverage and opening-range replay, quote adapter and Windows interruption handling, report endpoints, watcher controls, dashboard broker session/budget workflows, and the isolated live journal. Mock broker scenarios include expiry, ambiguous requests, duplicate prevention, cash-only funding and sell eligibility. Browser specs cover FastAPI report recovery, paper controls, saved settings, session status, budget updates and local live control intents.

## Reproduce

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests
Set-Location dashboard
npm run build
$env:PLAYWRIGHT_CHANNEL = 'msedge'
npx playwright test --workers 1
```

Use [local setup](../guides/local-setup.md) for dependencies. Playwright launches temporary local servers. Automated verification uses fixtures or mocked broker access. The installed Starlette test client emitted an httpx compatibility deprecation warning, with no test failure. See [project status](../PROJECT_STATUS.md) for live evidence.

## December 2 baseline

Python 3.12.16 passed 20 unit and integration tests. Nine synthetic snapshots produced five simulated fills and zero remaining positions. Cash and realized P&L reconciled. The checks covered restart behavior, duplicate snapshots, atomic state updates, quote freshness, partial fills, gap losses, entry limits and pause behavior. The offline report JavaScript was tested with a lightweight DOM harness. This run used no real browser or broker.
