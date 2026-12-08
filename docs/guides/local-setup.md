# Local setup

From the repository root in Windows PowerShell, create the local environment and install the web dependencies. Python 3.12 is the verified runtime. Node.js and npm are required for the dashboard.

```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm --prefix dashboard ci
```

For optional Kotak integration, also install `requirements-kotak.txt` into the same venv. Follow [Kotak authentication](kotak-authentication.md). Offline paper runs need no broker credentials.

## Start the local dashboard

Use two PowerShell windows from the repository root.

```powershell
& .\.venv\Scripts\python.exe -m uvicorn report_api:app --host 127.0.0.1 --port 8000
```

```powershell
npm --prefix dashboard run dev
```

Open the local address printed by Vite. The proxy defaults to `http://127.0.0.1:8000`. For a different local API port set `NIGHT_TRADER_API_URL` before launching Vite. Stop the worker from the dashboard if active, then use Ctrl+C in both terminals. Keep the host awake during a session.

## Paper commands

```powershell
& .\.venv\Scripts\python.exe night_trader.py replay --input data/demo_quotes.jsonl --output output/demo
& .\.venv\Scripts\python.exe night_trader.py watch --config paper.json --input output/latest.json --output output/custom-paper
```

The dated demo config is reproducible offline. Set a reviewed current India date and ordered times for a real-time paper session. Open the local HTML report or use the dashboard. Use a fresh output directory after changing configuration. The engine's default CLI pause file is `PAUSE_ENTRIES`. The API-managed watcher keeps its pause file in its own output directory.

By default, the paper report API reads `output/report.json` if no watcher is configured. Override the path using `NIGHT_TRADER_REPORT`. To have the API manage an externally prepared config/feed/output set, supply all three variables `NIGHT_TRADER_SESSION_CONFIG`, `NIGHT_TRADER_SESSION_FEED` and `NIGHT_TRADER_SESSION_OUTPUT`. This mode takes precedence over browser-managed paper settings.

See the [dashboard guide](dashboard-guide.md) and the [test commands](../testing/test-results.md).
