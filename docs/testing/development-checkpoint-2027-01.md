# Development checkpoint readiness · January 1, 2027

The proposed checkpoint preserves the PAPER-first research work for development. Research promotion is blocked by the point-in-time and ranked replay gaps below. Commit and push approval is pending.

## Git inventory

- Local `main`, cached `origin/main` and the GitHub branch ref queried with `git ls-remote --heads origin main` all point to `8e619d9365cf8d044999b52ce062bf60a3599b4d`. Ahead and behind were both zero.
- Initial index contained 384 tracked paths. The initial worktree contained 26 modified and 19 untracked paths, with zero staged or deleted paths. This report adds one untracked file. The three groups below give the exact final inventory.
- News Shadow Evaluation, Market Data Recorder and Historical Dataset Framework were already committed and published in `8e619d9`. That commit changed 50 files and deleted none. The preceding merge introduced News Intelligence. Keep the published history and exclude already committed baseline files from new groups.
- Recommended annotated tag for the completed development checkpoint is `dev-checkpoint-2027-01-01`.

## Independent review

| Area | Verified behavior and limits |
| --- | --- |
| Scanner coverage D1–D5 | Freshness gate and candidate annotation use the same trading-date counter. Same day is zero, an intervening weekend or closed holiday contributes zero, and an eligible as-of session contributes one. Historical, fresh and scored totals use separate measured tallies against eligible instruments. Missing history produces zero historical and fresh coverage. Budget state distinguishes unavailable configuration, exhaustion and circuit breaking. The daily counter uses session dates, so the source comment claiming Monday pre-open Friday age zero conflicts with the implementation. Historical research mode also labels old evidence fresh by policy even though it retains its age. |
| Dashboard coverage D6 | Status includes latest coverage and a brief coverage object per history row. The dashboard depicts master, eligibility, evidence, scoring, rejections and budget states. The report claim of full field coverage is overstated. The API includes scored coverage percentage, but the panel renders scored count only. API compatibility flags and the reason breakdown are also absent as dedicated coverage fields. |
| Transaction costs | The two factors each calculate modeled entry and exit fees plus one full ask-minus-bid spread per share. Relative to midpoint that is two half-spreads. The factors keep their 0.15 risk-adjusted and 0.05 cost-efficiency weights. Both respond to the same costs through different formulas. Broker contract-note reconciliation remains outstanding. |
| January 1 journal | Read-only SQL scoped to the trading date found 272 Momentum, 228 Opening Range and 91 VWAP BUY rows, totaling **591**. There were 35 distinct BUY strategy-symbol pairs. Across BUY, HOLD and SELL there were 104 distinct strategy-symbol-side groups and 42 distinct strategy-symbol pairs. There were 12 completed trades across four symbols. The earlier discovery audit's 675 figure was corrected. |
| News Shadow | Completed flat INR 200 PAPER ORB baseline fills are evaluated against news as of entry, with unavailable and coverage-limited evidence represented and saved results displayed separately. The evaluator does not affect trading decisions. |
| Historical Dataset Framework | Permission-governed local import, isolated research store and date-gated replay are covered by offline fixtures. The replay rejects a range reaching the holdout. Production intake still needs an authorized local dataset and provenance review. |
| Entry Validation Shadow | Observer captures prospective timestamps and cost inputs, checkpoints evidence and exposes a research comparison for existing trades through the journal and dashboard. Prospective validation remains open. |
| Dynamic Selection and staged scanning | The route selects a dated master at or before the requested date and closes the cache in a finally block. The daily scanner rejects future candle dates. Pipeline and staged scan were exercised with local synthetic evidence. Current intraday and quote providers are unconfigured for the offline scan. An injected quote with a negative age can pass the stale limit. Enforce both the decision timestamp and historical horizon before wiring a quote provider. |
| Ranked Admission Shadow | Ranks contenders before allocating slots within a supplied cycle, with deterministic ordering. It records displacement and promotion and emits no counterfactual P&L. A two-cycle fixture admitted two entries under a daily limit of one. A later candidate marked fresh was admitted. The API copies the first timestamp to the rest of the cycle, so candidate-level timestamps and chronological order are not independently enforced. Treat outputs as illustrative cycle comparisons pending fixes. |
| Incremental daily pipeline | Repeat ingestion deduplicates rows and high-water resume accepts newer rows. A synthetic January 5 split changed the January 1 factor to 2. Range loading uses one end-date factor for the whole window. Older holes are skipped in resume mode unless explicitly backfilled. Gap persistence currently records at most 50 missing dates per token in a call. A synthetic older identity backfill also replaced the identity returned for a newer date. Historical adjustment and older-gap retry need explicit handling before promotion. |
| SQLite lifecycle | Recorder scopes close connections, the daily pipeline commits or rolls back and closes connections, the research journal closes explicitly, and dynamic routes close the cache. PRAGMA setup runs before some cleanup scopes, leaving an exceptional connection initialization path to harden. The focused run exposed a duplicate audit run ID when same-source imports shared a clock tick. UUID-backed IDs fix this, and a frozen-clock regression covers the collision. |
| Recorder capacity | The recorder is disabled by default. Defaults cap queued plus pending records at 10,000 and persisted observations at 1,000,000 or 90 days. Writes take batches of at most 256. Overflow may drop an older queued observation or reject a new one when pending rows occupy all capacity. Shutdown can time out with unsealed data. Retention limits rows and age, so it gives no disk-byte guarantee. Full-watchlist capture, pressure and timing need a separately authorized prospective measurement. Oracle ARM64 remains unverified. |

The February 28, 2027 engineering target is a repeatable, auditable PAPER workflow with authorized research inputs, protected holdout decisions, measured discovery coverage and recorder capacity, and explicit review for supervised execution.

## Offline test results

| Suite | Result |
| --- | --- |
| Backend regression before the run ID fix | 798 passed in 641.021 s. That run did not reproduce the intermittent error. |
| Backend regression after the run ID fix | 798 passed in 632.169 s |
| Focused feature regression | 158 passed in 123.252 s after the audit run ID fix |
| Architecture | 6 passed in 7.482 s after the fix |
| TypeScript | `tsc --noEmit` passed |
| Production build | Vite built 73 modules |
| Edge browser suite | 35 passed in 1.8 min using one worker, including the three Dynamic Selection scenarios |

The initial focused run had one SQLite uniqueness error. The fixed-clock test
verifies separate audit records at the same time and idempotent OHLCV rows.
The recorder comparison fixture retained 10 fills and 72 quote batches with no
sequence gaps. A recorder shutdown warning also appeared in the focused suite.
The runs used offline fixtures and loopback browser services. Existing
`LIVE_AUTO` rejection remained in place. The review did not contact the broker
or download external market data.

## Sensitive-file review

The file inventory and content-pattern review covered tracked and non-ignored untracked paths. It checked filenames, SQLite headers, private-key markers, common provider token shapes, JWT shapes and credential assignments. Assignment matches were confined to test or synthetic utility paths. A Git history filename check found only the environment template among the checked sensitive extensions and runtime paths. The scan checked 1,244 reachable historical blobs for SQLite headers and high-confidence token and key patterns and found no matches. This is a heuristic review. Keep the ignored local environment, databases and WAL/SHM files, market caches, reports, broker evidence, logs, virtual environment, dependency tree and browser artifacts outside the checkpoint. Share only aggregate results from local research journals.

## Proposed commits

### Add PAPER entry validation shadow and research dashboard

- `backend/analytics/entry_validation_shadow.py`
- `backend/api/routes/strategy_research.py`
- `backend/execution/paper/controller.py`
- `backend/execution/paper/strategy_bridge.py`
- `backend/persistence/research_journal.py`
- `backend/research/service.py`
- `dashboard/e2e/strategy-research.spec.ts`
- `dashboard/src/features/strategy-research/EntryValidationShadow.tsx`
- `dashboard/src/features/strategy-research/StrategyResearch.tsx`
- `docs/architecture/entry-validation-shadow.md`
- `docs/guides/entry-validation-shadow.md`
- `tests/test_entry_validation_shadow.py`
- `tests/test_strategy_research_api.py`

### Add dynamic selection, ranked admission and incremental data shadows

- `backend/analytics/dynamic_selection_shadow.py`
- `backend/analytics/ranked_admission_shadow.py`
- `backend/api/routes/dynamic_selection.py`
- `backend/main.py`
- `backend/market_data/daily_pipeline.py`
- `backend/market_data/dynamic_scan.py`
- `backend/market_data/staged_scanner.py`
- `dashboard/e2e/dynamic-selection.spec.ts`
- `dashboard/src/features/dynamic-selection/DynamicSelection.tsx`
- `dashboard/src/main.tsx`
- `docs/architecture/dynamic-selection.md`
- `docs/guides/dynamic-selection.md`
- `tests/test_dynamic_selection.py`
- `tests/test_ranked_admission_and_pipeline.py`

### Record development checkpoint verification and remaining gates

- `README.md`
- `docs/AI_HANDOFF.md`
- `docs/CHANGELOG.md`
- `docs/PROJECT_STATUS.md`
- `docs/README.md`
- `docs/ROADMAP.md`
- `docs/ai/CURRENT_STATE.md`
- `docs/ai/FILE_MAP.md`
- `docs/ai/KNOWN_ISSUES.md`
- `docs/ai/LAST_SESSION.md`
- `docs/ai/TASK_ROUTING.md`
- `docs/ai/TEST_COMMANDS.md`
- `docs/architecture/README.md`
- `docs/architecture/discovery.md`
- `docs/architecture/market-data.md`
- `docs/testing/development-checkpoint-2027-01.md`
- `docs/testing/discovery-audit-2027-01.md`
- `docs/testing/dynamic-selection-remediation-2027-01.md`
- `docs/testing/test-results.md`
