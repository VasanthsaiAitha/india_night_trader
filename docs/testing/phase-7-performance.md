# Phase 7 offline performance

Run from the feature worktree with `python -B -m scripts.utilities.benchmark_execution_reliability`. The cache microbenchmark supplies 300 virtual seconds of quotes at one update per symbol per second. It measures real CPU time, wall time, process working set and cache publish latency. It runs memory-only, so SQLite writes are zero by construction. It does not measure broker transport, WebSocket decode, strategy evaluation or dashboard reporting.

| Symbols | Serial scan modeled gap (s) | One candle between quotes modeled gap (s) | P95 cache publish (ms) | Dropped | CPU (s) | Wall (s) | Working set (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 13.0 | 13.0 | 0.1395 | 0 | 0.062 | 0.123 | 22.7 |
| 5 | 39.0 | 13.0 | 0.2162 | 0 | 0.203 | 0.664 | 22.9 |
| 14 | 97.5 | 13.0 | 0.2552 | 0 | 0.297 | 1.023 | 23.1 |
| 25 | 169.0 | 13.0 | 0.1984 | 0 | 0.531 | 1.306 | 23.4 |
| 50 | 331.5 | 13.0 | 0.2890 | 0 | 0.938 | 4.137 | 23.7 |
| 100 | 656.5 | 13.0 | 0.1500 | 0 | 2.000 | 6.564 | 24.7 |

The serial model applies one 6.5 s slot per symbol plus one quote slot. The interleaved model illustrates one candle and one quote request per two slots. It is neither a runtime observation nor a guaranteed bound. A slow network call or SQLite/reporting contention can produce a larger gap. End-to-end comparative CPU, memory, SQLite-write and scheduler-delay measurements remain open. The existing real-controller profile caps the watchlist at 20 symbols. The 25, 50 and 100-symbol tests here exercise the adapters and cache.

The cache stage alone met the 100 ms 14-symbol target. The virtual one-second input cadence establishes fixture coverage only. The under-two-second streaming observation target and no-late-exit target still require end-to-end validation.

## Measured scheduler comparison with mocked REST

Run `python -B -m scripts.utilities.benchmark_execution_reliability --rest`. The same fixed quote payloads and three scans per cohort exercise the serial and interleaved scheduling policies through the hardened adapter. The mock uses a 6.5 ms request interval and a 1 ms transport sleep. These are scaled offline measurements on the Intel Core 7 150U host with 15.7 GiB of physical memory visible to Windows.

| Symbols | Serial max gap (ms) | Interleaved max gap (ms) | Interleaved min actual transport spacing (ms) | CPU serial / interleaved (s) |
| --- | ---: | ---: | ---: | ---: |
| 1 | 22.069 | 22.316 | 8.543 | 0.000 / 0.016 |
| 5 | 87.071 | 23.384 | 8.303 | 0.031 / 0.078 |
| 14 | 166.711 | 23.090 | 8.123 | 0.031 / 0.172 |
| 25 | 277.892 | 23.407 | 8.339 | 0.047 / 0.266 |
| 50 | 522.825 | 26.646 | 8.272 | 0.172 / 0.703 |
| 100 | 1048.979 | 36.668 | 7.883 | 0.203 / 1.984 |

The interleaved 14-symbol fixture sampled 44 quote batches against four in the serial schedule. Its greater dispatch and processing work increased CPU use. None of these twelve scaled trials had a transport start below 6.5 ms. An earlier trial with the coarse Windows clock reported 15 ms at the gate while one interleaved mock transport interval measured 2.138 ms. The hardened gate now uses a high-resolution clock and reserves spacing from the previous transport completion.

The full-day deterministic fault campaign retains its synchronous virtual-clock scheduler and existing assertion thresholds. Dedicated controller tests exercise the background scan and deadline buffer. The dashboard poll wake metric measures sleep overshoot. Network and inline database or reporting delays are tracked separately or require measurement in supervised validation.
A separate three-request concurrency probe using the default 6.5 s setting measured mock transport starts 6.513047 s and 6.511955 s apart.


## Recovery coverage

- The controller fixtures exercise a stalled candle scan, fresh and missing quotes in the advance window, and an open position through a streaming disconnect, failed REST fallback and recovery. Exits use observed prices and actual simulated decision times.
- The adapter fixtures exercise early sleep return, dispatch preemption, concurrent priority, HTTP 429 cooldown, HTTP-date Retry-After, repeat and out-of-order updates, missing depth, wall-clock rollback, silent transport, expired authentication and reconnect subscription recovery.
- Existing checkpoint, portfolio, simulated broker recovery and nine full-day regime cases cover duplicate protection, restart, independent holdings and missing data at session close. The accelerated fault campaign retains its established synchronous execution and cutoff checks.
- Real SFeed framing and entitlement, missed market movements, actual broker rate limits, and comparative resource use of the entire live pipeline still require independent evidence.


The five-symbol missing-cutoff fault case exercised 257 checkpoint commits, retained two open positions and recorded zero exits. On the contended Windows host, research SQLite writes took 281.618 ms mean and 1,583.604 ms maximum. Whole report publication, including persistence, took 863.813 ms mean and 4,411.201 ms maximum. Both database quick checks passed. These figures establish measurable inline I/O in the offline workload. They do not attribute the December 29 gap to SQLite.


## Regression results

| Verification | Result |
| --- | --- |
| Fetched main `49504c1` | Windows backend discovery passed 579 tests in 946.861 s. [Main CI](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52556906026) passed. |
| Feature milestone | Windows backend discovery passed 584 tests in 991.112 s. The initial Edge suite passed all 30. |
| Phase 7 focused offline checks | 106 execution and strategy tests passed during development. Supplemental replay, recovery and stream tests passed. After preserving the cooldown status shape, the targeted market-data and pacing run passed 25, and the operational readiness and market-data run passed 17. |
| Windows Edge rerun | 29 cases passed and one exceeded the test timeout under concurrent local load. The isolated retry on the corrected code passed the timed-out case. |
| Architecture and build | Six architecture checks and the Windows TypeScript and Vite build passed. |
| Deterministic fault campaign | Both scenarios passed. The recoverable scenario closed both positions and the missing-cutoff scenario preserved both positions without simulated exits. |
| Corrected feature CI at `aede332` | 593 backend tests ran in 146.016 s with 3 skips. TypeScript, the production build and 30 Chromium browser tests passed. [GitHub Actions](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52593553003) |

The head-workflow retry followed a transient HTTP 503 in the first research status read after starting PAPER. After moving journal schema initialization ahead of worker startup, the Windows controller, research API and independent portfolio group passed 41 tests. The new regression held the worker before its first report and verified a read-only query against the initialized schema.
