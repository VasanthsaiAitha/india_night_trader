# TejHQ historical watchlist pilot

The pilot can be prepared and inspected offline. The December 4, 2026 holdout is reserved. The default plan selects the 90 latest verified cash-market sessions ending December 3. The manifest uses the 14 EQ tickers from the January 1 PAPER configuration with recording disabled. It is a retrospective watchlist sample for data validation. Market Data Health displays its coverage as historical research.

## Prepare offline

Run from the repository root in PowerShell. The database must be new or belong to the same pilot window and input type. Choose a private local directory ignored by Git.

```powershell
$pilotRoot = Join-Path $PWD 'output/market-data-pilot/tejhq-nse'
$pilotDb = Join-Path $pilotRoot 'daily_history.sqlite3'
.venv/Scripts/python.exe -B -m scripts.utilities.prepare_market_data_pilot --database $pilotDb --end-date 2026-12-03
```

Save the reported `session_dates` for the capture. Expect 14 tickers, 90 sessions and 1,260 expected symbol-sessions. The November 8 Muhurat session is included using NSE's special cash-market circular. Missing snapshots and missing EQ rows remain visible as gaps. [NSE calendar](https://archives.nseindia.com/content/circulars/CMTR71775.pdf) · [Muhurat circular](https://archives.nseindia.com/content/circulars/CMTR76941.pdf)

## Authorization and capture

Before collecting any prices, confirm and record the authorization that applies to obtaining and retaining these NSE-derived responses for private local research and coverage display. TejHQ's published terms allow personal research, automatic access within limits and indefinite local retention on its side. TejHQ states that NSE data rights apply separately and that it has no exchange licence or written clarification. The project permission matrix keeps automated collection disabled pending review. The references below describe the terms and the exchange's data-use policy. [TejHQ data terms](https://tejhq.dev/data-terms) · [NSE data sharing and usage policy](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/NSE_Data_Sharing%26Usage_Policy.pdf)

Once authorized, obtain a private local capture through the approved route. TejHQ documents two keyless API paths for this pilot.

- `GET https://api.tejhq.dev/v1/snapshot/nse?date=YYYY-MM-DD` for each date in the generated plan. Save each complete response as `capture/snapshots/YYYY-MM-DD.json`. These responses cover the exchange session. The pilot stores rows for only the 14 watchlist tickers in the EQ series.
- `GET https://api.tejhq.dev/v1/actions/{symbol}` for each watchlist ticker, with the ticker URL-encoded if needed. Save each response as `capture/actions/SYMBOL.json`. The endpoint can include actions from other exchanges and dates. The importer filters to the NSE authorization scope and pilot window.
- Keep the response envelope intact and save it under the date in the originating request. The keyless export can omit `meta`, so the verified request date and local filename bind the snapshot to its session. Record the actual acquisition date, the authorization reference and the request-to-file mapping in a private operator log. Keyless calls share a 500-call quota per IP each day, resetting at 05:30 IST, and the documented short-window cap is 5 requests per 10 seconds per IP. Honor `Retry-After` on HTTP 429. This plan needs at most 90 snapshots and 14 action responses. [TejHQ OpenAPI](https://api.tejhq.dev/openapi.yaml) · [Snapshot exporter](https://github.com/tejhq/tej-bazaar/blob/master/pipeline/export_json.py) · [TejHQ data terms](https://tejhq.dev/data-terms)

The public Hugging Face release is published as raw annual exchange Parquet, separate action and symbol-history files, and separate adjusted trees. The public files lag through the end of the month before last. This pilot consumes the documented JSON snapshot envelopes. The existing historical dataset importer continues to handle local Parquet. [TejHQ dataset card](https://huggingface.co/datasets/tejhq/indian-markets/blob/main/README.md)

## Import and inspect after authorization

```powershell
$captureDate = Read-Host 'Actual capture date in IST (YYYY-MM-DD)'
$rightsReference = Read-Host 'Reference to retained NSE access and storage authorization'
.venv/Scripts/python.exe -B -m scripts.utilities.prepare_market_data_pilot --database $pilotDb --end-date 2026-12-03 --capture (Join-Path $pilotRoot 'capture') --captured-on $captureDate --nse-rights-reference $rightsReference --rank-budget-inr 25000
.venv/Scripts/python.exe -B -m scripts.utilities.prepare_market_data_pilot --database $pilotDb --inspect --rank-budget-inr 25000
```

Use the actual date for each batch. The capture date is the earliest evidenced availability of those action records, so a split first captured after December 3 is excluded from a December 3 adjustment. The import fingerprint binds the supplied authorization reference, capture date and file bytes. Keep the underlying authorization record separately. Review `cells_missing`, each symbol's missing dates, skipped actions and the latest stored session. For a late snapshot, import a capture containing the missing dates into the same database. Identical rows are counted as duplicates. A conflicting price, identity or split/bonus rolls back the entire batch.

Ranking runs the existing staged scanner at the chosen historical date with the supplied virtual budget. It uses the dated ISIN and observed history, so a ticker reissue may have too little continuous data to rank. A captured action needs a matching ex-date NSE EQ identity. Split and bonus factors are supported. Cash dividends, demergers, rights and cross-ISIN continuity remain outside this pilot. Point-in-time selection from a historical full-market universe and live screening require separate evidence.

## View coverage

Set `NIGHT_TRADER_MARKET_DATA_PILOT_DB` to the absolute pilot path before starting the local dashboard backend. For an isolated pilot review, start the local backend from the repo root with fresh control, broker, research and news roots.

```powershell
$reviewRoot = Join-Path $pilotRoot ('dashboard-review-' + [guid]::NewGuid().ToString('N'))
$env:NIGHT_TRADER_MARKET_DATA_PILOT_DB = $pilotDb
$env:NIGHT_TRADER_REPORT = Join-Path $reviewRoot 'report.json'
$env:NIGHT_TRADER_DASHBOARD_ROOT = Join-Path $reviewRoot 'control'
$env:NIGHT_TRADER_LIVE_ROOT = Join-Path $reviewRoot 'broker'
$env:NIGHT_TRADER_RESEARCH_ROOT = Join-Path $reviewRoot 'research'
$env:NIGHT_TRADER_NEWS_ROOT = Join-Path $reviewRoot 'news'
$env:NIGHT_TRADER_NEWS_PROVIDERS = 'none'
foreach ($name in 'CONFIG','FEED','OUTPUT') {
    Remove-Item -LiteralPath "Env:NIGHT_TRADER_SESSION_$name" -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath 'Env:NIGHT_TRADER_ENABLE_LIVE_TEST' -ErrorAction SilentlyContinue
.venv/Scripts/python.exe -B -m uvicorn report_api:app --host 127.0.0.1 --port 18190
```

In a second terminal, start Vite from the `dashboard` directory.

```powershell
$env:NIGHT_TRADER_API_URL = 'http://127.0.0.1:18190'
npm.cmd run dev -- --configLoader runner --port 15190 --strictPort
```

Open the local dashboard on port 15190 and select **Market Data**. The six read-only API paths use the standard local-origin and dashboard-header checks. [Dashboard guide](dashboard-guide.md)

Keep capture files and the pilot database private. The dashboard shows sampled coverage, gaps and collection state. Price rows, local file paths and authorization references stay out of the API responses.
