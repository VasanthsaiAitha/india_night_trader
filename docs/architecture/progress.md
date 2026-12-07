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

Dashboard watcher controls are being developed on `paper-session-controls`.
The controls reuse the existing paper watcher and a separately started quote
source. Offline tests verify duplicate Start rejection, exits while paused,
resuming entries, and a graceful stop that preserves open paper positions.
