# Working on India Night Trader

India Night Trader researches Indian equities, runs simulated PAPER sessions and supports explicitly supervised Kotak Neo orders. Python, FastAPI and SQLite serve a React/TypeScript/Vite dashboard.

## Start here

- Point any coding agent to this file explicitly if it does not discover repository instructions. For ChatGPT or agents without workspace access, attach this file and the relevant task documents.
- Read the [documentation index](docs/README.md), [project status](docs/PROJECT_STATUS.md), [roadmap](docs/ROADMAP.md) and the relevant [task routing](docs/ai/TASK_ROUTING.md) row. Use headings and targeted searches to limit scope.
- Locate exact files using the [file map](docs/ai/FILE_MAP.md). Read [current state](docs/ai/CURRENT_STATE.md) or [last session](docs/ai/LAST_SESSION.md) when needed. Consult [context](docs/ai/PROJECT_CONTEXT.md), [known issues](docs/ai/KNOWN_ISSUES.md), [coding rules](docs/ai/CODING_RULES.md) and [dependencies](docs/ai/MODULE_DEPENDENCIES.md) as needed.
- Aim for roughly 2,000–3,000 tokens of initial routine context. Search symbols before opening large files and review Git diffs. Skip generated files, dependency folders, historical logs and unrelated guides. Expand inspection for safety, architecture and complex debugging.
- Check the branch and working tree before editing. Preserve unrelated changes and work on a dedicated branch for refactors. Use small commits and keep merges and pushes under operator control.
- Keep signal generation independent of broker writes, PAPER isolated from order placement and business logic outside HTTP routes. See the [architecture](docs/ai/ARCHITECTURE.md).
- Run relevant [offline tests](docs/ai/TEST_COMMANDS.md), record actual results and update the rolling handoff. Work one step at a time and add dependencies only when required. Record architecture decisions in [docs/architecture](docs/architecture/README.md). Keep credentials, account identifiers, tokens and private broker outputs out of Git and documentation.

## Definition of done

Documentation maintenance is part of the definition of done for every development task.

Whenever functionality, architecture, APIs, configuration, database schemas, security controls or trading workflows change, update the corresponding documentation, README, project status, roadmap and changelog before completing the task.

Documentation must reflect actual implementation and verified test results. Clearly distinguish planned features from implemented and live-verified features. Never document unverified functionality as completed.

Keep discovery PAPER-only. Report sampled coverage separately from master size. Never apply a current instrument universe or later quotes to historical holdout decisions. Preserve open positions when changing selection workflows.

## Key trading safeguards (do not weaken)

- PAPER is the default. LIVE_AUTO is disabled. LIVE_TEST broker writes require explicit operator authorization per action.
- MIS confirmations are date-scoped: `require_mis_current()` revalidates `mis_eligibility_confirmed` and `mis_cutoff_confirmed` against today's India trading date before every MIS entry preview/placement. Never carry confirmations forward to a new date.
- Verified cash excludes collateral. `verified_cash()` uses reported cash (NotionalCash), optionally raised only by a confirmed pay-in when pay-out and used-margin fields are present, deducts payouts and used margin, and caps the result by Net and broker avlCash. A zero NotionalCash does not by itself block allocation, but collateral-only balances cannot fund a buy.
- Net is used as the primary available margin/buying-power variable for budget caps and display, never as a substitute for verified cash in funding checks.
- Never submit real orders, bypass funding safeguards, or enable LIVE_AUTO when preparing the application for independent testing.
- News intelligence is research context only: never connect news scores to strategies, entry/exit rules, risk limits or orders. Keep deterministic classification/scoring primary, optional AI loopback-only and supplementary, news storage isolated, and point-in-time research free of look-ahead bias.
- Keep scheduled news monitoring disabled by default and enforce the code-owned provider permission matrix. Use synthetic imports and disposable news SQLite journals for offline verification. See the [provider permission matrix](docs/guides/news-provider-permissions.md) and [test commands](docs/ai/TEST_COMMANDS.md).
