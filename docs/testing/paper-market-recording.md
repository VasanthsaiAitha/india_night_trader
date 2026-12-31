# PAPER recorder verification

Windows local Python environment. All market inputs in the comparison come
from the existing accelerated synthetic fixture. The user-supplied remediation
checklist was used as the defect list. No broker interface, external market
download, or prospective market session was used.

## Identical accelerated PAPER sessions

The test exercised the ordinary automated PAPER controller with independent
ORB, Momentum and VWAP books, the existing volatile fixture, 300-second
virtual steps, and three separate temporary directories. It compared
recording disabled, recording enabled, and recording enabled with an
invalid SQLite file as the destination. All three produced the same session
events, 10 fills and ending equity of INR 301,118.89. Each made 72 quote
batch requests and 71 candle requests to the injected provider.

The healthy run retained 12,571 events. These were 12,075 candle observations,
72 accepted quotes, 207 scan signals, 99 strategy evaluations, 96 rejections,
10 decisions associated with fills, 10 simulated fills and two lifecycle
events. The writer sealed its run at shutdown, with zero missing sequences
and zero observation-clock regressions. The failed recorder issued the
uncommitted-observations warning and preserved the invalid file while the
PAPER session completed with the same results.

Elapsed times were 4.832 s disabled, 6.150 s enabled and 5.263 s with the
invalid destination in the targeted test run. These are end-to-end timings
of three accelerated local fixtures under concurrent test load. They are
not measurements of market data cadence or a bound on producer latency.

## Fault and historical research coverage

- An injected connection failure, a real SQLite exclusive lock and an
  injected transaction failure each retained the in-flight observation.
  Retrying the same observation identity after commit left one row. Closing
  and starting another recorder against the same file retained distinct
  worker runs.
- A one-record queue reported overflow and a malformed secondary timestamp.
  The read-only audit detected the missing sequence. An arbitrary payload
  contained a synthetic secret marker and the recorder did not write it.
- The cache retained a legacy daily row and source through migration and a
  second open. An unsupported newer schema stayed byte-for-byte unchanged.
- An authorized local CSV fixture recorded dataset provenance, counted an
  exact duplicate, reported 374 missing minutes, and excluded a holdout row.
  Market observation and candle-only datasets remain approximate research inputs.

## Recorded commands

```powershell
./.venv/Scripts/python.exe -B -m unittest tests.test_market_recording_remediation tests.test_market_data_cache tests.test_market_data_permissions tests.test_market_data_recorder -q
./.venv/Scripts/python.exe -B -m unittest tests.test_paper_strategy_session tests.test_independent_portfolios tests.test_market_recording_remediation -q
./.venv/Scripts/python.exe -B -m unittest tests.test_market_data_cache tests.test_market_recording_remediation.RecorderRemediationTests.test_newer_cache_unchanged_and_legacy_daily_migrated -q
./.venv/Scripts/python.exe -B -m unittest discover -s tests/architecture -q
./.venv/Scripts/python.exe -B -m unittest discover -s tests -q
```

```text
Ran 88 tests in 20.477s
OK
Ran 46 tests in 25.898s
OK
Ran 50 tests in 1.711s
OK
Ran 6 tests in 4.677s
OK
Ran 667 tests in 447.727s
OK
```

Full discovery started before the last recorder timestamp, per-strategy
evaluation, configuration allowlist and SQLite version-guard refinements.
The targeted commands above exercised the final affected paths. The full
run's recorder fixture logged 72 quote-loop evaluation events. The final
fixture logs 99 strategy-level evaluations and has the same fills, events
visible to PAPER, ending equity and request counts.

The prospective gate is an authorized, supervised PAPER observation with
approved collection and retention, then inspection of the resulting queue
health, SQLite coverage and timing at the actual watchlist size. ARM64
runtime and prospective market timing were not exercised.
