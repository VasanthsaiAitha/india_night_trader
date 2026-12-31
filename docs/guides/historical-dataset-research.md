# Offline historical datasets

Use a separate SQLite file for each research import and replay. The CLI reads
local files. It requires an authorization note identifying the approved source
revision and the applicable storage and research permission. Preserve that
evidence separately. The note is an operator attestation.

## Candidate verification

| Candidate | Published data conventions | Coverage and rights |
| --- | --- | --- |
| bsakash137 | Parquet OHLCV with UTC timestamps and published rupee prices. Daily timestamps map to midnight IST. Published history is split/bonus adjusted. | The project catalog records all 14 comparison symbols and both indices in the symbol manifest. MIT is the card's compilation license. Confirm Upstox and exchange rights for the actual snapshot. [Dataset card](https://huggingface.co/datasets/bsakash137/indian-stock-market-minute-data) |
| MSX India | Dated gzip CSV with IST clock times and integer paise. Missing minutes are not filled. Adjusted prices and traded factors are distinct. | The project catalog records the 14 symbols and both indices in the manifest. CC0 is the card's compilation license. Confirm rights for the upstream minute bars and exchange-derived factors. [Dataset card](https://huggingface.co/datasets/Juhimishra/msx-india-nifty50) |
| TejHQ | Exchange-date daily Parquet, raw INR OHLC and separate adjusted data and corporate action records. | Daily equity listings do not establish continuous watchlist coverage or a NIFTY/BANK NIFTY minute series. TejHQ's personal-use terms cover its contribution and do not grant exchange rights. [Dataset card](https://huggingface.co/datasets/tejhq/indian-markets) · [Data terms](https://tejhq.dev/data-terms) |

Manifest membership is not proof of coverage for the pilot dates, valid
volume, or point-in-time universe membership. No external prices were
downloaded or ingested for verification.

## Small authorized pilot

Use one approved, local, unadjusted minute CSV for a single instrument and
five completed sessions before December 4, 2026. The example assumes an
authorized RELIANCE sample for November 23–27. Supply explicit price units
and timezone-aware timestamps in the CSV. Include a verified historical
instrument mapping when the import needs one. Use a fresh isolated database.

```powershell
python -m scripts.utilities.dataset_research phase1
python -m scripts.utilities.dataset_research import --provider authorized_csv --source .\approved\reliance.csv --database .\output\research-pilot\reliance.sqlite3 --symbols RELIANCE --from-date 2026-11-23 --to-date 2026-11-27 --adjustment-basis unadjusted --timestamp-convention minute_start --authorization-note "<reference to actual authorization and snapshot revision>" --report .\output\research-pilot\quality.json
python -m scripts.utilities.dataset_research report --database .\output\research-pilot\reliance.sqlite3
python -m scripts.utilities.dataset_research backtest --database .\output\research-pilot\reliance.sqlite3 --from-date 2026-11-23 --to-date 2026-11-27 --output .\output\research-pilot\backtest.json
```

Review eligibility, missing sessions and minutes, invalid values, duplicates,
identity and provenance before interpreting any simulated strategy result.
CSV and gzip are streamed. Install the optional Parquet dependency with
`python -m pip install -r requirements-research.txt`. DuckDB uses one worker,
an engine memory limit and bounded result batches. Native allocations and
SQLite storage can exceed the engine budget. Windows synthetic tests exercise
the implementation. ARM64 deployment and large real-data resource use have
not been measured.

Adjusted data and corporate action information can be imported and audited
separately. Replay requires unadjusted minute bars so retrospectively applied
factors cannot enter strategy decisions. Daily data cannot validate intraday
ORB, Momentum or VWAP. Minute bars also cannot reconstruct bid/ask or fills
within a bar. The holdout is excluded on import and blocked on replay.

For longer research, the proposed split is 2022–2024 development and 2025
validation. Treat available 2026 dates before December 4 as a candidate
evaluation window. Establish which dates were already inspected or used
for tuning before describing any result as unseen. The protected holdout
starts December 4 and remains outside this workflow.

## Offline verification

```powershell
./.venv/Scripts/python.exe -B -m unittest tests.test_historical_datasets tests.test_market_data_cache tests.test_market_recording_remediation tests.test_strategy tests.test_historical_coverage -q
./.venv/Scripts/python.exe -B -m unittest discover -s tests/architecture -q
```

Windows results were 98 tests in 37.131 seconds and six architecture tests in
4.426 seconds, all passing. DuckDB 1.5.6 exercised the Parquet adapters. The
end-to-end fixture imported three complete synthetic minute sessions and
generated reports for ORB, Momentum and VWAP, each covering all three sessions.
