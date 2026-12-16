# Working on India Night Trader

- Read the [documentation index](docs/README.md), [project status](docs/PROJECT_STATUS.md), [roadmap](docs/ROADMAP.md), and the files needed for the current step.
- Work one step at a time. Reuse existing code and add dependencies only when the task calls for them.
- Report the change, verification and next step briefly. Record architecture decisions in [docs/architecture](docs/architecture/README.md).
- Keep PAPER as the default and LIVE_AUTO disabled. LIVE_TEST broker writes require explicit operator authorization for the exact action. Automated tests use mocks. Keep credentials, account identifiers, session tokens and private broker outputs out of Git and documentation.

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
