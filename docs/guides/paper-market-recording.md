# PAPER market recording and offline research

The automated PAPER controller can record its existing inputs and simulated
execution in a separate SQLite database. It remains off with an omitted
`recording` block or `enabled: false`. Use an explicitly authorized PAPER
configuration. A source's accessibility does not establish storage or retention
permission. No LIVE_TEST or LIVE_AUTO execution path uses this recorder.

```json
"recording": {
  "enabled": true,
  "storage_permission_confirmed": true,
  "retention_permission_confirmed": true,
  "max_queue_records": 10000,
  "max_stored_records": 1000000,
  "retention_days": 90
}
```

Set both permissions only after verifying the specific feed and intended
retention. Choose limits within that scope. The accepted ranges are 1 to
100,000 queued observations, 1 to 10,000,000 stored observations and 1 to
3,650 retention days. Submit the block with the authenticated PAPER configuration
API or use a dedicated standalone PAPER configuration. The form does not
expose recorder settings. Review the effective config after a form save.

The session writes `market-recording.sqlite3` beside its report. A separate
worker writes batches of up to 256 with a short SQLite lock timeout and capped
retry backoff. The producer never opens SQLite and uses a bounded in-memory
queue. Queued observations can be evicted under pressure. An in-flight batch
keeps its identity and stays pinned through connection errors or transaction
rollback. Retry uses an idempotent insert. Each worker incarnation gets a new
run ID and each admitted or overflowed observation consumes a sequence. A
restart does not turn an unsealed run into a complete one.

The recorder logs normalized observations, including validated best bid/ask
and available sizes, minute candles, scan signals, quote evaluations, execution
rejections, decisions associated with fills, simulated fills and lifecycle
endpoints. It stores normalized fields without raw responses or authentication.
Market timestamps are kept separate from observation times. A minute candle is
labeled by the **start** of its interval, interpreted on the India trading
date and stored in UTC. Signal-generation time is when the controller observed
the scan result, including for background scans. The record does not contain
raw exchange packets, a signal callback timestamp for every strategy invocation,
or broker order identifiers. SQLite sequence is the enqueue order, with
observation-clock regressions reported independently.

Review `recording` in PAPER controller status for pending, invalid, dropped,
write-error and pruning counters and the sealed flag. A sealed run drained its
producer queue. Compare the attempted and retained sequences and verify the
session close before treating capture as complete. The shutdown join is bounded
to two seconds. On permanent failure or process death, RAM-only observations
can be lost. A totally unavailable database cannot persist its own metrics.
Keep the PAPER checkpoint and report as the recovery authorities. A recorder
failure does not change PAPER orders, risk checks or simulated results.
Record limits bound logical rows. SQLite can retain reusable file pages.
Archive only within the permitted retention period.

## Offline quality checks

```powershell
python -B -m scripts.utilities.market_recording_quality audit <market-recording.sqlite3>
python -B -m scripts.utilities.market_recording_quality import-minutes <authorized.csv> <new-dataset.sqlite3> --authorization-note "<source and retention permission>"
```

Audit opens the database read-only. It reports run status, event counts,
symbols, sequence loss, repeated candle observations, internal observed-minute
gaps and clock regressions. The archive can support an approximate study of
accepted observations. Even a complete capture cannot reproduce quote changes
between polls, rejected raw data or an exchange matching engine. The v2
recorder rejects v1 or unknown recorder files. Keep them separately.

The offline CSV command expects `symbol,token,timestamp,unit,open,high,low,close,volume`
and accepts an optional exchange-local `date`. Use timezone-aware minute-start
timestamps, explicit rupee or paise units, and an authorized instrument mapping.
It imports at most one valid observation per symbol/token/timestamp into a
new dataset, excludes the protected December 4, 2026 and later holdout, and
reports malformed values, duplicate conflicts and missing minutes per observed
normal NSE session. Coverage is limited to the supplied symbols and observed
dates. The cache stores a SHA-256 dataset identifier, timestamp convention,
authorization note and quality report. Candle CSV supports bar-level inference
only. Verify a dated instrument master, data scope and reconciled historical
coverage separately before using it in a strategy study.

The provider matrix distinguishes internal scheduling decisions from
provider terms. Kotak describes permitted API functionality and compliance
obligations in its Trade API disclaimer. That does not settle retention for this
account. The NSE WDM disclaimer is scoped to that site. Equity-history access
must be verified for the actual endpoint. Operator CSV import is separate from
provider automation and performs no network request. [Kotak Trade API disclaimer](https://www.kotakneo.com/disclaimer/) · [NSE WDM disclaimer](https://ndm.nseindia.com/wdm/html/disclaimer.html)
