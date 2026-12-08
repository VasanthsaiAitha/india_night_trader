# Working on India Night Trader

- Read the [documentation index](docs/README.md), [project status](docs/PROJECT_STATUS.md), [roadmap](docs/ROADMAP.md), and the files needed for the current step.
- Work one step at a time. Reuse existing code and add dependencies only when the task calls for them.
- Report the change, verification and next step briefly. Record architecture decisions in [docs/architecture](docs/architecture/README.md).
- Keep PAPER as the default and LIVE_AUTO disabled. LIVE_TEST broker writes require explicit operator authorization for the exact action. Automated tests use mocks. Keep credentials, account identifiers, session tokens and private broker outputs out of Git and documentation.

## Definition of done

Documentation maintenance is part of the definition of done for every development task.

Whenever functionality, architecture, APIs, configuration, database schemas, security controls or trading workflows change, update the corresponding documentation, README, project status, roadmap and changelog before completing the task.

Documentation must reflect actual implementation and verified test results. Clearly distinguish planned features from implemented and live-verified features. Never document unverified functionality as completed.
