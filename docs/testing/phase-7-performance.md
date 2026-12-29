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

The serial model applies one 6.5 s slot per symbol plus one quote slot. The interleaved model illustrates one candle and one quote request per two slots. It is neither a runtime observation nor a guaranteed bound. A slow network call or SQLite/reporting contention can produce a larger gap. There is no end-to-end comparative CPU, memory, SQLite-write or scheduler-delay measurement.

The cache stage alone met the 100 ms 14-symbol target. The virtual one-second input cadence establishes fixture coverage only. The under-two-second streaming observation target and no-late-exit target still require end-to-end validation.
