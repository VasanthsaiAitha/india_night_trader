# India Night Trader

India Night Trader monitors Indian-market quotes, applies configured paper rules, and produces a morning report for review in US time. **PAPER is the default.** The separate Kotak CNC delivery test requires explicit operator authorization for each broker write. **LIVE_AUTO is disabled.**

## Start here

- [Local setup and commands](docs/guides/local-setup.md)
- [Dashboard guide](docs/guides/dashboard-guide.md)
- [Project status and verification](docs/PROJECT_STATUS.md)
- [Architecture and documentation index](docs/README.md)

## Offline demo

```powershell
python night_trader.py replay --input data/demo_quotes.jsonl --output output/demo
```

Open `output/demo/report.html`. Use the demo config as supplied for the dated sample. Use a fresh output directory for a different configuration. With the same directory and config, SQLite prevents replaying old snapshots as new trades.

## Current workflow

Save a paper budget, watchlist and India-time schedule in **Paper Session Setup**. Start, pause, resume or stop from the dashboard. The local Python backend continues while the browser is closed and the computer remains awake. Synthetic paper mode requires no broker access. For external quotes, connect Kotak through the loopback dashboard.

A real **one-share YESBANK CNC buy** was verified in Kotak's order and trade books. The corresponding sell remains pending settlement verification and separate authorization. See the [live execution runbook](docs/architecture/live-execution.md) before using the terminal order workflow. The dashboard has broker reads and budget controls, plus local stop and cancellation-intent controls.

## Tests

From the repo root, run `python -m unittest discover -s tests`. From `dashboard`, run `npm run build` and `npm run test:e2e`. See [test results](docs/testing/test-results.md) for dependencies and coverage.

Keep `.env`, live policy details, execution journals, raw account data and local output out of Git. See the [roadmap](docs/ROADMAP.md) and [changelog](docs/CHANGELOG.md).
