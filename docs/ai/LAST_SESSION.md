# Last session

## Market and Sector Intelligence acceptance audit

The feature branch started at PR #3 (`6c7f877`). Fetched `origin/main` at PR #4 (`b389349`), backed up the original uncommitted work in stash `83c567dc`, fast-forwarded the feature branch and reapplied the stash. Both dashboard pages are mounted. Local `main` remains at its inspected original commit. The 35 TejHQ tests were absent because of the starting commit. The final offline suite passed 896 tests in 481.383 seconds (843 prior tests plus 53 intelligence tests, including the new route regression). All 40 headless Edge tests, six architecture checks, TypeScript and the production build passed.

The mounted routes accept only explicit offline research requests at completed pre-holdout dates. Four-mode comparisons run with shared underlying candles. Ranked admission remains separate and needs timestamped signal cycles. Local index prices, dated membership, and an eligible dated master are still missing. The audit used no broker connection or external price data. [Architecture and data gates](../architecture/market-sector-intelligence.md)

## TejHQ market data integration audit

Replaced the staged provider wrappers and placeholder routes with a bounded local pilot using the existing daily pipeline and staged scanner. The final isolated backend run passed 843 tests, including 35 integration tests, and all 36 Edge tests passed with a synthetic dated-snapshot fixture. The operator's remaining gate is the evidence for NSE access and retention rights. [Commands and results](../testing/test-results.md#tejhq-market-data-integration-audit) · [Pilot guide](../guides/market-data-pilot.md)

## Ranked admission review follow-up

The full offline backend regression passed 808 tests in 300.794 seconds. The 6 architecture tests, TypeScript and Vite production build, and 3 Dynamic Selection Edge browser tests also passed.

Saved the eligible symbols in scanner evaluation order for the dashboard comparison. Promotion and displacement entries now include the cycle timestamp and preserve differences in admission timing.

## Point-in-time replay

The full offline backend regression passed 806 tests in 505.495 seconds on `feature/point-in-time-replay`.

Implemented replay timestamp validation, per-policy occupancy and daily limits, effective and known-date corporate-action adjustment, and out-of-order identity backfills. Added synthetic regressions for direct replay, API parsing, the dashboard request and schema migration.

Offline verification passed 135 targeted backend tests, 6 architecture tests, TypeScript and the Vite production build, and 3 Edge browser tests.

## Independent checkpoint audit

Read-only reconciliation confirmed 591 BUY rows and 12 trades across four symbols. Synthetic probes reproduced an overrun of the daily entry limit across ranked replay cycles, admission of future evidence marked fresh, and a future split affecting an earlier daily window. The checkpoint report records the verification and outstanding gates.

[Independent checkpoint review](../testing/development-checkpoint-2027-01.md)


## Intelligent Dynamic Stock Selection (Shadow)

### Independent verification of the prior remediation (found 6 defects)

Before building anything, the previous session's claims were re-verified against
the code and the original January 1 records. Six confirmed defects were found and
fixed:

1. **Session-age off-by-one** — the gate counted `as_of` itself (same-day → 1)
   while `_freshness` counted days after it (same-day → 0). Both now share
   `_session_age()`: same-day = 0, weekends/holidays add nothing.
2. **`instruments_with_historical_evidence` was an alias of `evaluated`** —
   reported 2 when every symbol lacked history. Now counted per candidate.
3. **`coverage_percentage` reported 100% when nothing had fresh evidence** —
   `stale_daily_evidence` excluded *missing* data. Now measured.
4. **`instruments_actually_scored` read a counter that was never written** —
   `note_missing("no_score_possible")` had zero write sites. Now measured.
5. **`quote_budget_exhausted=True` when the budget was 0/unconfigured** —
   `0 >= 0`. Replaced with a `*_budget_state` of `not_configured` / `available`
   / `exhausted` / `circuit_broken`.
6. **0 of 13 coverage metrics reached the dashboard** — the status route dropped
   `coverage_report` and the panel never rendered it. Both fixed.

Two prior claims did **not** survive verification:

* The **transaction-cost "double weighting" never existed**. The weights are
  unchanged (0.15 / 0.05) and each cost is counted once in each factor. The
  change altered the spread basis (the earlier `spread/2` under-counted a
  round trip that crosses the spread twice). Docstrings corrected.
* The claimed **"13 new tests"** is accurate, but the earlier report also
  mis-stated the reconciliation: 272 + 228 + 91 = **591**, so the review's own
  figures contradict its 675. **591 is what the records support**; no 84-signal
  cohort exists.

### Phases 2–4 implemented

* `backend/analytics/ranked_admission_shadow.py` — first-eligible vs ranked
  admission over frozen decision cycles, identical limits, deterministic
  tie-breaking, no look-ahead, **no hypothetical P&L** (`profitability_claimed`
  always false).
* `backend/market_data/daily_pipeline.py` — isolated incremental SQLite daily
  store: high-water-mark resumes, PK dedupe, calendar/weekend/holiday/future and
  OHLC validation, corporate actions with provenance, historical identity
  windows, coverage and gap detection.
* `backend/market_data/staged_scanner.py` — seven configurable stages with
  measured, attributed drop-off. `shortlist_size` is advisory and never
  truncates; `NO SUITABLE_STOCKS` stays valid.
* Routes `POST .../staged-scan` and `POST .../ranked-admission`; the dashboard
  renders the coverage panel, freshness age and the admission comparison.

### Verification

Backend **798 tests OK** (568.4 s); architecture **6 OK**; dashboard build OK
(73 modules); Edge Playwright dynamic-selection **3 passed**. Measured synthetic
scans: 100 → 0.26 s, 500 → 1.34 s, 1,000 → 2.59 s, 2,500 → 6.0–6.8 s at ~85 MB
peak RSS (Windows x64 dev host — **not** Oracle ARM64).

No commits or pushes. PAPER only; no broker contact; no external downloads;
baseline, Entry Validation Shadow, LIVE_AUTO-disabled and recording-disabled all
unchanged. See [architecture](../architecture/dynamic-selection.md).

### Earlier session record

The independent acceptance review returned ACCEPT WITH FIXES:

### Corrections Implemented

1. **Daily Data Freshness Gate**: Added configurable freshness gate based on completed NSE trading sessions with weekend/holiday handling, future data prevention, and historical research mode. Rejects outdated daily evidence for current ranking.

2. **Transaction Cost Scoring**: Risk-adjusted and cost-efficiency factors use modeled round-trip fees and the full bid–ask spread per share. Their weights are unchanged.

3. **Scanner Coverage Reporting**: Added comprehensive coverage reporting showing total master instruments, eligible instruments, instruments with historical/fresh evidence, instruments scored, missing data, stale evidence exclusions, budget exhaustion, selected/rejected instruments and coverage percentage.

4. **Signal Count Reconciliation**: Investigated January 1 SQLite records. Actual counts: Momentum BUY: 272, ORB BUY: 228, VWAP BUY: 91 = 591 total (not 675 as claimed in review). Across all sides, there were 104 distinct strategy-symbol-side groups and 42 distinct strategy-symbol pairs.

5. **Ranking Before Admission**: Designed research-only shadow experiment for comparing first-eligible vs ranked candidate admission. Implementation planned for next phase.

6. **Full Market Coverage**: Designed staged scanner approach for 2,471 eligible instruments with resource estimates and Oracle ARM64 compatibility. Implementation planned for next phase.

### Testing

Added 13 comprehensive regression tests covering:
- 29-day-old historical evidence rejection
- Weekend and holiday handling
- Missing evidence handling
- Future data exclusion
- Historical research mode
- Cost scoring consistency
- No double weighting verification
- Coverage report structure
- Coverage percentage calculations
- Quote budget exhaustion
- Intraday budget exhaustion
- 2,500-instrument synthetic universe
- Signal count consistency

**Test Results**: All 53 dynamic selection tests pass (40 baseline + 13 new). Full backend suite continues to pass.

### Safety Maintained

- PAPER research only, no broker contact
- No market session launch
- No external market downloads
- No changes to production strategy rules
- Entry Validation Shadow preserved
- All existing uncommitted work preserved
- LIVE_AUTO remains disabled
- Recording remains disabled
- No commits or pushes made

### Documentation

Comprehensive remediation report: `docs/testing/dynamic-selection-remediation-2027-01.md`

The fixed 14-symbol baseline, trades, positions, risk limits, orders and the Entry Validation Shadow remain unchanged. Scores are rankings, not profit probabilities. NO SUITABLE STOCKS is valid. The scanner contacts no broker and makes zero live calls by default.

**Next**: Implement ranking before admission shadow experiment and enhance full market coverage with batch processing capabilities.

## PAPER Entry Validation Shadow

Implemented opt-in capture and trade-removal comparisons. The full offline backend suite passed 699 tests before the fill-ordinal refinement. The subsequent PAPER, checkpoint, research API, journal and architecture regression run passed 132 tests. The dashboard production build and all three Strategy Research Edge tests passed. Continue with the next supervised PAPER session using the [operator guide](../guides/entry-validation-shadow.md). Keep the primary scan threshold at 60 seconds during prospective observation.

The [Phase 7.1 trade audit](../testing/phase-7-dec-30-trade-audit.md) supersedes the automated partial closeout for trade reconciliation. Mandatory exit and live dashboard checks remain outstanding.

## December 30, 2026 PAPER validation

The supervised Kotak REST session ran at `4198e0c`. The last recorded worker state was **complete** and the automated evidence assessment was **PARTIALLY VERIFIED**. The maximum accepted quote gap was 16.962166599998454 seconds, the minimum recorded REST spacing was 7.353554700001041 seconds, and recorded database write failures were 0. SQLite snapshot integrity results were {'research.sqlite3': ['ok'], 'strategy-checkpoint.sqlite3': ['ok']}. The Phase 7 merge gate remains open pending reconciliation and review of the local evidence archive.

## Phase 7

See the [rolling Phase 7 checkpoint](../AI_HANDOFF.md#phase-7-checkpoint), the [timing investigation](../architecture/execution-reliability.md) and the [supervised validation runbook](../testing/phase-7-live-validation.md).

December 29 integration used main base `a9b6a01`, backed up by `backup/main-before-strategy-research-2026-12-29`. The supervisor logging correction is committed at `81e9d71` and included in merge `eff3db9`. The local archive preserves the session and operations artifacts with 24 file hashes verified against the originals. See the [closeout and merge record](../testing/dec-29-pre-merge.md#december-29-closeout-and-merge) for open issues and regression results.

## December 29, 2026 — Phase 6.3 monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](../testing/news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

## December 29, 2026 — News observation readiness

Verified the news branch at `b40139e`. Phase 6.3 has no persistent scheduler. The dated PAPER configuration supplied 14 distinct watchlist symbols through a read-only file read. The research supervisor logged that it was waiting for its 09:10 IST launch. No news listener or collection worker was started.

The offline review copied the December 28 journal into the ignored `output/news/observation-2026-12-29` directory. SQLite quick check and 24 targeted provider/research tests passed. The report and JSON record 245 prior articles, 12 watchlist articles across 10 symbols, zero new requests, and the conservative timestamp boundary for later trade comparisons. ET and CNBC-TV18 authorization for this workflow remains unconfirmed. Mint restricts automated access and caching. RBI supports RSS aggregation and accurate attributed reproduction, with transformed excerpt use still unconfirmed. See the observation directory for the permission review and coverage limits.

Phase 6.2 local verification passed 550 backend tests (751.621 s), 85 targeted news tests (22.887 s in the final targeted rerun), six standalone architecture checks (2.187 s), TypeScript and the production Vite build (68 modules), and 29 Edge Playwright tests (1.7 minutes). The three targeted News Intelligence browser cases also passed.

Phase 6.1 recovered one isolated live refresh with 245 articles and verified the saved point-in-time API responses. Phase 6.2 implements receipt-time observation, deterministic business/price evidence, company role attribution, conservative contract grouping and dashboard detail improvements. The 245-row replay is an offline diagnostic. Human accuracy adjudication and provider permissions for broader use remain open. See the [live verification](../testing/news-live-verification.md) and [quality evaluation](../testing/news-quality-evaluation.md).

## December 28, 2026 - Breaking News Intelligence (Phase 6)

Worked on isolated worktree `C:\Users\aitha\Documents\india_night_trader_news` on branch `feature/news-intelligence` (branched from `f2d1889`, the `feature/strategy-research-platform` tip). No changes were made in `india_night_trader` (`main`) or `india_night_trader_strategy_research`; nothing was merged into `main`. Implemented Phase 6 in four logical commits: `e6c251d` (free RSS providers and isolated news persistence), `3681fbb` (deterministic matching/classification/scoring, optional loopback AI, look-ahead-safe research and service orchestration), `17e5f56` (authenticated `/api/news/*` API, `NEWS INTELLIGENCE` dashboard view and isolated Playwright harness) and the final tests/docs commit (this file). Only `feature/news-intelligence` is pushed; PAPER remains default and `LIVE_AUTO` disabled.

- **Providers:** four free public RSS feeds live-verified December 28, 2026 (HTTP 200 XML) and registered with attribution/terms notes: Economic Times Markets (50 items), Mint Markets (35 items, localized `pubDate`), CNBC-TV18 Markets (200 items, capped at 150) and RBI Press Releases (10 items, naive `pubDate` as IST). Excluded: Business Standard and Moneycontrol (HTTP 403), NSE automated collection (terms) and PIB RSS (redirected to Hindi feed). Conditional GET, `Retry-After`/exponential backoff, global cooldown, in-process refresh lock and retention pruning apply; there is no background scheduler.
- **Storage and analysis:** isolated `output/news/news.sqlite3` schema version 1 (`news_meta`, `news_events`, `news_symbol_matches`, `news_corrections`, `news_providers`, `news_ingest_runs`, `news_imports`). Preserves `published_at` (including inferred/clamped flags) and `first_observed_at`, cross-source duplicate provenance and append-only correction before/after snapshots. Curated 81-profile NSE matcher (`news-match-v1`) with ambiguity guards (`ITC`, `LT`, `IDEA`, `YES` and guarded lowercase/title-case mentions); deterministic keyword ruleset `news-rules-v1` and heuristic scoring `deterministic_heuristic_v1` with 24 h half-life decay and 72 h conflict dampening (`calibrated_probability: false`). Optional loopback-only `LocalHTTPAnalyzer` disabled by default, strict JSON schema, supplementary evidence only; mock-tested only, no live local model endpoint verified. Authorized `POST /api/news/import` audits into `news_imports` and uses import time as `first_observed_at`.
- **API, dashboard and research:** eight authenticated `/api/news/*` routes reuse dashboard loopback/header/origin checks with `Cache-Control: no-store` and 403/404/409/422/429/503 mappings. `NEWS INTELLIGENCE` dashboard section has overview/disclosures and refresh, provider health, symbol summary/conflicts, filterable feed, event explanation panel and point-in-time research. Research requires explicit-offset `as_of`, enforces both publication and first-observation visibility, uses `effective_time = max(...)`, reverts later corrections, re-evaluates duplicates, uses stored matches and never contacts providers.
- **Verification:** full backend suite **545 tests OK** in 456.333 s (463 baseline + 80 news tests + 2 new architecture guards; `python -B -m unittest discover -s tests -q`); 6 standalone architecture checks passed (9.666 s); targeted news tests 80 passed (13.329 s); dashboard `npm run build` passed (`tsc --noEmit && vite build --configLoader runner`, 68 modules, 4.19 s); full Edge Playwright suite **29 passed** in 3.4 min with one worker, isolated ports 18212/15284 and `E2E_PYTHON` pointing at the main checkout venv (26 baseline + 3 new `news-intelligence.spec.ts` mocked-API tests). Fed provider checks are live; AI is mock-tested only. Details in [test results](../testing/test-results.md), [news architecture](../architecture/news-intelligence.md) and [guide](../guides/news-intelligence.md). No real orders, broker writes, production journals, credentials or holdout reads occurred.

See the [December 29 pre-merge review](../testing/dec-29-pre-merge.md) for the current research worktree handoff.

Phase 5.5 continuation verified the detached soak summaries, stdout and per-minute monitor samples, and recovered the detached backend wrapper result (463 tests, exit 0). Both saved fault scenarios passed the checked-in validator. The pacing model reproduced 97.5 s between quote observations and 150.5 s candle age at first quote for 14 symbols. All four architecture checks passed again. The original main checkout passed Monday's launcher preflight again with 14/14 symbols, and the target report directory was absent. The prepared config, launcher and runner match the feature branch. GitHub Actions passed backend unittest, dashboard build and Playwright for the prior feature tip, [56cd8bf](https://github.com/VasanthsaiAitha/india_night_trader/actions/runs/52126366872).

December 27, 2026 Phase 5.5 operational verification on `feature/strategy-research-platform` (branch HEAD before the final docs/utility commit: `d9821e0`, not merged into `main`). Earlier Phase 5.5 commits on the branch are `8e9ad8a` (guarded SQLite writes and pacing simulator), `e13442c` (PAPER health/readiness/review regressions), `c8b9433` and `d9821e0` (verification records); CI run `52073353277` for `d9821e0` completed `success` (unittest, frontend build, Playwright E2E). This pass added `scripts/utilities/fault_campaign_paper.py` and documentation; no trading behavior, freshness rule or cutoff safeguard was changed, no live broker request/order occurred, and the prepared December 28 config/launcher were untouched.

- **Wall-clock synthetic soaks (offline, detached WMI monitor, disposable SQLite):** one-hour `--seconds 3600` (internal 3,600.342 s, monitor 3,602.079 s) and 6 h 15 min `--seconds 22500` (internal 22,500.196 s, monitor 22,501.532 s) with `--symbols 5 --mode independent --regime failed_breakout` both exited 0 with `status: complete`: 378 checkpoint commits/transactions, 6,560 research row changes, 1,740 candle calls, 360 quote batches, injected disconnect+stale with 120-synthetic-second interruption and 1 recovery, 0 consecutive failures at end, 0 database write failures, 4 fills, 2 closed trades, 0 open positions. Peak working set 59,392,000 B (56.6 MiB) / 72,802,304 B (69.4 MiB), 2 threads; 60/60 and 375/375 duplicate owner-lease attempts blocked; 60/60 and 375/375 checkpoint and research `quick_check=ok`; largest report sampled 1,736,610 B / 1,738,605 B; SQLite write mean/max 53.243/410.866 ms and 27.209/406.746 ms; report publish mean/max 180.635/811.044 ms and 103.566/1,321.518 ms; final DB 2,830,336 B checkpoint / 3,891,200 B research; workspaces removed; stderr only Starlette/httpx deprecation warning.
- **Combined fault utility:** `python -B -m scripts.utilities.fault_campaign_paper` exited 0. `combined_day`: `complete`, 237/244 accepted batches (97.13%), 10 injected fault kinds, 5 provider failures, 7 recoveries, 2 `mis_cutoff` exits, 0 open, 0 DB failures, both DBs `quick_check=ok`. `cutoff_missing`: expected `incomplete`, 2 open positions, 25 consecutive failures, 0 recoveries, 257 checkpoints, both DBs `ok`, 0 DB failures.
- **Reliability/pacing findings (documented, not implemented):** serial-scan model worst quote gap `(N + 1) × 6.5 s` and worst candle age `66 + (N - 1) × 6.5 s` (14 symbols 97.5 s / 150.5 s; 20 symbols 136.5 s / 189.5 s); scans stop starting 15:02 IST for a 15:05 deadline with quote-only monitoring to 15:30; open symbols always quoted; accepted-bid-only cutoff exits; rejected batch clears marks; missing exit quotes at close keep checkpoint and force `incomplete`; live `_evaluate_live_symbol` has no candle-age threshold. Improvement options in the performance doc: quote interleaving/SFeed evaluation, candle-age guard, observability, incremental-candle contract probe.
- **Monday readiness (offline, no session started):** research-worktree `check-paper-readiness.cmd` with `PAPER_PYTHON` exited 0 (all local checks `PASS`; broker/dated master, target report dir, dashboard worker ownership `NOT VERIFIED`; 0 watchers; 332.57 GiB free). Main checkout (`main` `a9b6a01`, clean) `start-paper-full-day.cmd --validate-only` passed for 2026-12-28 with 14/14 symbols and 6.5 s pacing; target output dir absent; prepared config/launcher blobs match feature branch. Research worktree lacks `.venv`/`output/discovery`, its `start-paper-full-day.cmd` fails (does not honor `PAPER_PYTHON`), and its `run_paper_full_day.py --validate-only` with external Python fails for missing cached NSE master. Main lacks Phase 5/5.5 changes; decide/provision intended checkout before launch.
- **Verification:** full backend suite 463 tests OK in 226.504 s; four architecture checks passed separately in 0.966 s; standalone `run-paper-soak.cmd --seconds 0` with `PAPER_PYTHON` exited 0 (`status: complete`, 378 checkpoints, 360 batches, 4 fills, 2 trades, peak 70,647,808 B); fault utility exit 0; CLI/readiness checks exit 0. Docs updated: performance investigation, operational readiness, full-day runbook, PROJECT_STATUS, ROADMAP, CHANGELOG, README/docs index, architecture README/strategy-research, Phase 5 review follow-up, test-results, TEST_COMMANDS, FILE_MAP and AI handoff. Prior local 463-test run and 26 Edge Playwright tests were on `d9821e0`; local Playwright/build were not re-run in this docs/utility pass (CI runs them).

December 26, 2026 follow-up on `feature/strategy-research-platform`: `90874e7` added the nine-regime synthetic full-day matrix and resource profile CLI; `1e45316` fixed stale quote marks after fully rejected batches, preferred persisted equity history in morning reports, tightened export-vs-SQLite reconciliation and hardened optional checkpoint timestamps; `318e2ae` rendered independent portfolio fields for every strategy row, added the browser regression and raised the recovery test's readiness poll to 30 s. Final offline verification passed 459 backend tests in 408.302 s, four architecture checks in 4.727 s, TypeScript/Vite (66 modules, 3.89 s) and 26 Edge Playwright tests with one worker in 6.7 min after a contended-host slowdown. The synthetic profile (complete volatile day, 30 s virtual polling, 1/5/14/20 symbols) ran in 32.7/65.2/144.8/178.5 s with research DB 1.6/4.0/9.3/12.9 MB, checkpoint 0.8/2.8/7.3/10.3 MB and peak working set 61.5/69.8/88.5/99.8 MiB (753 checkpoint commits, 2,160 equity rows, 10 fills, 5 trades, 719 quote batches). The [independent review](../testing/phase-5-independent-review.md) records the fixes, non-blocking observations and remaining live-market, long-duration and contract-note gates; readiness remains **NOT READY TO MERGE** against the complete Phase 5 checklist. No live requests, orders, production state or holdout access occurred; December 28 config/launcher unchanged.

Phase 5 independent verification continued from `8a1ab5e` on `feature/strategy-research-platform`. Local fixes are `298ec1b` (market-data and risk exits), `1f59fc8` (journal and report handling) and `08f7d8e` (real-backend browser evidence). Neither the original checkout nor the prepared shared PAPER config was modified.

Baseline was 440 backend / 23 browser tests. Final was 445 backend / 24 browser tests, including one actual FastAPI and React research path. Four architecture checks and TypeScript/Vite also passed. The [independent review](../testing/phase-5-independent-review.md) records limitations, shared-mode comparison and timings. This work used only offline fixtures.

Continued on the feature branch with `39f6772` (durable PAPER restart) `4aa315e` (partial quote batches and VWAP loss checks), and `3440b46` (interrupted checkpoint transaction rollback). Process termination, a fresh FastAPI lifespan, and accelerated close with and without quote recovery passed offline. A full synthetic shared day also matched `main`. Final verification passed 452 backend tests, 24 Playwright tests, four architecture checks and TypeScript/Vite. The [checkpoint design](../architecture/paper-checkpoint.md) documents the restart scope. A subsequent pass on this branch added actual dashboard recovery and completed model-based holding, streak, R and utilization checks. The comprehensive merge gate still includes long-duration and live-market evidence. The dashboard and finance follow-up is in `7e0d63f`, `79b41c8` and `0de1a74`. Final verification passed 455 backend and 25 browser tests, four architecture checks, TypeScript and Vite.

<details>
<summary>Prior implementation handoff</summary>

## December 24, 2026 — Strategy research platform (Phase 5)

Worked on isolated branch `feature/strategy-research-platform` in worktree `C:\Users\aitha\Documents\india_night_trader_strategy_research` (based on `main` `a9b6a01`); no push/merge. Implemented and offline-tested the PAPER-only Strategy Research platform:

- `backend/execution/paper/independent.py` + `independent_session.py`: `evaluation_mode` `shared` (default) / `independent`, experimental isolated defaults (₹100000 capital, ₹25000 max position, ₹1000 risk/entry, ₹2000 daily loss, 5 entries/day, 2 concurrent), validated `strategy.portfolios` overrides, per-strategy `DecisionEngine` books, one shared scan and one immutable frozen quote snapshot per update.
- `backend/execution/paper/controller.py` + `backend/api/dashboard.py`: independent/shared lifecycle, isolated portfolio snapshots/comparison in report and `/api/session`, research journal persistence after each report, `DashboardPaper.update_strategy()` config-only save with running-session 409 lock.
- `backend/analytics/strategy_research.py`: Decimal-over-paise closed-round-trip metrics, explicit `unavailable_metrics`, fees counted once, no double slippage, comparison ranking withheld on insufficient evidence, no pooling/auto-promotion.
- `backend/persistence/research_schema.py` + `research_journal.py`: `output/research/research.sqlite3` with sessions, deduped reports/trades/fills/signals/rejections/equity/market-data provenance and export records; classification and completion status.
- `backend/reporting/strategy_morning.py`: exactly 15 ordered sections in JSON/CSV/HTML; non-overwriting per-session directories; incomplete-session banners; estimated charges/disclosures; no investment recommendations.
- `backend/research/models.py` + `service.py`, `backend/api/routes/strategy_research.py`: 17 routes / 19 operations under `/api/strategy-research/*` with Pydantic models, dashboard auth reuse and 404/409/422/503 mapping; registered in `backend/main.py` with `ResearchJournal` in lifespan.
- Dashboard: `dashboard/src/features/strategy-research/` eight-panel `STRATEGY RESEARCH` section reusing existing React components (no new dependencies); `PaperSessionSetup.tsx` evaluation mode/portfolio fields; nav entry in `main.tsx`.

Verification (actual): full backend suite **436 tests OK** in 149.380s; architecture suite **4 passed**; `npm run build` passed (66 modules); Playwright **23 passed** with `--workers=2` (`E2E_PYTHON` main repo venv; config `workers: 2` due to local parallel load timeouts; new `strategy-research.spec.ts` 3/3 with mocked API routes). No live broker calls, orders, production journal/cache/holdout reads; statement charges, live independent-mode PAPER validation and real-backend browser flows remain pending. Docs updated: new `docs/architecture/strategy-research.md` and `docs/guides/strategy-research.md`, plus README/docs index/architecture/status/roadmap/changelog/testing/ai memory. Local commits on `feature/strategy-research-platform` only; no push/merge.

On December 24, 2026, the isolated branch `refactor/modular-monolith-ai-ready` refactored committed baseline `35c6594` through implementation commit `1505da5`. Backend domains, HTTP routes, dashboard features, offline checks and diagnostic paths are mapped in the [migration report](../architecture/modular-monolith-migration.md).

All 378 backend tests and 20 Playwright tests passed. TypeScript, the production build and the standalone architecture checks also passed. The canonical API booted with disposable state. The legacy PAPER CLI replayed the bundled synthetic quotes. OpenAPI matched all 20 baseline paths and 22 operations. The [test record](../testing/test-results.md) describes verification limits.

That refactor is historical. The PAPER evaluation configuration and reporting preparation were wired into the independent controller and Strategy Research platform on December 24, 2026 (see the top entry).

The post-merge PAPER bridge and architecture checks passed all 66 targeted tests.

</details>
## Phase 5.5 research branch

Local PAPER status and report telemetry, paced transport simulation, readiness checks and synthetic soak tooling were added on `feature/strategy-research-platform`. Preserve the December 28 configuration and launcher. Refer to the [Phase 5.5 evidence and limits](../testing/phase-5-5-performance.md) before treating any operational milestone as verified.

`8e9ad8a` introduces guarded SQLite writes and request pacing simulation. `e13442c` introduces PAPER operational health, launchers, review fixes and regression coverage. The 14-symbol replay saved 97.5% of research row mutations. The one-symbol comparison matched account state, fills, equity and strategy evidence. The 26-case Edge suite and the TypeScript/Vite build passed. The crash fixture occasionally hit its eight-second startup poll under contention, so it now diagnoses early exit and allows 30 seconds for the same readiness assertion.

The 900.508-second independent-book smoke completed with synthetic feed disconnection and stale-quote injection. One-hour and 6-hour-15-minute wall-clock tests, live broker pacing and dated master validation remain pending. The Windows readiness probe found no recognizable standalone PAPER watcher. The target report directory and dashboard worker ownership still require confirmation.

## PAPER recorder remediation

The recorder is opt-in and isolated from PAPER decisions. Offline equivalence and failure evidence are in the [verification record](../testing/paper-market-recording.md). An authorized prospective observation is a separate step.

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](../guides/historical-dataset-research.md)
