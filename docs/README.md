# Documentation index

- [TejHQ historical market data pilot](guides/market-data-pilot.md) · [Market data architecture](architecture/market-data.md#tejhq-historical-watchlist-pilot)
- [Dynamic Selection Shadow architecture](architecture/dynamic-selection.md) · [operator guide](guides/dynamic-selection.md) · [January 1 discovery audit](testing/discovery-audit-2027-01.md)
- [PAPER Entry Validation Shadow operator guide](guides/entry-validation-shadow.md)

[News shadow evaluation and overnight PAPER workflow](guides/news-shadow-evaluation.md).

[December 30 trade audit](testing/phase-7-dec-30-trade-audit.md) · [Reconciliation](testing/phase-7-reconciliation.md) · [Cutoff validation](testing/phase-7-cutoff-validation.md) · [Standalone monitor](testing/phase-7-dashboard-validation.md).

Phase 7 references include the [execution architecture](architecture/execution-reliability.md), [market-data streaming guide](guides/market-data-streaming.md), [offline performance](testing/phase-7-performance.md), [December 29 diagnostics](testing/phase-7-dec-29-diagnostics.md) and [supervised PAPER runbook](testing/phase-7-live-validation.md).

See the [December 29 independent PAPER closeout](testing/dec-29-pre-merge.md#december-29-closeout-and-merge) for measured timings and merge evidence.

## Phase 6.3 news monitoring

Phase 6.3 adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. See the [verification report](testing/news-phase63-verification.md).

- [Monitoring runbook](guides/news-monitoring-runbook.md), [provider permission matrix](architecture/news-permissions.md)
- [Phase 6.1 live verification](testing/news-live-verification.md)
- [Phase 6.2 quality evaluation](testing/news-quality-evaluation.md)

- [Project status](PROJECT_STATUS.md), [development roadmap](ROADMAP.md), [changelog](CHANGELOG.md)
- [System overview and API map](architecture/system-overview.md), [architecture decisions](architecture/decisions.md)
- [Market data](architecture/market-data.md), [session management](architecture/session-management.md), [database schema](architecture/database-schema.md)
- [Market and sector intelligence](architecture/market-sector-intelligence.md) (Phase 1-6 shadow engine)
- [Live execution runbook](architecture/live-execution.md), [risk management](architecture/risk-management.md), [strategy integration plan](architecture/strategy-integration-plan.md)
- [Local setup](guides/local-setup.md), [dashboard guide](guides/dashboard-guide.md), [Kotak authentication and IPv4](guides/kotak-authentication.md), [MIS policy verification](guides/mis-policy-verification.md), [troubleshooting](guides/troubleshooting.md)
- [Test results](testing/test-results.md), [strategy validation and holdout](testing/strategy-validation.md)
- [Strategy research platform architecture](architecture/strategy-research.md), [strategy research user guide](guides/strategy-research.md)
- [Breaking news intelligence architecture](architecture/news-intelligence.md), [news intelligence user guide](guides/news-intelligence.md)
- [Oracle Cloud deployment plan](deployment/cloud-deployment-plan.md)
- [AI handoff for supervised MIS testing](AI_HANDOFF.md)

**Implemented** means present in the code. **Mock-tested** means exercised without a real broker. **Live-verified** marks a specific observed production result. **Pending** means verification or a prerequisite remains. **Planned** means the feature is outside the current implementation.

- [Supervised MIS pilot and recovery](guides/supervised-mis.md)
- [Inventory and transaction charges](architecture/accounting.md)

### December 29, 2026 · Automated News Intelligence & Scheduled Monitoring (Phase 6.3)

Phase 6.3 implements persistent, single-worker news monitoring and reporting on branch `feature/news-intelligence`: a code-owned provider permission matrix mirrored into SQLite (`news_provider_permissions`), single-worker scheduler lease with heartbeat, permission-gated scheduled live refreshes (disabled by default; all four built-in RSS providers remain permission-blocked for scheduled live collection), dashboard-only alert center with deduplication and preference filters, automated pre-market briefings, intraday summaries, and EOD reports (HTML/Markdown/JSON, point-in-time safe), human quality labeling workflow with hidden prediction fields and confusion matrix evaluation, and an isolated decision-window trading research interface. News score context remains strictly research-only and never affects PAPER signals or orders. Verification: 110 targeted backend news tests OK, 6 architecture boundary checks OK, dashboard Vite build passed (69 modules), and 3 Playwright Edge browser tests passed. See [news permissions](architecture/news-permissions.md), [monitoring runbook](guides/news-monitoring-runbook.md), [news architecture](architecture/news-intelligence.md), and [user guide](guides/news-intelligence.md).

### December 28, 2026 · Breaking News Intelligence (Phase 6)

Breaking News Intelligence is implemented and offline-tested on isolated branch `feature/news-intelligence`: four live-verified free RSS providers (Economic Times Markets, Mint Markets, CNBC-TV18 Markets, RBI Press Releases) with conditional GET/backoff/cooldown, isolated `output/news/news.sqlite3` storage with duplicate provenance and correction history, deterministic NSE symbol matching (`news-match-v1`, 81 profiles with ambiguity guards), explainable deterministic classification/scoring (`news-rules-v1`, `deterministic_heuristic_v1`, 24 h half-life decay, conflict dampening, explicit non-probability disclosures), optional loopback-only AI abstraction (disabled by default, mock-tested only), authenticated `/api/news/*` routes, a look-ahead-safe point-in-time research interface, and the six-section `NEWS INTELLIGENCE` dashboard view. News scores are research context only and are never connected to PAPER signals, risk controls or orders; PAPER remains default and `LIVE_AUTO` disabled. Verification: 545 backend tests OK (456.333 s; 80 new news tests + 2 architecture guards on the 463 baseline), 6 architecture checks, dashboard production build (68 modules) and 29 Edge Playwright tests (3 news spec) passed; live checks fetched the four public feeds only and local AI remains mock-tested. See [architecture](architecture/news-intelligence.md), [user guide](guides/news-intelligence.md) and [test results](testing/test-results.md).

### December 27, 2026 · Phase 5.5 operational verification

Offline synthetic verification completed: one-hour and 6 h 15 min wall-clock soaks exited 0 with `status: complete`, zero database write failures, 0 open positions, blocked duplicate owner-lease locks and `quick_check=ok` on all samples (peak working sets 56.6 MiB / 69.4 MiB); the new repeatable `scripts/utilities/fault_campaign_paper.py` validated `combined_day` (`complete`, 10 injected fault kinds, 7 recoveries) and `cutoff_missing` (expected `incomplete`, 2 open positions). The 14-symbol serial-scan model yields a 97.5-second worst quote gap and 150.5-second oldest candle age; live-mode signal evaluation lacks a candle-age threshold and pacing improvements are documented but not implemented. Offline readiness checks passed and main-checkout December 28 validation passed (14/14 symbols), while the research worktree lacks `.venv`/dated master and its full-day launcher ignores `PAPER_PYTHON`; live startup, measured broker pacing, dashboard worker ownership and full-close evidence remain pending. See the [Phase 5.5 performance investigation](testing/phase-5-5-performance.md) and [operational readiness guide](guides/paper-operational-readiness.md).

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

## PAPER market recording

[Recorder and offline research guide](guides/paper-market-recording.md) · [Verification evidence](testing/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](guides/historical-dataset-research.md)
