# Documentation index

- [Project status](PROJECT_STATUS.md), [development roadmap](ROADMAP.md), [changelog](CHANGELOG.md)
- [System overview and API map](architecture/system-overview.md), [architecture decisions](architecture/decisions.md)
- [Market data](architecture/market-data.md), [session management](architecture/session-management.md), [database schema](architecture/database-schema.md)
- [Live execution runbook](architecture/live-execution.md), [risk management](architecture/risk-management.md), [strategy integration plan](architecture/strategy-integration-plan.md)
- [Local setup](guides/local-setup.md), [dashboard guide](guides/dashboard-guide.md), [Kotak authentication and IPv4](guides/kotak-authentication.md), [MIS policy verification](guides/mis-policy-verification.md), [troubleshooting](guides/troubleshooting.md)
- [Test results](testing/test-results.md), [strategy validation and holdout](testing/strategy-validation.md)
- [Strategy research platform architecture](architecture/strategy-research.md), [strategy research user guide](guides/strategy-research.md)
- [Oracle Cloud deployment plan](deployment/cloud-deployment-plan.md)
- [AI handoff for supervised MIS testing](AI_HANDOFF.md)

**Implemented** means present in the code. **Mock-tested** means exercised without a real broker. **Live-verified** marks a specific observed production result. **Pending** means verification or a prerequisite remains. **Planned** means the feature is outside the current implementation.

- [Supervised MIS pilot and recovery](guides/supervised-mis.md)
- [Inventory and transaction charges](architecture/accounting.md)

### December 26, 2026 · Phase 5 independent verification follow-up

Independent review fixed stale quote marks after fully rejected batches, independent portfolio inputs for newly added strategies, report-export/SQLite equity reconciliation and optional checkpoint timestamp decoding; it also added a nine-regime synthetic full-day matrix and a four-size synthetic resource profile. Offline backend, build and browser gates pass; live-market independent PAPER validation, long-duration soak and contract-note charges remain pending. See the [independent review](testing/phase-5-independent-review.md).

### December 24, 2026 · Strategy research platform (Phase 5)

The PAPER-only Strategy Research platform is implemented and offline-tested: isolated per-strategy virtual portfolios (`evaluation_mode: shared|independent`, shared default), one immutable market-data snapshot per update, Decimal analytics, SQLite research persistence with dedupe/classification, 15-section JSON/CSV/HTML morning reports and `/api/strategy-research/*`. The dashboard `STRATEGY RESEARCH` section has eight panels. Real-backend offline browser flows (recorded sessions, exports, independent setup inputs and process-restart recovery) passed; live-market independent-mode PAPER validation and contract-note charges remain pending. No broker writes or strategy auto-promotion exist. See [architecture](architecture/strategy-research.md), [user guide](guides/strategy-research.md) and [test results](testing/test-results.md).


See the [December 10 MIS readiness report](MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

## Dashboard MIS session date

The [MIS policy guide](guides/mis-policy-verification.md) explains dashboard session-date selection and the remaining operator reviews.

## Supervised MIS sell reliability

See the live execution architecture and supervised MIS guide for the dashboard exit checks and broker recovery path.

## MIS entry limits and duplicate orders

The supervised MIS guide explains configurable daily entry limits and the separate safeguards for duplicate orders.

## External MIS exit reconciliation

The supervised MIS guide covers local reconciliation after a direct broker exit.

## Post-trade cash verification

See risk management for the conservative post-trade Limits interpretation.


## Automated PAPER strategy session

The strategy integration guide covers starting an automated PAPER session and the dated data it requires.
The [full-day prospective PAPER runbook](guides/paper-full-day.md) covers the Windows launcher and live evidence.

- [Agent entry point](../AGENTS.md), [task routing](ai/TASK_ROUTING.md), [rolling handoff](ai/LAST_SESSION.md)
- [Phase 5 independent review](testing/phase-5-independent-review.md)
- [PAPER operational readiness and recovery](guides/paper-operational-readiness.md)
- [Phase 5.5 performance evidence](testing/phase-5-5-performance.md)
