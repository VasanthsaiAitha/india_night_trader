# PAPER execution reliability

With background scans enabled, derived HTML publication uses a single writer and replaces its pending snapshot with the latest immutable payload. The owner still commits recovery state, publishes JSON and journals research in order on the controller. The final HTML snapshot drains at shutdown. Failures surface to the owner. [Phase 7.1 cutoff validation](../testing/phase-7-cutoff-validation.md)

The prospective PAPER controller owns the portfolio and checkpoint writes. Live signal collection can run on one dedicated candle worker. That worker returns a scan to the controller, which publishes it and evaluates each strategy against the same validated quote batch. A slow candle scan no longer occupies the controller for the full watchlist. A single in-flight REST call can still delay the next REST quote.

The read-only Kotak adapter gates candle and quote transport starts using a shared high-resolution monotonic clock. Admission waits at least 6.5 seconds after the preceding call completes, which also protects start spacing if a caller is descheduled before dispatch. A pending quote has priority over a pending candle. The gate rechecks the interval after every sleep and retains the cooldown across both request types. An already dispatched request runs through completion. The supervised order transport is outside this path.

Operational cutoff remains 15:05 IST for the full-day profile. The controller reserves three minutes from further candle scan scheduling and, by default, makes PAPER positions eligible for a scheduled exit 30 seconds before the operational deadline. A position closes only with a validated quote and receives the actual decision timestamp. Missing data leaves open risk visible in the checkpoint and final outcome.

The opt-in stream consumes SFeed depth from an existing authenticated SDK client. Its bounded cache keeps one current quote per configured symbol and separates local monotonic receipt from exchange time. It discards duplicates and out-of-order updates, rejects incomplete depth and clears current data on connection loss. Reconnect creates a new generation. The controller can request REST quotes for missing streaming symbols through the same read-only gate. The dated CLI still selects REST by default. SFeed remains a supervised integration candidate. The synthetic and recorded adapters use the same read-only quote contract. Stream-driven reports without fills are limited to the normal poll cadence. Fill-bearing reports still checkpoint immediately.

A shadow candle builder accepts only verified trade updates with sufficient cumulative volume continuity. Its output stays outside strategy inputs and historical storage. Scheduled and risk exits use the existing portfolio engine. A multi-position exit returns each distinct fill in its original order. The diagnostic helper computes P&L and sampled excursions only from supplied observations. No persistence schema change is required.

## December 29 findings

| Observation | Code finding and evidence |
| --- | --- |
| 104.973 s between accepted quotes | The controller ran all candle requests serially before the next quote batch. Fourteen candle requests plus the next quote at 6.5 s spacing account for 97.5 s of nominal quote blackout before other work and transport latency. The closeout recorded a maximum accepted quote age of 3.675 s, so freshness at receipt and observation frequency were materially different. Quotes were batched. There is no evidence that sequential per-symbol quote calls caused the gap. |
| Two ORB exits at 15:05:00.185714 IST | The engine only qualified mandatory exits at the wall-clock cutoff, then waited for the controller to process a validated quote. That design leaves no allowance for poll phase, request latency or scheduler wake-up. The exact contribution of each delay cannot be reconstructed from the summary. |
| 6.485 s minimum across 3,411 intervals | The old pacer called sleep once and sampled immediately afterwards without rechecking the monotonic deadline. An early wake could admit a request below 6.5 s. The local Python runtime also reports 15.625 ms resolution for GetTickCount64 and 100 ns for its monotonic QueryPerformanceCounter timer. The coarse clock and one-shot wait are concrete failure modes. The summary alone cannot establish the exact cause of the archived sample. |

The closeout recorded zero database write failures. Inline reporting and checkpoint I/O can contribute latency, but the available evidence does not quantify their contribution. The timing defects do not establish why the PAPER trades lost money. See the [December 29 closeout](../testing/dec-29-pre-merge.md#december-29-closeout-and-merge).

The PAPER controller initializes the configured research journal before launching its worker so the first dashboard status read can query the schema before the first persisted report. Journal initialization errors are counted in System Health.
