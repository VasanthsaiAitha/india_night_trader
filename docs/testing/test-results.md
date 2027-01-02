# Test results

## Market and Sector Intelligence acceptance

The old branch started at `6c7f877`, before the completed TejHQ integration. The 35 provider tests returned with the fast-forward to `b389349`. The backend inventory includes the 843-test restored baseline, 52 original market intelligence tests and one additional mounted-route regression.

| Check | Result |
| --- | --- |
| `python -B -m unittest discover -s tests -q` | Final disposable working-tree copy: 896 passed in 481.383 s. Earlier working-branch run: 896 passed in 609.059 s |
| `python -B -m unittest tests.test_provider_integration -q` | 35 passed in 3.897 s |
| Targeted intelligence modules and mounted routes | 53 passed in 0.653 s |
| `python -B -m unittest discover -s tests/architecture -q` | 6 passed in 5.546 s |
| `node ./node_modules/typescript/bin/tsc --noEmit` from dashboard | Passed in 16.311 s |
| `npm.cmd run build` from dashboard | 76 modules, 14.768 s wall time |
| Headless Edge, `node ./node_modules/@playwright/test/cli.js test --workers=1 --output test-results/sector-full-final` from dashboard | 40 passed in 2.7 minutes |
| `git diff --check` | Passed |

The first browser run had 37 passes and three failures caused by an omitted list on the disabled status response crashing the view. The focused rerun passed four cases, and the final browser run passed all 40. Browser response fixtures verify bullish, bearish, missing index and membership, high volatility, empty comparisons, strategy abstention and API failure. A mounted FastAPI fixture independently verifies route protection, explicit confirmation, holdout rejection and all four scan modes with dated observations. See the [acceptance evidence and data gates](../architecture/market-sector-intelligence.md#acceptance-audit).

## TejHQ market data integration audit

The original staged file contained 34 test methods. Running `python -B -m unittest <qualified-test-method> -q` separately for each method against an isolated copy of the original index produced 26 passes, 2 assertion failures, 5 errors and 1 timeout in 21.265 seconds. The errors came from four missing circuit-breaker imports and an invalid action-test horizon. The end-to-end assertion used a Sunday, and the action-factor assertion exposed adjustment behavior inconsistent with the horizon. Budget status acquisition deadlocked by reacquiring a non-reentrant lock. The stopping timeout was 8 seconds per case.

The staged API also had five placeholder responses and lacked router registration and dashboard navigation. The provider invoked dataset adapter methods absent from the existing local reader and used ticker strings as stable identifiers. The extra identity and corporate-action tables duplicated the daily pipeline, and the action query ignored its recorded availability date. The pilot initialized the supplied database path without an ownership check, stored a free-form authorization note, and counted regular sessions only. The changelog rewrite removed 908 existing lines. The audit restored that history and consolidated the new provider notes, completion reports and verification checklist into the operator guide, architecture and this test log.

The corrected offline run used keyless-shaped synthetic snapshots, the dated EQ identity, split and availability processing, atomic SQLite imports, the existing staged scanner and the real FastAPI dashboard. The plan ran from 2026-07-27 to 2026-12-03, including Muhurat. The populated fixture stored 169 of 1,260 expected symbol-sessions across two of the 14 watchlist tickers and ranked two candidates. `PRAGMA quick_check` returned `ok` and `PRAGMA foreign_key_check` returned zero violations. A deliberately stale HDFCBANK series remained historical research evidence, and the dashboard reported zero current-market evidence. A restart preserved observations, duplicate import and late gap fill were verified, and conflicting observations or actions rolled back. Disabled and permission-blocked providers had zero transport calls. The request-control tests exercised short and daily quotas, HTTP 429 cooldown, failed probes and recovery.

| Verification command | Observed result |
| --- | --- |
| `.venv/Scripts/python.exe -B -m unittest discover -s tests -q` | Final isolated staged export: 843 passed, 974.802 s test-runner time, 1,000.558 s wall time. Earlier working-branch run: 843 passed, 1,266.112 s test-runner time. |
| `.venv/Scripts/python.exe -B -m unittest tests.test_provider_integration -q` | 35 passed, 7.091 s test-runner time |
| `.venv/Scripts/python.exe -B -m unittest tests.test_market_data_permissions -q` | 14 passed, 0.001 s test-runner time |
| `.venv/Scripts/python.exe -B -m unittest discover -s tests/architecture -q` | 6 passed, 10.442 s test-runner time |
| `node ./node_modules/typescript/bin/tsc --noEmit` from `dashboard` | Passed, 83.271 s wall time |
| `npm.cmd run build` from `dashboard` | Passed, 75 Vite modules, 17.59 s Vite time, 129.984 s total wall time |
| `node ./node_modules/@playwright/test/cli.js test --workers=1 --output test-results/playwright-final-audit` from `dashboard`, using `PLAYWRIGHT_CHANNEL=msedge` | 36 passed, 312.043 s wall time, including the real-backend market data, PAPER restart and research integration cases |
| `node ./node_modules/@playwright/test/cli.js test e2e/market-data-health.spec.ts --workers=1 --output test-results/playwright-market-data-final` from `dashboard`, using Edge | 1 passed, 28.448 s wall time. Verified all six routes reject a request without the dashboard header and accept an eligible local request, then verified the rendered coverage and refresh. |
| `git diff --cached --check` and `git diff --check` | Passed |

The local CLI import with `--synthetic --end-date 2026-12-03 --capture <fixture> --captured-on 2026-12-03` accepted one snapshot row in 2.843 seconds wall time. A concurrent-import probe using two independent pipeline instances committed the matching row once and reported a duplicate in the other run. A mock HTTP 429 passed the 42-second `Retry-After` value into the request gate and blocked the second call without invoking the HTTP transport. Test processes used disposable state and a Python socket guard that allowed loopback only. Provider documentation and policy were reviewed separately from runtime verification. No real price capture or broker session was used.

## Ranked admission review follow-up

The full offline backend regression passed 808 tests in 300.794 seconds. The 6 architecture tests, TypeScript and Vite production build, and 3 Dynamic Selection Edge browser tests also passed.


## Point-in-time replay full regression

The full offline backend regression passed 806 tests in 505.495 seconds on `feature/point-in-time-replay`.


## January 1 development checkpoint rerun

Backend regression passed 798 tests in 632.169 s after the daily pipeline run ID fix. The focused regression passed 158 tests in 123.252 s, architecture passed 6 tests in 7.482 s, TypeScript and the 73-module production build passed, and the Edge browser suite passed all 35 tests. [Independent checkpoint review](development-checkpoint-2027-01.md)


See the [December 29 merge verification](dec-29-pre-merge.md#december-29-closeout-and-merge) for merged-main regression results and independent PAPER closeout evidence.

## Dynamic Selection extension — January 1, 2027 (superseding entry)

Independent verification of the prior remediation found **six confirmed
defects** (session-age off-by-one; three coverage metrics aliased to a counter
or never written; budget-exhaustion conflated with unconfigured; 0 of 13 coverage
metrics reaching the dashboard). All were fixed. Two prior claims did not survive
inspection: the transaction-cost "double weighting" never existed (weights
unchanged at 0.15/0.05), and 591 — not 675 — is the BUY count the records
support (the review's own 272+228+91 sums to 591).

Phases 2–4 then added the ranked-admission shadow, the incremental daily
pipeline and the configurable staged scanner, plus dashboard coverage/freshness/
admission panels and two new routes. Full record:
[remediation and extension report](dynamic-selection-remediation-2027-01.md).

| Check | Result |
| --- | --- |
| Full backend unittest discovery | **798 tests OK**, 0 failed (`python -B -m unittest discover -s tests -q`, 511.4 s). 739 prior baseline + 13 dynamic-selection additions + 46 new ranked-admission/pipeline/staged regressions. |
| New module tests | **46 passed** (`python -B -m unittest tests.test_ranked_admission_and_pipeline -q`). Freshness gate (same-day age 0, weekend/holiday handling, stale/future exclusion, historical mode), coverage metrics (zero when empty, measured populations, budget state), cost scoring (single count, weight-independent), ranked admission (policy divergence, displacement/promotion, deterministic ties, no look-ahead, no P&L), pipeline (dedupe, resume, calendar/holiday/future/OHLC rejection, corporate actions, identity, coverage, gaps), staged scanner (7 stages, attribution, no forced fill, advisory shortlist), budgets ₹100–₹100,000, universes 100/500/1,000/2,500. |
| Architecture checks | **6 passed** (`python -B -m unittest discover -s tests/architecture -q`, 5.8 s). |
| Dashboard TypeScript and Vite build | **Passed** (`npm run build`; 73 modules, 4.5 s). |
| Dynamic selection browser spec | **3 passed** (`e2e/dynamic-selection.spec.ts`, 18.4 s): coverage panel with the main counts and budget states, freshness age, and the ranked-admission comparison asserting no profit figure is reported. |
| Full dashboard browser regression | **35 passed** (`npm run test:e2e -- --workers=1`, 4.3 min). |
| Measured performance (dev host, actual) | 100 → 0.26 s, 500 → 1.34 s, 1,000 → 2.59 s, 2,500 → 6.0–6.8 s; peak RSS ~85 MB. Windows x64. |
| Oracle Cloud ARM64 | **NOT TESTED.** Figures in the architecture doc are projections from dev-host measurements and require verification on target. |
| Scope and safety | PAPER only; disabled by default; no broker contact; no external downloads; no production database modification; baseline trades/positions/risk limits/orders and the Entry Validation Shadow unchanged; LIVE_AUTO disabled; recording disabled; no commits or pushes. |

## Intelligent Dynamic Stock Selection (Shadow) — January 1, 2027

Research-only dynamic scanner phase on `main` (uncommitted). All verification below is offline: synthetic fixtures, mocked providers and disposable directories only. No broker network request, credentials, cache write or order route was exercised; PAPER remains default and `LIVE_AUTO` disabled.

| Check | Result |
| --- | --- |
| Dynamic selection module tests | **40 passed** (`python -B -m unittest tests.test_dynamic_selection -q`, 2.1 s). Covers budget scenarios ₹100/₹200/₹1,000/₹10,000/₹100,000, insufficient budget, missing daily history, daily-provider failure containment, stale quotes, wide spreads, thin depth, fresh-quote acceptance, low liquidity, duplicate symbols, quote-provider throttling with circuit breaking, ranking stability, per-candidate explainability, non-probability disclosures, NO SUITABLE STOCKS, min-score floor, market-direction/sector evidence gating, intraday factor and strategy-fit explainability, shadow persistence/history, baseline non-mutation, execution independence (no broker/execution/api imports, no order attributes), no SQLite in the shadow, Entry Validation Shadow surface compatibility, controller non-interference and the authenticated API (header gate, confirmation flag, budget/baseline validation, missing-master 503, offline run + persistence). |
| Entry Validation Shadow compatibility | **24 passed** (`python -B -m unittest tests.test_entry_validation_shadow tests.test_market_ranking tests.test_discovery -q`). The entry validation shadow, market ranking and legacy discovery regressions are unchanged and passing. |
| Architecture checks | **6 passed** (`python -B -m unittest discover -s tests/architecture -q`, 4.1 s): import graph acyclic, strategies signal-only, PAPER cannot reach live execution/broker writes, news isolation, trading packages never import news, legacy paths intact. The new `dynamic_scan`/shadow modules import no broker, API or execution packages. |
| Dashboard TypeScript and Vite production build | **Passed** (`npm run build`: `tsc --noEmit && vite build --configLoader runner`; 73 modules transformed, 4.6 s; dist JS 466.28 kB, CSS 15.40 kB). |
| Dynamic selection browser spec | **2 passed** (`npx playwright test e2e/dynamic-selection.spec.ts`, Edge channel, mocked API routes): rankings/explanations/missing data/baseline comparison with authenticated-header tracking, and NO SUITABLE STOCKS as a visible valid outcome. |
| Full dashboard browser regression | **34 passed** (`npm run test:e2e`, 1.8 min, 2 workers, Edge channel): 32 baseline specs plus the 2 new `dynamic-selection.spec.ts` cases. |
| Full backend unittest discovery | **739 tests OK**, 0 failed (`python -B -m unittest discover -s tests -q`, 517.928 s) after all phase changes: the 699-test baseline plus the 40 new dynamic selection regressions. Only the pre-existing Starlette/httpx deprecation warning appeared on stderr. |
| Scope and safety | The fixed 14-symbol baseline watchlist, baseline trades, positions, risk limits, orders and the PAPER controller are unchanged; the scanner and shadow import no broker/API/execution packages; the default configuration makes zero live calls; snapshots are isolated JSON under `output/dynamic-selection/` (ignored). The market data recorder stays disabled. No real orders. |

## Phase 6.3 news monitoring

Phase 6.3 development is complete and offline-verified. It adds opt-in monitoring over isolated news SQLite schema v2, dashboard alerts, session reports, blind quality labels and point-in-time trading research. The scheduler starts disabled on new databases. All four built-in providers remain blocked for scheduled collection. Live automated provider permissions remain pending. See the [integration verification](news-phase63-verification.md#strategy-research-and-news-intelligence-integration).

Phase 6.2 local verification passed 550 backend tests (751.621 s), 85 targeted news tests (22.887 s in the final targeted rerun), six standalone architecture checks (2.187 s), TypeScript and the production Vite build (68 modules), and 29 Edge Playwright tests (1.7 minutes). The three targeted News Intelligence browser cases also passed.

The [December 29 pre-merge verification](dec-29-pre-merge.md) records the
463-test backend rerun, 26 Playwright cases, isolated readiness checks and
the remaining prospective PAPER measurements.

## Phase 6 Breaking News Intelligence (December 28, 2026)

Implemented and offline-tested on isolated branch `feature/news-intelligence` (worktree `india_night_trader_news`, not merged into `main`). Live verification was limited to fetching the four public RSS feeds with the production parser; the optional local AI analyzer is mock-tested only.

| Check | Result |
| --- | --- |
| Full backend unittest discovery | **545 tests OK**, 0 failed, 0 skipped (`python -B -m unittest discover -s tests -q`, Ran 545 tests in 456.333 s). This is the 463-test December 27 baseline plus 80 new news tests and 2 new architecture boundary checks. Only the pre-existing Starlette/httpx deprecation warning appeared on stderr. |
| Architecture checks | **6 passed** separately (`python -B -m unittest discover -s tests/architecture -q`, Ran 6 tests in 9.666 s), also included in discovery. Adds `test_news_package_is_isolated_from_trading_and_http_layers` and `test_trading_packages_do_not_import_news` to the four existing boundary checks. |
| News module tests | **80 passed** (`python -B -m unittest tests.test_news_providers tests.test_news_persistence tests.test_news_matching tests.test_news_intelligence tests.test_news_service tests.test_news_research tests.test_news_api -q`, Ran 80 tests in 13.329 s). Uses fake fetchers/analyzers and temporary SQLite databases; no provider network requests or live model calls. |
| Live provider smoke checks | Fetched public feeds with the production parser on December 28, 2026: Economic Times Markets RSS HTTP 200 XML (50 items), Mint Markets RSS HTTP 200 XML (35 items; localized `pubDate`), CNBC-TV18 Markets RSS HTTP 200 XML (200 items; parser caps at 150 with `truncated_count`), RBI Press Releases RSS HTTP 200 XML (10 items; naive timestamps treated as IST). Business Standard and Moneycontrol returned HTTP 403; NSE automated collection is prohibited by terms; PIB RSS redirected to a Hindi feed and was not registered. |
| Dashboard TypeScript and Vite production build | **Passed** (`npm run build`: `tsc --noEmit && vite build --configLoader runner`; Vite 6.4.6, 68 modules transformed, 4.19 s; dist JS 393.02 kB, CSS 14.67 kB, index 0.41 kB). |
| Playwright browser regression with one Edge worker | **29 passed, 0 failed, 0 skipped** (`npx playwright test --workers=1 --reporter=line`, 3.4 min) using isolated ports 18212/15284, `E2E_PYTHON` pointing at the main checkout venv and `PLAYWRIGHT_CHANNEL=msedge`. This is the 26-test baseline plus 3 new `news-intelligence.spec.ts` cases (mocked news API routes; full dashboard flows, empty state/local AI disclosure and unavailable API/error sanitization). The harness sets an isolated `NIGHT_TRADER_NEWS_ROOT` and `NIGHT_TRADER_NEWS_PROVIDERS=none`, so no live feeds or production journals are touched. |
| Optional local AI analyzer | **Mock-tested only** with a fake HTTP transport: `LocalHTTPAnalyzer` loopback URL validation, strict JSON schema/size caps, sanitized payload and fallback behavior are tested; no live local model endpoint (for example Ollama) was verified. Deterministic classification/scoring passes without AI. |
| Scope and safety | Offline fake fetchers, synthetic feeds, mocked API responses and disposable SQLite only in tests; no real orders, broker writes, production journals, credentials or reserved holdout reads. PAPER remains default and `LIVE_AUTO` disabled. News scores are research context only and never alter PAPER signals, entry/exit rules, risk limits or orders. |

## Phase 5.5 operational verification (December 27, 2026)

| Check | Result |
| --- | --- |
| Full backend unittest discovery | **463 tests OK**, 0 failed, 0 skipped (`python -B -m unittest discover -s tests -q`, 226.504 s; wrapper exit 0 at 228.741 s). Ran after the 6 h 15 min soak ended and with no soak/fault process active. |
| Architecture checks | **4 passed** separately (`python -B -m unittest discover -s tests/architecture -q`, 0.966 s), also included in backend discovery. |
| One-hour synthetic wall-clock soak | **Completed**, exit 0, `status: complete` (detached external process-tree monitor around `python -B -m scripts.utilities.soak_paper --seconds 3600 --symbols 5 --mode independent --regime failed_breakout`). Internal elapsed 3,600.342 s; monitor elapsed 3,602.079 s; 61 monitor samples / 60 live worker samples; 378 checkpoint commits and research transactions; 6,560 research row changes; 1,740 candle calls; 360 quote batches; injected disconnect 1 + stale 1; 120-synthetic-second interruption with 1 recovery; 0 consecutive feed failures at end; 0 database write failures; 4 fills, 2 closed trades, 0 open positions; all 60 duplicate owner-lease attempts blocked (`OperationalError: database is locked`); all 60 checkpoint and research `quick_check` samples `ok`; peak working set 59,392,000 bytes, 2 threads, 49.719 CPU s internal / 49.406 s tree; SQLite write mean/max 53.243/410.866 ms; report publish mean/max 180.635/811.044 ms; final checkpoint 2,830,336 B, research DB 3,891,200 B; workspace removed. |
| 6 h 15 min synthetic wall-clock soak | **Completed**, exit 0, `status: complete` (`--seconds 22500 --symbols 5 --mode independent --regime failed_breakout`, detached). Internal elapsed 22,500.196 s; monitor elapsed 22,501.532 s; 376 monitor samples / 375 live worker samples; 378 checkpoint commits and research transactions; 6,560 research row changes; 1,740 candle calls; 360 quote batches; injected disconnect 1 + stale 1; 120-synthetic-second interruption with 1 recovery; 0 consecutive feed failures at end; 0 database write failures; 4 fills, 2 closed trades, 0 open positions; all 375 duplicate owner-lease attempts blocked; all 375 checkpoint and research `quick_check` samples `ok`; peak working set 72,802,304 bytes (~69.4 MiB), 2 threads, 32.156 CPU s internal / 32.594 s tree; SQLite write mean/max 27.209/406.746 ms; report publish mean/max 103.566/1,321.518 ms; final checkpoint 2,830,336 B, research DB 3,891,200 B; workspace removed. Only the pre-existing Starlette/httpx deprecation warning appeared on stderr in both soaks. |
| Combined synthetic fault campaign | `python -B -m scripts.utilities.fault_campaign_paper --output <temp-json>` **exit 0** with assertions passed. `combined_day`: `complete`; 4 fills; 2 `mis_cutoff` exits; 0 open; 244 attempted/237 accepted batches (97.13% availability, 97.20% coverage); 10 injected fault kinds; 5 provider failures; 7 recoveries; 615 s synthetic interruption; max accepted quote age 0.5 s; 2 rate-limit occurrences; 2 candle HTTP failures; 227 scans; 0 DB write failures; 257 checkpoint commits; checkpoint 1,441,792 B / research 2,011,136 B both `quick_check=ok`; write mean/max 21.409/98.446 ms; publish mean/max 62.381/146.949 ms; 22.194 s. `cutoff_missing`: expected `incomplete`; 2 fills; 0 exits; 2 open; 244 attempted/219 accepted (89.75% availability); 25 consecutive feed failures; 0 recoveries; 1,454 s interruption; 227 scans; 0 DB write failures; 257 checkpoint commits; checkpoint 1,433,600 B / research 1,978,368 B both `quick_check=ok`; write mean/max 15.158/75.740 ms; publish mean/max 44.218/100.109 ms; 15.746 s. No broker calls, real orders, production databases or holdout reads; results written outside the repository. |
| Standalone soak launcher | `run-paper-soak.cmd --seconds 0 --symbols 5 --mode independent --regime failed_breakout` with `PAPER_PYTHON` set **exited 0**: `status: complete`, synthetic/independent, elapsed 20.996 s, 8 samples, 378 checkpoint commits, 360 quote batches, 4 fills, 2 trades, injected disconnect 1 + stale 1, peak working set 70,647,808 B, research DB 3,895,296 B, checkpoint 2,830,336 B; workspace removed. |
| Offline readiness probe | `check-paper-readiness.cmd` with `PAPER_PYTHON` **exit 0** (December 27): dependency imports (fastapi, httpx, uvicorn, neo_api_client), dashboard build, config/schedule validation, disposable SQLite, 332.57 GiB free disk and holdout-date guard all `PASS`; 0 standalone watchers; broker/dated master, target report directory and dashboard worker ownership `NOT VERIFIED` (separate live/ownership evidence). |
| December 28 preflight (offline) | Main checkout `start-paper-full-day.cmd --validate-only` **exit 0** for `2026-12-28`: 14/14 symbols in dated local master, 6.5-second pacing, schedule 09:15/14:30/15:05/15:30; target `output/paper-full-day-2026-12-28` absent; prepared config/launcher/runner blobs match the feature branch. Main is at `a9b6a01` without Phase 5/5.5 changes. Research worktree's full-day launcher fails (missing `.venv`; does not honor `PAPER_PYTHON`) and its `run_paper_full_day.py --validate-only` with external Python fails for missing cached NSE master. No prepared session started. |
| Scope and safety | Offline synthetic fixtures and disposable SQLite only; no live broker requests, orders, production state or holdout reads. Prepared December 28 config/launcher unchanged; PAPER remains default and `LIVE_AUTO` disabled. Live-market independent PAPER validation, measured 6.5-second broker pacing, full-close verification, launcher startup/worker ownership and contract-note charges remain pending. |

Details are in the [Phase 5.5 performance investigation](phase-5-5-performance.md) and [operational readiness guide](../guides/paper-operational-readiness.md).

## Phase 5 independent verification follow-up (December 26, 2026)

| Check | Result |
| --- | --- |
| Full backend unittest discovery | **459 tests OK** (`python -B -m unittest discover -s tests -q`; Ran 459 tests in 408.302s, OK). Adds three focused regressions (stale quote marks after a fully rejected batch, persisted equity history preferred in morning reports, optional checkpoint timestamps absent) on top of the 456-test baseline (262.043s). The host was slower during and after the browser slowdown noted below; no failures or skips. |
| Architecture checks | **4 passed** separately (`python -B -m unittest discover -s tests/architecture -v`; Ran 4 tests in 4.727s, OK), also included in backend discovery. |
| Dashboard TypeScript and Vite production build | **Passed** (`npm run build`: `tsc --noEmit && vite build`; 66 modules transformed, Vite 6.4.6, 3.89s; baseline 1.10s). |
| Playwright with one Edge worker | **26 passed, 0 failed, 0 skipped** (`npx playwright test --workers=1 --reporter=line`, 6.7 min), including the new independent-portfolio setup test, real-backend research integration and process-restart recovery. Earlier baseline: 25 passed in 48.8s with two workers. |
| Review fixes | Fully rejected quote batches clear stale marks; independent portfolio fields render for every strategy row while submission keeps overrides to checked strategies; morning-report exports prefer persisted `research_equity` history and reconcile exactly with SQLite in the lifecycle test; absent optional checkpoint timestamps decode as unavailable without accepting malformed or naive timestamps. Details and non-blocking observations are in the [Phase 5 review](phase-5-independent-review.md). |
| Synthetic full-day regimes | **Nine regimes passed** (`uptrend`, `downtrend`, `sideways`, `failed_breakout` with disconnect/stale quote, `volatile`, `illiquid`, `wide_spread`, `cutoff_recovery`, `cutoff_missing`) through the real PAPER controller, synthetic minute bars/quotes and disposable SQLite. |
| Synthetic resource profile | Module CLI (`python -B -m tests.test_paper_full_day_regimes --symbols N --poll-seconds 30`) completed a synthetic volatile day for 1/5/14/20 symbols: 32.699/65.224/144.769/178.531 s; research DB 1,597,440/3,973,120/9,314,304/12,890,112 bytes; checkpoint 819,200/2,809,856/7,299,072/10,297,344 bytes; peak working set 64,499,712/73,150,464/92,778,496/104,624,128 bytes. Every size: status `complete`, 753 checkpoint commits and research transactions, 2,160 `research_equity` rows, 10 fills, 5 trades, 719 quote batches, no injected faults. |
| Browser host contention | During the follow-up, isolated mocked tests slowed far beyond baseline (for example `dashboard-management.spec.ts` 2 passed in 29.6s; trace assets/actions took 0.5–2s) and two-worker runs hit 30s timeouts in unrelated mocked specs. A single-worker run passed 25/26; only `paper-recovery.spec.ts` failed its fixed 5s backend readiness poll while Python import alone took ~2.4s. That test-only readiness poll was raised to 30s without changing assertions or product timeouts; the recovery test passed alone (50.1s) and the final full run passed 26/26. |
| Scope and safety | Offline fixtures only; no broker requests, real orders, production state or holdout reads. `config.paper-full-day.json` and `start-paper-full-day.cmd` remain byte-identical to `main`. PAPER stays default and `LIVE_AUTO` disabled. Live-market independent-mode PAPER validation, long-duration resource behavior and statement-backed actual charges remain pending. |

## Phase 5 dashboard restart and financial audit

Final verification passed 455 backend tests, all 25 Playwright tests with Edge, four standalone architecture checks, TypeScript and the production build. The recovery test used the real dashboard and restarted FastAPI over disposable state. The independent Decimal ledger, research SQLite migration and cross-format export checks ran offline. See the [Phase 5 review](phase-5-independent-review.md#dashboard-and-financial-follow-up).

## Phase 5 PAPER restart verification

Final backend discovery passed 452 tests in 113.237 seconds. The four architecture checks, TypeScript/Vite and 24 Playwright cases passed. The recovery tests covered a worker kill with open independent positions, an interrupted SQLite transaction, a fresh FastAPI lifespan with shared positions and two synthetic market closes. See [Phase 5 findings and outstanding checks](phase-5-independent-review.md).

## Phase 5 independent verification

445 backend tests and 24 Edge/Playwright tests passed. Four architecture checks and the TypeScript/Vite build passed. See the [independent review](phase-5-independent-review.md) for baseline comparison, elapsed times, real-backend evidence and the merge gate.

## December 24, 2026 · Modular monolith

| Check | Result |
| --- | --- |
| Backend unittest discovery | 378 passed, including all 374 baseline cases and four architecture checks. |
| Architecture regression | 4 passed for dependency cycles, signal isolation, PAPER isolation, and path and entry-point identity. |
| TypeScript and Vite production build | Passed. |
| Playwright with one Edge worker | 20 passed against loopback servers. Early baseline runs encountered a sandbox launch error and parallel-worker timeouts. |
| API compatibility | All 20 paths and 22 operations matched the baseline OpenAPI document. The canonical and legacy import targets resolved to the same app. |
| Isolated startup and smoke replay | Canonical API started with disposable settings and idle PAPER state. The legacy replay CLI published a report using bundled synthetic data, with five simulated fills and zero open positions. |
| Launcher and data paths | Both Windows launchers were byte-for-byte identical to baseline. Playwright ran the existing launcher API target on an isolated port. The interactive launchers were not exercised. Default historical cache and journal paths matched baseline. |
| CI | The offline GitHub Actions workflow was added. Hosted execution remains pending. |

Verification used test fixtures, mocks and temporary state. There were no broker requests, production journal reads or reserved holdout reads.

## December 24, 2026 — Prospective live PAPER strategy validation

| Check | Result |
|---|---|
| Full backend unittest discovery | **374 tests OK** (`python -m unittest discover -s tests -q`) |
| Dashboard TypeScript and Vite production build | **Passed** (`tsc --noEmit && vite build`; 54 modules transformed) |
| Playwright browser suite | **20 passed** (`npx playwright test --workers 1` in `dashboard`, 38.2s), including live setup/report specs in `strategy-session.spec.ts` |
| Read-only live market-data provider (mocked) | **12 tests pass** in `tests/test_live_market_data.py`: consumer-key 1-minute fetch, 6.5s default pacing, HTTP 429 cooldown, quote identity/staleness/depth parsing, bar validation, no sign-in or cache writes. Related suites: `tests/test_paper_strategy_bridge.py` (47 tests) and `tests/test_paper_strategy_session.py` (15 tests). |
| Live PAPER strategy run (read-only real data, simulated orders) | **Live-exercised, bounded and incomplete:** 14/14 watchlist symbols with 232 live 1-minute bars each at the final scan (09:15–13:06 IST), 14/14 validated quotes, 14 evaluated / 0 scan rejections. 5 simulated round trips (10 fills), all positions closed; Momentum and VWAP entry and exit verified, opening-range signal/actionable verified but **entry/exit unverified**. Modeled gross −₹126.13, fees ₹43.59, net −₹169.72. Outcome `incomplete` because the run was stopped at the 1,500-second bound before configured close. |
| Live safeguards and cache boundary | Read-only consumer-key calls only; no broker sign-in, no order endpoints, no real orders, `LIVE_AUTO` disabled, PAPER default. Historical cache SHA-256 unchanged before/after (`253f60e6...e2e`, 1,298,432 bytes); `historical_cache_written=false`, `holdout_touched=false`. Live run used old 0.75s pacing and recorded 429/cooldown rejections; 6.5s default pacing is mock-tested only. |

New and updated regressions are in `tests/test_live_market_data.py`, `tests/test_paper_strategy_bridge.py`, `tests/test_paper_strategy_session.py` and `dashboard/e2e/strategy-session.spec.ts`. Full live run details, fills, verification statuses, rejections and remaining unverified legs are in [strategy validation](strategy-validation.md). Historical replay blockers (3/9 sessions fail strict reconciliation, no complete 375-minute session, real-data comparison unverified) are unchanged.

## December 23, 2026 — Strategy signal bridge and second MIS round trip

| Check | Result |
|---|---|
| Full backend unittest discovery | **332 tests OK** (`python -m unittest discover -s tests -q`) |
| Dashboard TypeScript and Vite production build | **Passed** (`tsc --noEmit && vite build`; 54 modules transformed) |
| Playwright browser suite | **16 passed** (`npx playwright test --workers 1` in `dashboard`) |
| Strategy signal bridge (mocked) | **33 new tests pass** in `tests/test_paper_strategy_bridge.py`: signal proposals, decision engine entry/exit, risk limits (max concurrent positions, max daily entries, daily loss limit, max position size), slippage application, position sizing (risk-based and capped), stop/target/MIS-cutoff/session-close exits, performance reporting, PAPER safeguards. No broker writes; LIVE_AUTO disabled. |
| Live verification boundary | Read-only existing journal/cache only; no new real orders, modifications, cancellations or historical requests. PAPER remains default; LIVE_AUTO disabled; all funding and holdout safeguards intact. |

New regression tests are in `tests/test_paper_strategy_bridge.py`. The strategy bridge module (`paper_strategy_bridge.py`) is PAPER-only with no broker imports or order placement functions. All existing safeguards remain intact.

## December 24, 2026 — Strategy research platform (Phase 5)

Implemented on feature branch `feature/strategy-research-platform` (working tree separate from the main checkout). No push or merge to `main`; no production journal, live broker session, credentials or holdout reads. PAPER remains the default and `LIVE_AUTO` is disabled. Existing shared PAPER behavior is preserved; independent mode is opt-in `strategy.evaluation_mode: "independent"`.

| Check | Result |
|---|---|
| Full backend unittest discovery | **436 tests OK** (`python -B -m unittest discover -s tests -q`; Ran 436 tests in 149.380s, OK). Includes 58 new tests: `test_independent_portfolios.py` 14, `test_strategy_research_analytics.py` 18, `test_strategy_research_journal.py` 12, `test_strategy_morning_report.py` 10, `test_strategy_research_api.py` 4. No baseline test was skipped or weakened. |
| Architecture checks | **4 passed** (`tests/architecture`: acyclic backend import graph, strategy signal isolation, PAPER/live/broker-write isolation, legacy entry-point and path identity). |
| Dashboard TypeScript and Vite production build | **Passed** (`npm run build`: `tsc --noEmit && vite build`; 66 modules transformed). |
| Playwright browser regressions | **23 passed** (20 baseline + 3 new in `dashboard/e2e/strategy-research.spec.ts`) using `npx playwright test --workers=2` with `E2E_PYTHON` pointing at the main repo venv; run ~1.2 min. `dashboard/playwright.config.ts` sets `workers: 2` after local parallel-worker timeouts at 6 workers. New spec has a 90 s file timeout. |
| Covered offline | Shared/independent configuration validation and defaults; isolated per-strategy cash/positions/orders/limits/counters/realized losses; same-symbol coexistence; one scan + frozen immutable quote snapshot; missing/unpriced data handled without fabrication; Decimal metric formulas/fees counted once/no double slippage/explicit unavailable metrics; comparison insufficient-evidence ranking withholding and no auto-promotion; SQLite schema/dedupe/update semantics/session filters/export records/restart; exactly 15 report sections in JSON/CSV/HTML, escaping, incomplete banners, estimated-charge disclosures, no recommendations, non-overwriting writes and path sanitization; API auth, validation, error mapping, config save, independent lifecycle, restart persistence, exports/downloads and route inventory; Playwright UI panels, validation/save, filters/explain/export/download/session switch, empty/insufficient states and explicit 503 error states with mocked API responses. |
| Safety and boundary | New modules import no broker/order path; API reuses `require_dashboard`/`dashboard_json`; no LIVE_AUTO; no real orders; no account pooling; no strategy auto-promotion; no holdout/December 28 config changes; report files use disposable/unique paths and tests use temporary SQLite state. |
| Not verified / pending | Live-market PAPER session in `evaluation_mode: independent` through a full scan sequence/close; statement-backed actual charges. (The December 26 follow-up closed the real-backend browser-flow gap offline; see the top section.) |

## December 21, 2026 (later update) — External change reconciliation, reusable capital, coverage Phase A and minute investigation

| Check | Result |
|---|---|
| Full backend unittest discovery | **296 tests OK** (`python -m unittest discover -s tests -q`) |
| Dashboard TypeScript and Vite production build | **Passed** (`tsc --noEmit && vite build`; 54 modules transformed) |
| Playwright browser suite | **16 passed** (`npm run test:e2e` in `dashboard`), including new `historical-data.spec.ts` and `order-reconciliation.spec.ts` |
| External order-change reconciliation (mocked) | **Passed** fake-broker regressions: immutable original limit, external modify/cancel/reject and partial-fill events, deterministic dedupe across duplicate syncs, local cancel/modify distinction, broker MKT `0` ignored, history fetched once only on suspicion with both direct/double-wrapped envelopes, history unavailable stores `NULL` without failing sync, legacy schema migration/view tolerance. Dec 21 journal shows original limits and no external events; no production external modification verified. |
| Capital/P&L and daily limits (journal verified; mocked regressions) | **Verified from existing Dec 21 journal:** both MIS orders reconciled, zero remaining MIS exposure, reserved ₹0, deployed ₹0, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net −₹0.05, actual charges/net `None` pending contract notes, reusable/remaining capital ₹99.96 on ₹100 allocation, cumulative daily spending ₹18.53, MIS entries today 1/1. Mock tests cover FIFO lots, realized losses in reusable capital, estimated-vs-actual transition with prorated statement charges, and closed round trip not resetting the daily entry limit. |
| Historical coverage Phase A (mocked; cache read-only) | **Passed regressions:** configurable target up to 200, cached-evidence prioritization with budget/liquidity pre-fetch rejections, validated cache reuse, missing-span resume without duplicate requests, max-request cap stop, HTTP 429/auth cooldown pause without further retries, API option forwarding and boolean `daily_only` validation, holdout clamp unchanged. New Playwright spec verifies POST payload/status/rejections/attempts/minutes-reconciliation UI. Existing cache read-only: 4,120 candles (2,348 daily across 40 symbols through `2026-12-03`; 1,772 intraday `20MICRONS-EQ` rows across 9 sessions), 12 daily absences, 0 minute absences, 0 holdout rows. No new live historical requests performed. |
| Minute reconciliation Phase B (cached evidence) | **Investigated, strict guard retained:** 3/9 cached `20MICRONS-EQ` sessions fail `minute_day_reconciles()` — `2026-11-23` volume 38,125 vs 39,466 (−3.398%), `2026-11-26` 36,163 vs 36,715 (−1.503%), `2026-11-27` low ₹177.25 vs daily ₹176.00 and volume 27,398 vs 28,814 (−4.914%). Sessions have 162–257 trade-minute bars (09:15–09:17 first, 15:29 last, gaps up to 15 missing minutes, 118–213 of 375 expected minutes absent, no zero-volume bars). Prior single-day vs multi-day `2026-12-03` response differed in 7/172 bars and single-day reconciled (+0.41%). `minute_day_reconciliation()` diagnostics and unresolved-session UI added; no candle fabricated, no tolerance/high-low check weakened. Raw failing-session payload comparison blocked pending operator-authorized signed-in read-only diagnostic with rate budget. |
| Live verification boundary | Read-only existing journal/cache only; no new real orders, modifications, cancellations or historical requests. PAPER remains default; LIVE_AUTO disabled; all funding and holdout safeguards intact. |

New regression tests are in `tests/test_live_execution.py`, `tests/test_accounting.py` and `tests/test_historical_dashboard.py`. The new browser specs use mocked read-only dashboard API routes; no broker credentials/account data are embedded. Historical expansion beyond 40 symbols and real-data full-mode strategy comparison remain pending an authorized live session with historical permission and available rate budget.

## December 21, 2026 — Verified MIS round trip and full regression

| Check | Result |
|---|---|
| Full backend unittest discovery | **282 tests OK** (`python -m unittest discover -s tests -q`) |
| Dashboard TypeScript and Vite production build | **Passed** |
| Playwright in Microsoft Edge | **14 passed** |
| Production evidence: MIS round trip | **Verified** YESBANK-EQ buy ₹18.53 / sell ₹18.49. Both fills confirmed. Zero residual exposure. Gross P&L −₹0.04 before charges. |
| Capital after trade | Allocated ₹100, reserved ₹0, deployed ₹0, remaining ₹100. No capital incorrectly reserved. |
| Verified cash post-trade | ₹217.60 (source `collateral_verified`; NotionalCash=0, Net=217.60, CollateralValue=217.64, MarginUsed=0.04) |
| Cash reconciliation rollover | Date-keyed cache correctly resets on new IST trading date. No safeguard weakening. |
| Actual charges | Pending contract note |

## December 19, 2026 — No-trade minute policy, opening-range window and walk-forward replay

| Check | Result |
|---|---|
| Full backend unittest discovery | **282 tests OK** (`python -m unittest discover -s tests -q`) |
| Dashboard TypeScript and Vite production build | **Passed** (`tsc --noEmit && vite build`) |
| Playwright in Microsoft Edge | **14 passed** (26.9s on rerun after the opening-range INR formatting fix; 41.7s on the first run, exit 0) |
| Full-mode minute policy (fake broker) | Reconciled 172-trade-minute-style sparse sessions complete full mode, persist confirmed no-trade minutes without fabricating candles, run all three strategy comparisons, and repeat with zero broker calls. Unreconciled volume, high/low mismatch, empty chunk and malformed chunk keep the series `partial` with zero confirmed absences. |
| Minute reconciliation helper | Volume tolerance accepts ±1% of positive daily volume and rejects larger gaps; exact high/low match required; missing daily bar or empty minute set returns false. |
| Minute-absence cache lifecycle | Only minute-aligned regular-session NSE trading-day timestamps eligible; source-scoped; stored candle removes matching absence. |
| Opening-range window | Daily bars and out-of-window bars excluded; 09:15–09:29 IST window counted; sparse traded bars supported; breakdown/breakout signals only after window end in the same session. |
| Walk-forward replay | Signal on bar `i` enters at bar `i+1` open in the same session; final-bar signal does not enter next session; stop/target resolve on later bars; unresolved positions exit at the last pre-cutoff bar; adverse slippage moves both entry and exit against the position. |
| Live full-mode batch 1 (read-only) | **Attempted — `partial`:** daily reused 59/59; one `1min` request (`2026-11-20`..`2026-12-03`, `HTTP 200`, `SUCCESS`, `fallback_used: true`, 1,777 candles) stored 1,772 valid bars across 9 sessions, skipped 5; coverage 1,772/3,375 present, **0 confirmed no-trade minutes**, 1,603 unresolved missing. `compared_symbols: 0`, no strategy comparison. |
| Daily-only live verification | Unchanged from the section below (batches 1–40 completed read-only; cache through `2026-12-03`; no rows on/after `2026-12-04`). |

The opening-range fix corrected tests that previously fed daily or arbitrary intraday timestamps into the 15-bar window. Backtest tests now build sessions from 09:15 IST so stop/target/cutoff expectations align with the session clock. The `report_api` strategy-intelligence endpoint now accepts confirmed no-trade minutes as coverage, computes session VWAP and opening range from traded bars only, and presents the opening range in rupees (`high_inr`, `low_inr`, `midpoint_inr`, `width_inr`); the Historical Data panel labels confirmed no-trade minutes and `compared_symbols` separately. A formatting regression test covers the opening-range conversion (282 backend tests).

Live full-mode batch 1 was run read-only after restarting the backend and signing in with a fresh operator TOTP (`POST /api/dashboard/historical-data` with `{"permission_confirmed": true, "daily_only": false}`). It returned `partial` with the 1-minute failure `Missing expected historical timestamps.` and stayed at batch size 1. The 1-minute chunk included 5 skipped rows and did not pass the malformed/invalid-free confirmation guard, so no `minute_absences` were recorded. Independently, comparing stored minute bars with the cached daily bars shows three of nine sessions fail `minute_day_reconciles()`: `2026-11-23` volume 38,125 vs 39,466 (−3.40%), `2026-11-26` 36,163 vs 36,715 (−1.50%), and `2026-11-27` low 177.25 vs 176.00 with volume 27,398 vs 28,814 (−4.91%). Sessions on `2026-11-20`, `2026-11-25`, `2026-11-30`, `2026-12-01`, `2026-12-02` and `2026-12-03` reconcile within the guard after the fresh single-day `12-03` refresh. A follow-up read-only single-day `1min` diagnostic for `2026-12-03` returned 172 candles with 0 ignored and 0 storage-rejected, but 7 of 172 OHLCV bars differed from the full-range response; the refreshed session reconciles at 30,083 vs 29,961 shares (+0.41%). Current cache: 2,348 daily rows across 40 symbols plus 1,772 intraday rows for `20MICRONS-EQ` across 9 sessions (`2026-11-20`–`2026-12-03`), 12 `daily_absences`, 0 `minute_absences`, and zero rows on or after `2026-12-04`. No order was submitted; `LIVE_AUTO` was not enabled. Real-data strategy comparison therefore remains unverified.

## December 19, 2026 — Daily-only historical, fallback fix and browser tests

| Check | Result |
|---|---|
| Full backend unittest discovery | **267 tests OK** (`python -m unittest discover -s tests -v`) |
| Playwright in Microsoft Edge | **14 passed** (40.3s, exit 0) |
| Dashboard TypeScript and Vite production build | **Passed** |
| Offline daily-only fake-broker expansion | Verified 1 → 5 → 10 → 20 → 40 with only `D` requests, ranking and rejections, no strategy comparison, and a broker-omitted daily bar recorded as `confirmed_absent=1` without fabrication or retry. Repeated batch 40 made zero broker calls. |
| Live Kotak daily-only verification | **Verified** batches 1 → 5 → 10 → 20 → 40 plus zero-request reuse at 40; only `D` requests; 40-symbol ranking produced 1 PAPER shortlist candidate and 39 rejections. |
| Live daily OHLCV reconciliation (read-only) | **Verified** `20MICRONS-EQ` daily diagnostic: HTTP 200, 21/21 cached daily bars matched the fresh response before and after storing; 1 out-of-grid Sunday special-session row (`2026-11-08`) ignored and not stored. |
| Live one-minute diagnostic (read-only) | **Verified access, incomplete grid:** HTTP 200, `SUCCESS`, 172 valid bars stored for `20MICRONS-EQ` on `2026-12-03` (09:17–15:29 IST); expected 375, missing 203. Volume sum 30,083 vs daily 29,961 and matching high/low indicate Kotak returns trade-minutes only. Full-mode strategy comparison remains unverified. |
| Broker-confirmed daily absence regression coverage | 5 new tests: cache absence lifecycle/clear-on-candle, isolated missing-day completion and reuse, empty-response rejection, sparse-response guard rejection, strict one-minute grid. |

The previously failing Playwright paper-session test was caused by duplicate `PaperSessionControls` mounts creating strict-mode ambiguity, not a timing flake. Restoring a single mount per active view in `dashboard/src/main.tsx` and `dashboard/src/PaperSessionSetup.tsx` resolved it.

### Live Kotak daily-only verification (read-only)

Authorized read-only dashboard runs on December 19, 2026 in daily-only mode; sample reported separately from the 2,435-instrument master. The initial run reached batch 20 before the missing-day fix. After the fix, backend restart and fresh sign-in:

| Batch | Status | Sample coverage | Stored | Reused | Notes |
|---|---|---|---|---|---|
| 1 | Complete | 1/1 symbols at 59/59 | 0 | 59 | Reused from cache (initial run stored 38, reused 21). |
| 5 | Complete | 5/5 symbols at 59/59 | 0 | 295 | Reused from cache (initial run stored 59, reused 236 across cooldown resumes). |
| 10 | Complete | 10/10 symbols at 59/59 | 0 | 590 | Reused from cache (initial run stored 59, reused 531; one out-of-grid row skipped). |
| 20 | Complete | 20 symbols; 1,179/1,180 present, 1 confirmed absent, 0 unresolved | 0 | 1,179 | `GANGESSECU-EQ` 58/59; `2026-09-29` recorded as broker-confirmed absent from a valid `D` response. |
| 40 | Complete | 40 symbols; 2,348/2,360 present, 12 confirmed absent, 0 unresolved | 118 | 2,230 | Completed after 10 automatic 60-second cooldown waits for `HTTP 429`; 2 skipped rows were already-cached enclosing-range bars. |
| 40 repeat | Complete | 40 symbols; 2,348 present, 12 confirmed absent, 0 unresolved | 0 | 2,348 | Zero broker attempts, zero failures. |

- Only `D` requests and attempts were made; no `1min` requests; `comparison: null`; `compared_symbols: 0`; `fallback_used: true` on live historical attempts with `HTTP 200` on successful series.
- Cache at that stage: 2,348 rows across 40 symbols, all source `kotak_dashboard_history`, dates `2026-09-07` through `2026-12-03`, zero rows dated `2026-12-04` or later, zero intraday timestamps. `daily_absences`: 12 records across `GANGESSECU-EQ` (1), `SHRIKRISH-EQ` (3) and `SONAL-EQ` (8), none overlapping a stored candle.
- Actual 40-symbol ranking: shortlist **1**, rejected **39**. Shortlist: `MADHAVIPL-EQ` (MADHAV INFRA PROJECTS L), price INR 7.97, average volume 178,883, relative volume 1.86, ATR 4.91%, completeness 1.0, score 59.51. Rejections: 37 `Price above max 25.0`, 1 `Avg volume below 50,000` (`DGCONTENT-EQ`), 1 `Relative volume below 1.0` (`NECLIFE-EQ`). The earlier 20-symbol run produced 0 shortlist and 20 rejections. This is research ranking only; no order was submitted.
- Absent symbols: `GANGESSECU-EQ` 58/59 (completeness 0.983), `SHRIKRISH-EQ` 56/59 (0.949), `SONAL-EQ` 51/59 (0.864). All three are very low-volume names and were rejected on price; raw returned coverage was used for completeness and no candle was fabricated.
- At that stage, full-mode one-minute historical access and real-data strategy comparison were unverified; a later live full-mode batch 1 returned `partial` with 0 confirmed no-trade minutes and no comparison (see top section).

### Daily reconciliation and one-minute diagnostics (read-only)

Two authorized single-symbol diagnostic requests on December 19, 2026 against the signed-in Kotak session:

- **Daily OHLCV reconciliation:** `20MICRONS-EQ`, interval `D`, `2026-11-03` to `2026-12-03`. HTTP 200, `SUCCESS`, validation passed, 22 response rows. All 21 expected/cached daily bars matched the fresh response before storing (`previous_ohlcv 21/21`) and after storing (`stored_ohlcv 21/21`); missing 0. One out-of-grid row dated `2026-11-08` (Sunday, a special session) was ignored and not stored.
- **One-minute single session:** `20MICRONS-EQ`, interval `1min`, `2026-12-03` to `2026-12-03`. HTTP 200, `SUCCESS`, validation passed, 172 candles returned and stored, 0 malformed or out-of-session rows. Expected regular grid was 375 timestamps (09:15–15:29 IST); present 172, missing 203, first bar 09:17 IST, last 15:29 IST, with irregular 1–13 minute gaps and no zero-volume bars. Summed minute volume was 30,083 shares vs 29,961 on the daily bar (+122, +0.4%), and minute high/low matched the daily high/low (INR 181.98 / 176.00).
- **Interpretation (at the time of the diagnostics):** Kotak's one-minute endpoint returns trade-minute bars and omits minutes without trades for this symbol. The strict 375-minute regular-session grid therefore marked it incomplete, and full-mode strategy comparison was not yet verified. The no-trade minute policy (daily-first fetch plus per-day reconciliation to the cached daily bar) and opening-range window fix were subsequently implemented and mock-tested; a later live full-mode batch 1 returned `partial` with 0 confirmed no-trade minutes and no comparison (see top section). Cache state after these diagnostics: 2,348 daily rows across 40 symbols plus 172 intraday rows for `20MICRONS-EQ` on `2026-12-03`; zero rows on or after `2026-12-04`; 12 `daily_absences` records; the `2026-11-08` row was not stored. After the later full-mode fetch the cache holds 1,772 intraday rows across 9 sessions through `2026-12-03`.

### Kotak historical 503 fallback regression coverage

Three tests in `tests/test_broker_recovery.py` verify that `historical_data` retries once on `https://mis.kotaksecurities.com` after an upstream 503, restores the original session base URL, marks `fallback_used`, never retries HTTP 429, and raises once after a failed fallback.

## December 9, 2026 baseline

Local development verification on December 9, 2026. The prior December 8 baseline at `c48a093` had 62 Python and five browser tests.

| Check | Result |
|---|---|
| Python unittest discovery | **127 passed**, Python 3.12.14 |
| Dashboard TypeScript and Vite production build | **Passed**, Node.js 22.17.0 |
| Playwright in Microsoft Edge | **14 passed** |
| Production evidence retained from supervised test | YESBANK one-share CNC buy and sell verified in order and trade books. One dashboard authentication supported two later read-only broker refreshes. |
| Production evidence pending | Post-sale inventory clearance, actual charges, dashboard broker writes, MIS eligibility and execution, modification and cancellation, and full market-session coverage for dashboard-managed external quotes. |

Backend suites cover simulation and risk, historical candle coverage and opening-range replay, quote adapter and Windows interruption handling, report endpoints, watcher controls, dashboard broker session/budget workflows, and the isolated live journal. Mock broker scenarios include expiry, ambiguous requests, duplicate prevention, cash-only funding and sell eligibility. Browser specs cover FastAPI report recovery, paper controls, saved settings, session status, budget updates and local live control intents.

New mock coverage includes exact-action approval, expiration, tampering, double submission, timeouts, cutoff alerts, one-share MIS round trips, legacy journal migration and statement matching. Edge tests exercise the four order forms against intercepted responses and reject expired reviews. A temporary copy of the existing live journal also migrated with matching view data, a clean foreign-key check and a successful SQLite integrity check. The Windows launcher served the UI and API in its default mode. One live dashboard login supported repeated automatic broker reads until expiry. Supervised dashboard writes remain mock-tested. A separate timed mock run observed polls at 20.1 and 40.1 seconds. Browser tests also exercised quote lookup and statement entry.

**Verified cash post-trade fix:** `kotak_live.funds()` computes `available_cash = Net - Collateral` per OpenAlgo and `verified_cash()` uses it when NotionalCash reads zero after a completed trade while Net still holds cash. Regression coverage includes `test_verified_cash_recovers_after_completed_trade_when_net_holds_cash` (NotionalCash=0, Net=217.65 → verified cash 217.65), `test_zero_available_cash_blocks_buy` (Net=0 → buy blocked), and collateral-only / margin-used safeguards remain enforced. Verified cash updates automatically from fresh Limits after every trade via existing invalidation — no repeated manual verification required.

## Reproduce

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests
Set-Location dashboard
npm run build
$env:PLAYWRIGHT_CHANNEL = 'msedge'
npx playwright test --workers 1
```

Use [local setup](../guides/local-setup.md) for dependencies. Playwright launches temporary local servers. Automated verification uses fixtures or mocked broker access. The installed Starlette test client emitted an httpx compatibility deprecation warning, with no test failure. See [project status](../PROJECT_STATUS.md) for live evidence.

## December 2 baseline

Python 3.12.16 passed 20 unit and integration tests. Nine synthetic snapshots produced five simulated fills and zero remaining positions. Cash and realized P&L reconciled. The checks covered restart behavior, duplicate snapshots, atomic state updates, quote freshness, partial fills, gap losses, entry limits and pause behavior. The offline report JavaScript was tested with a lightweight DOM harness. This run used no real browser or broker.


See the [December 10 MIS readiness report](../MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

Recovery revision: 87 Python tests passed and the dashboard production build passed. Browser tests were not rerun. Live recovery and broker quota compliance remain unverified.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](../architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

### December 10 IST opening integration check

All 12 Edge regressions passed. Dashboard restart, authenticated session reuse, automatic reconciliation and Limits recovery observed. Verified cash did not support entry. MIS skipped, eligibility unverified, no recorded MIS exposure. Broker writes disabled. Automatic PAPER selection retained two of 30 sampled instruments. The external watcher started with INR 200 simulated capital. Completion, fills and final costs await the closing report. Next verify funding and eligibility independently before supervised MIS.

Opening follow-up: PAPER watcher reported disconnected while the Kotak outbound IPv4 endpoint showed upstream dependency failure. Discovery quotes alone do not establish engine feed health. Verify accepted timestamps and recovery in the closing report.

### December 10 PAPER interruption

Kotak client-IP lookup intermittently returned the upstream dependency classification. Session reuse does not pin an outbound connection. Login, polling and real execution IP checks remain unchanged. Historical HTTP attempts were unavailable. The running dashboard omitted receipt times needed after disconnect. A publisher fix and redacted failure/recovery attempt logging in ignored output/broker-health.jsonl require a backend restart and fresh login. Six targeted tests passed. Verify actual engine recovery after activation. Report accepted coverage separately from fills. Zero accepted data means performance is unavailable. Do not infer missed trades or replay stale quotes.

December 10 IST: archived original PAPER run with 135 blocks and zero accepted snapshots. Resumed same journal after controlled restart. Engine rejected pre-disconnect data, recorded recovery at 09:52:05 IST and simulated its first fill. Eight feed tests passed. Final coverage and exits pending. Real writes disabled.

## Dashboard MIS session-date regression

The 123-test Python suite passed, and the added IST rollover, holiday and unsupported-year regression passed separately. All 14 Playwright tests passed on the serial rerun after the parallel run timed out. The restarted dashboard completed a live read-only RMS and funding check. Order preview remained blocked by the explicit instrument review, and no live MIS orders or fills were verified.

## Supervised MIS sell confirmation

All 124 Python tests and six supervised-order Playwright tests passed. The backend regression confirms that an unavailable broker IP check creates no sell intent, and the covered exit succeeds with one IP check when the broker responds. This path was verified with mocks and still needs a supervised production fill.

## Separate MIS daily limits and duplicate protection

All 125 Python tests, six supervised-order Playwright tests and the dashboard production build passed. The backend regression completed two mock MIS round trips and rejected stale consent, an overlapping buy and a buy over the daily entry limit. Legacy journal migration and statement tests passed. No production trade or journal migration was run.

## External MIS exit recovery

All 126 backend tests passed. The regression rejects missing trade evidence and non-flat inventory, then imports a verified one-share external exit without an additional broker placement. In production the authenticated recovery matched the direct Neo sell, cleared the position and released deployed journal capital. Contract-note charges remain pending.

## Independent post-trade cash verification

All 127 Python tests and 14 Playwright tests passed after correcting the fallback and updating its test expectations. The restarted live dashboard corroborated post-trade cash against operator evidence, deducted used margin once and passed the read-only order margin and funding checks. The alternate instrument was not submitted.

The dashboard historical pilot passed its mock fetch, incremental reuse and timestamp-grid tests. The backend regression run passed 228 tests, and the dashboard production build passed. No account-specific candle fetch was performed.

## Dated historical universe and amendment reserve

All 51 historical dashboard tests and four focused live execution tests passed with mocks. The dashboard production build passed. Coverage includes snapshot cutoff selection, missing snapshot handling in the loader, separate counts, and exclusion of the amended buy reserve from cumulative commitments.


## Dashboard MIS buy confirmation

Five targeted execution tests passed with mocks, including no buy intent or broker placement on IP failure and one fresh IP check on success.

## Automated PAPER integration verification

The full backend suite passed 353 tests and the full Playwright suite passed 18 tests. The production dashboard build passed. After adding the unresolved-report safeguard, all 11 strategy session backend tests passed, including the new safeguard regression. Automated tests use synthetic fixtures or mocked market data. Live market-hours verification remains pending.
## Phase 5.5 research branch

The final complete backend rerun passed 463 tests in 662.825 seconds. The production TypeScript and Vite build passed, as did all four architecture checks and 26 Edge Playwright cases, including the real FastAPI dashboard, export and recovery cases. The crash fixture's follow-up test passed independently after adding an early-exit diagnostic and a 30-second readiness window. The isolated readiness report, deterministic pacing model, timing profiles, exact replay comparison and 900.508-second synthetic soak evidence are recorded in the [Phase 5.5 performance investigation](phase-5-5-performance.md).
