# Phase 6.3 verification

Phase 6.3 was recovered from the dirty `feature/news-intelligence` worktree at `b40139e`. It adds SQLite schema v2, the permission matrix, scheduled monitoring, dashboard alerts, session reports, blind label collection and decision-time research. The December 29 observation readiness note is preserved as historical evidence.

## Independent review

- FastAPI shutdown now drains the worker thread before relinquishing the SQLite lease. Long ticks renew their leases, paused and disabled controls preserve an in-flight lease, and lease acquisition checks persisted controls under the write lock.
- Schema initialization and version writes run in a single SQLite transaction. Alert deduplication serializes competing writers while retaining acknowledgment status.
- Daily reports retry after failure within their scheduling window. A delayed premarket report excludes observations after market open. Report generation now honors the full validated window, and Markdown encodes literal markup and link delimiters. Existing tests cover cutoff reconstruction, HTML escaping, dashboard authentication and no-store responses, and the independent label queue. Blind labeling depends on operator attestation and has no human accuracy adjudication result.
- News storage, reports and research remain isolated from strategies, PAPER decisions and broker operations.

## Offline scheduler integration

With a temporary SQLite journal and fake fetcher, a simulated HTTP 429 set a 600-second retry interval. An intervening tick skipped the provider and a fresh worker recovered successfully after expiry. Activation, pause, resume, disable, report generation, alert creation and acknowledgment worked. Two synthetic provider calls and zero external provider requests were made. SQLite integrity returned `ok` and the foreign-key check returned no rows. The separate lease regression exercised duplicate rejection during a long tick.

A 100-tick accelerated run on the same tiny fixture took 5.6719 process CPU seconds and 70.206 wall seconds on a contended Windows host. The traced Python heap peaked at 40,908 bytes during the loop. This measures incremental Python allocations in the tick loop. Process RSS and production-sized workloads were outside that sample.

## Provider status

Economic Times, Mint, CNBC-TV18 and RBI remain permission-blocked for scheduled collection. Phase 6.3 verification used local fixtures only. Prior manual live-feed checks belong to Phase 6.1. PAPER remains the default and LIVE_AUTO disabled. See the [provider permission matrix](../guides/news-provider-permissions.md) and [monitoring runbook](../guides/news-monitoring-runbook.md).

## Regression coverage

- The original full Edge run passed 29 tests with one worker. The first expanded Edge run passed 28 of 30 cases, including the real-backend synthetic news case. The mocked news case and PAPER recovery case timed out while another local regression workload was active. Both timed-out cases passed in a focused Edge run with the same assertions and tracing disabled. All 30 cases therefore passed locally across runs. Browser coverage on the real backend used an authorized synthetic import with all RSS providers disabled.
- The full Windows backend discovery passed all 579 tests in 837.826 seconds with exit code 0. GitHub Actions passed full backend discovery, the production build and the complete Chromium Playwright suite on the final source revision. See the [run for c9d63dc](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52546998675).
- The Windows TypeScript check and Vite production build passed, producing 69 modules. The final targeted Windows runs passed 114 news tests in 122.163 seconds and six architecture checks in 11.105 seconds.
- A shutdown probe held the in-flight tick open during cancellation and verified lease release occurred after the tick returned.
- A bounded research query selects candidates by immutable first observation and reads event rows, matches and corrections in one SQLite snapshot. The candidate cap still bounds historical coverage.

## Strategy Research and News Intelligence integration

The integration used `main` at `bbe25bd` and `feature/news-intelligence` at `6ea941c`. The local backup tag is `pre-merge-news-intelligence`. Git reported nine documentation conflicts and no source conflicts. Source and test files match the feature tip. Existing feature-worktree edits and runtime evidence stayed in their original worktrees.

| Check | Result |
| --- | --- |
| Full backend regression | All 579 passed in 420.300 seconds with no browser workload. The earlier concurrent run timed out in one PAPER crash-recovery test, which passed alone in 3.850 seconds before the full rerun. |
| Architecture boundaries | 6 passed |
| Targeted News Intelligence | 114 passed |
| Accounting, news persistence and migration, independent PAPER portfolios | 34 passed |
| Disposable news, research and execution journals | Integrity check returned `ok` on all three, with no foreign-key violations. News v1 migrated to v2 and retained legacy data. |
| TypeScript and production Vite build | Passed, 69 modules |
| Playwright | All 30 passed in a single Chromium run with one worker, 8.6 minutes. The initial two-worker Edge attempt was stopped after two timeouts. |
| Local startup and navigation | Vite and FastAPI started on loopback. A separate browser smoke navigated Strategy Research, News Intelligence and Strategy Intelligence. |

The tests covered independent PAPER portfolios through startup, checkpoint recovery, dashboard display and report export. The News Intelligence browser tests used synthetic imports and exercised scheduler controls and alerts. Fresh journals start with the scheduler disabled. Scheduled retrieval remains blocked for all four built-in providers until authorization is documented. Architecture checks preserve the boundary between news research and trading. PAPER remains the default and LIVE_AUTO remains disabled. Integration verification used no broker APIs, live news collection or real orders and changed no strategy parameters.

The PAPER closeout findings remain open. The maximum accepted-quote gap was 104.973 seconds, two simulated cutoff exits were recorded 185.714 ms late, and observed request spacing was 15 ms below the configured interval. See the [December 29 closeout](dec-29-pre-merge.md#december-29-closeout-and-merge).
