# Build progress

**5 of 5 steps complete.**

| Step | Status | Deliverable |
|---|---|---|
| 0 | Complete | Choose the stack and document the architecture and build plan. |
| 1 | Complete | Serve and verify the paper report through the local FastAPI endpoint. |
| 2 | Complete | Connect the React dashboard and verify the demo totals. |
| 3 | Complete | Add automatic refresh, snapshot time, and refresh error handling. |
| 4 | Complete | Verify an overnight paper session with the browser closed. |

[Build plan and acceptance criteria](roadmap.md)

## Follow-on milestone

[Read-only market data](market-data.md) is in progress. Kotak depth delivery and timestamp behavior passed an in-session stream check. Next is connecting that feed to the paper adapter.

The dashboard now shows the ten latest feed interruptions or blocked events in
New York time. Verified the event order and paper totals in Edge with mock data.

Paper Session Setup exports an engine-compatible config. Edge verification
covered price validation and a two-stock config that produced five demo fills.

Dashboard watcher controls are available on `main`.
The controls reuse the existing paper watcher and a separately started quote
source. Offline tests verify duplicate Start rejection, exits while paused,
resuming entries, and a graceful stop that preserves open paper positions.

The offline opening-range replay generates
paper rules from synthetic candles and applies them through the existing
engine. Verified a confirmed breakout with an exit, two skipped candidates,
and a tighter price cap that produces no fills. Watchlist
scanning is planned separately.

The first fixed historical batch used 20 complete shared Kotak NSE candle
sessions from September 22 to December 2, 2026. It produced 12 closed
simulated trades and 48 skipped symbol-sessions. The INR 200 starting balance
ended at INR 192.49 after modeled costs, with an INR 15.18 maximum drawdown.
The report lists 29 candidate dates excluded for missing or invalid candles.
December 4 onward is reserved for holdout evaluation.

The coverage audit found 50 candidate dates, 21 complete and 29 excluded.
September 21 was complete and older than the 20-session baseline. All 30
invalid OHLC candles were at the 09:15 open. The 21 missing candles were
later in the session. No duplicate timestamps were found. The audit
reselected the same 20 baseline dates, and the holdout remains untouched.

Re-fetching the October 28 opening candle for all three symbols reproduced
raw open prices above the corresponding raw highs. Timestamp parsing and
paise conversion preserved the inconsistency. An HCC candle at 13:57 IST
on November 12 was absent again, with valid candles on either side.
December 2 returned all 360 required valid minutes for each symbol.
The local trace report links the seven successful raw HTTP bodies.
No replacement candle was recovered, and the baseline selection and
holdout remain unchanged.

## Supervised Kotak execution

The isolated LIVE_TEST module and dashboard passed offline verification with mocked Kotak responses. PAPER is the default and LIVE_AUTO is disabled. Production order execution remains unverified. Before arming a session, confirm Kotak account eligibility and sandbox availability, then run the read-only check from the whitelisted static IPv4. See the [supervised execution runbook](live-execution.md).
