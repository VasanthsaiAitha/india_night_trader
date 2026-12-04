# Build plan

Use the [project goal](../../README.md#project-goal) to check each milestone.

| Step | Deliverable | Done when |
|---|---|---|
| 0 | Architecture and workflow | Diagram, decisions, and plan are in the repo. |
| 1 | Local FastAPI report endpoint | GET /api/report returns the generated report. Missing report returns 503. Existing engine tests pass. |
| 2 | React dashboard with one fetch | The demo shows five simulated fills, zero open positions, and matching equity. |
| 3 | Refresh and feed status | Polling retains filters, shows the last accepted snapshot time, and flags errors without clearing the previous report. |
| 4 | Overnight paper run | With the browser closed, a paper session runs on an awake host and leaves a readable morning report and run log. |

See [build progress](progress.md) for the current step.
