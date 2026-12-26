# Phase 5.5 performance investigation

## Request lifecycle

The PAPER controller scans candidates serially. Each live symbol calls the same-day one-minute candles adapter once per scan, and the signal feed reuses those bars across selected strategies. Independent portfolios reuse the scan and immutable quote snapshot. The controller deduplicates the union of actionable and open symbols before sending one SDK quote batch. Candle and quote calls use one provider scheduler with 6.5-second start spacing and a shared cooldown. The default rescan interval is 60 seconds after the last scan completes, and the worker waits five seconds between loop iterations.

The historical endpoint currently sends date-only ranges. It refetches the session range and filters unfinished, duplicate and invalid bars. There is no demonstrated sub-day request contract in this work. Retaining an older reply would change freshness and recovery semantics. No transport or freshness change was made.

The earlier 14-symbol accelerated profile recorded 5,591 data operations over 375 virtual minutes, equivalent to 14.91 operations per virtual minute. It bypasses broker scheduling through its synthetic provider. The pacing fixture uses the real scheduler with virtual time, zero transport latency, one quote batch per eligible loop, a 60-second post-scan interval and the existing pre-cutoff scan stop. It assumes continuous quote demand. An SDK call is counted as one transport operation in the fixture. Wire-level SDK behavior is unverified.

| Symbols | Requests/min | Candle calls per symbol | Quote batches | Mean/max scan (s) | Mean/max quote gap (s) | Mean/max candle age at first quote (s) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 9.23 | 321 | 3,141 | 1.50 / 1.50 | 7.16 / 13 | 33.88 / 61.50 |
| 5 | 9.23 | 229 | 2,317 | 27.49 / 27.50 | 9.70 / 39 | 49.21 / 91.50 |
| 10 | 9.23 | 169 | 1,772 | 59.99 / 60 | 12.67 / 71.50 | 65.50 / 124.50 |
| 14 | 9.23 | 140 | 1,502 | 85.99 / 86 | 14.93 / 97.50 | 78.44 / 150.50 |
| 20 | 9.23 | 111 | 1,242 | 124.99 / 125 | 18.02 / 136.50 | 97.81 / 189.50 |

All sizes peak at 10 starts in a half-open rolling minute. Incremental requests per strategy are zero. At 14 symbols the first and last candle fetches start 84.5 seconds apart. Candle age is measured from the end of the latest completed candle in each synthetic response to receipt of the first quote batch after that scan. Quote age measures timestamp to receipt. With zero transport latency and zero exchange lag, integer exchange seconds yield a maximum synthetic quote age of 0.5 seconds at all sizes. The 14-symbol mean is 0.25 seconds. Set `--latency` and `--quote-lag` to model other conditions.

Quote gaps measure how long a new observation can be delayed. Actual quote timestamp ages and signal validity depend on incoming data and strategy behavior. Fresh quotes received after a scan are validated on receipt against the configured age limit. An open position can still go unobserved for more than that limit during a serial scan.

## SQLite

Periodic reports contain the full equity curve. Both equity persistence paths previously mutated every prior timestamp on each report. The guarded upsert preserves revisions for existing points, inserts new points and skips unchanged rows. Transaction boundaries, portfolio and session updates, fills, signals, audit evidence and checkpoint recovery remain intact. The report still requires full serialization and the database still receives lookups for the submitted timestamps.

The 14-symbol volatile full-day fixture at a 30-second virtual poll yielded these local measurements.

| Measure | Baseline | Guarded upsert |
| --- | ---: | ---: |
| Research row changes | 798,616 | 19,840 |
| Research write transactions | 753 | 753 |
| Checkpoint commits | 753 | 753 |
| Equity points / fills / trades | 2,160 / 10 / 5 | 2,160 / 10 / 5 |
| Research database bytes | 9,322,496 | 9,322,496 |
| Checkpoint bytes | 7,299,072 | 7,299,072 |
| Candle calls / quote batches | 4,872 / 719 | 4,872 / 719 |
| Elapsed wall time (s) | 757.683 | 743.472 |

Both databases passed `PRAGMA quick_check`. Row mutations fell 97.5%. The host was contended and the timings are single runs. In a separate one-symbol deterministic comparison at a 300-second virtual poll, replaying the baseline journal code and the revised journal against the same fixture produced identical account state, fills, equity curves, portfolio analytics and scan and verification evidence. Research row changes fell from 8,915 to 800.

With latency instrumentation on that one-symbol comparison, the mean SQLite write context fell from 154.50 ms to 79.47 ms, and mean end-to-end report publication fell from 287.14 ms to 160.66 ms. The sampled journal sidecar peak was 111,320 bytes in both runs. These measurements combine multiple operations and do not isolate individual lock waits or serialization cost. The fixture checks SQLite integrity and reconciles fill counts. Separate tests exercise concurrent writers and rollback of an interrupted checkpoint transaction.

## Health and soak limitations

Health counters cover the current worker process and reset on restart. Batch availability counts batches with at least one accepted quote. Requested-quote coverage uses accepted symbol observations divided by requested symbol observations and excludes the unsampled universe. Provider quote failures can include non-HTTP errors. Rate-limit counts and candle HTTP failures come from the read-only adapter where available. Database and report timestamps refer to successful local writes. CPU and memory are sampled for the application process and reflect other activity in that process. The full combined fault campaign remains pending.

The short shared-book smoke used one symbol and replayed a full synthetic market day over a minimum target of 30 wall seconds. It completed in 214.339 wall seconds under host contention, injected one disconnect and one stale batch, and passed SQLite integrity and fill reconciliation. Sampled Python thread count was two, peak working set reached 59,183,104 bytes, and the final research and checkpoint files were 991,232 and 581,632 bytes. The independently tested crash/restart path and repeated-429 transport fixture use separate offline tests.

A final accelerated rerun on the enhanced harness completed in 48.003 seconds. Mean report publication was 122.74 ms. A local controller status read took 0.30 ms. That measurement covers a local method call. The real-backend browser cases separately exercise the HTTP and UI paths.

The independent-book smoke completed in **900.508 wall seconds** with one symbol, compressed full-day market time, one injected disconnect and one stale batch. It recorded 378 checkpoint commits, 360 quote batches, two fills and one closed trade. SQLite integrity and fill reconciliation passed. Sampled thread count stayed at two, peak working set was 60,387,328 bytes and sampled cumulative CPU time reached 49.266 seconds. The final research and checkpoint files were 1,241,088 and 688,128 bytes. The one-hour and full-duration wall-clock presets were left for the operator because concurrent workloads contended for this host during verification.
