# Phase 5 independent verification

## Scope and baseline

Work continued in the existing `feature/strategy-research-platform` worktree, based on `main` at `a9b6a01`. The branch started at `8a1ab5e`, including the prior closed-trade timestamp and malformed quote fixes beyond the published `aa89b26` tip. Baseline was clean. Testing used Python 3.12.14, Node 22.17.0, installed Microsoft Edge, disposable state and loopback-only Python sockets. The original checkout was used only as a source of the installed Python environment.

| Baseline | Actual result |
| --- | --- |
| Backend unittest discovery | 440 passed, 0 failed, 0 skipped, 110.105 s |
| Architecture | 4 passed separately, included in backend total, 1.134 s |
| TypeScript and Vite | Passed, 66 modules, Vite 1.06 s |
| Playwright with one Edge worker | 23 passed, 0 failed, 0 skipped, 54.4 s. The three existing research specs used mocked API responses. |

## Review findings

| Severity | Location | Finding and root cause | Resolution |
| --- | --- | --- | --- |
| P1 | `live_feed.py`, `minute_candles` | Valid-looking rows inside the session grid could refer to an unfinished or future minute. The provider checked session bounds only. | Reject minute starts whose one-minute interval has not ended by response receipt. The boundary has an offline regression. |
| P1 | `controller.py`, live rescan | An exception skipped quote processing for the iteration and could repeatedly suppress risk exits. | Clear stale strategy decisions and continue obtaining quotes for open positions. An offline controller regression verifies a target exit through the failure. |
| P1 | `controller.py`, `start` and `_persist_report` | The prior worker refused to restart over recorded open positions because the report was the only durable evidence. | Fixed for same-date restart before close. Independent process-kill and shared FastAPI lifespan tests verify recovery, money and risk continuity. |
| P1 | `live_feed.py`, `quotes` | An incomplete batch dropped valid quotes for other symbols, including possible exits. | Keep unambiguous rows and reject only missing, malformed or duplicated symbols. Tests cover partial batches and duplicated identities. |
| P2 | `research_journal.py`, `record_report` | The dedupe lookup happened before a write transaction reserved SQLite's writer lock. Concurrent reporters could both see a missing record. | Begin the transaction before the lookup. Test eight calls from four workers and one accepted record. |
| P2 | `service.py`, `export_report` | Export summaries read `section_id` from rendered sections that use `id`, yielding null API identifiers. | Return each rendered ID under the API's `section_id`; regression checks 15 unique, populated values. |
| P2 | `strategy_morning.py`, `render_csv` and `write_morning_report` | Formula-like text was written directly to CSV cells. Output directory allocation used a check followed by a separate mkdir. | Keep textual metadata literal and use exclusive mkdir with retry. Normalize ambiguous session folder names and enforce the export root. |
| P2 | `SessionExplorer.tsx` | Selection changed sooner than its detail request, leaving previous details and download controls visible under the new selection. | Gate detail rendering on the selected session ID. |
| P2 | `main.py`, lifespan | The research journal did not follow the test harness's isolated dashboard and broker paths. | Add `NIGHT_TRADER_RESEARCH_ROOT` for the research database and reports. The original default path is preserved. |

## Evidence by workflow

- **Portfolio isolation.** Existing deterministic suites cover the three independent books holding one symbol, isolated sizing and entry counters, malformed and missing quotes, isolated fill accounting, and one scan with a frozen quote snapshot. A new VWAP-specific scenario verified the halt blocks that portfolio's entries, leaves its exits available, and allows ORB and Momentum entries. Same-day recovery passed in both evaluation modes.
- **Market data.** The provider now rejects unfinished and future candles using its response clock. Offline tests cover malformed data, 424/503 responses, 429 cooldown, partial and duplicated quote batches, and transport timeout/disconnection followed by recovery. The controller now drops stale decisions following a failed rescan while processing available risk exits. The maximum signal age across long successful scans and reconnect paths remains unverified. The complete requested connection-failure matrix remains pending.
- **Money.** Decimal references give INR 50 and INR −50 gross for the two ten-share scenarios. At INR 1.10 in modeled charges per round trip the corresponding net outcomes are INR 48.90 and INR −51.10. Declining from INR 105,000 to INR 94,500 is a 10% drawdown. A synthetic controller fixture separately reconciles each persisted closing cash balance against starting capital plus net round trips using integer paise. These checks do not establish tariff accuracy. The follow-up audit verified holding time, realized R, streaks, current capital utilization and daily loss limit usage. Legacy trades without original planned risk keep that evidence unavailable.
- **Browser and reports.** The real-browser regression generates a research session with the real PAPER controller using synthetic cache fixtures and a virtual clock. React reads the result from real FastAPI and SQLite. The regression compares portfolio cash and trade counts and exports and downloads JSON, CSV and HTML. It captures 1440, 768 and 390 px screenshots and checks browser exceptions. A separate browser regression now exercises start, recovery, resume and stop through the actual UI. A comprehensive accessibility and control-matrix pass remains pending.
- **Persistence and recovery.** Terminating the independent PAPER worker released its lease. Restart used the checkpoint after removal of its report projection, rejected the replayed quote, and booked exactly two exits on the fresh quote. Four fills and two round trips remained under one session ID. A second restart kept both the entry-limit and daily-loss blocks. Shared mode restored the original fill across two FastAPI lifespans. Invalid files and a changed configuration were rejected. A separate writer was terminated after updating SQLite but before commit; recovery rolled back its hot journal and reopened the last committed row.
- **Accelerated simulation.** The original browser fixture advances from 10:00 IST to an early 15:06 close. New controller fixtures run from 09:14 to 15:30 using eligible historical signals and synthetic quotes. They verify the open and entry cutoff, missing data at the 15:05 MIS cutoff, recovery at 15:06 and an incomplete close when exit quotes never return. Different market regimes and prospective full-day signals remain pending.
- **Shared compatibility.** Existing shared-mode controller and API regressions run in the suite. The prepared full-day config, Windows launcher and supervised policy example match `main` byte-for-byte. A short shared-mode replay against `main` matched the ORB and Momentum BUY signals, VWAP HOLD, buy and sell fills (prices, quantities, charges and P&L), rejection output and ending equity of 10,900,935 paise. A separate accelerated shared day (09:14 to 15:30) matched `main` on report fills, charges, daily ledger, positions, cash, realized P&L, outcome, performance and ending equity of 499,360 paise. This is one synthetic, single-symbol scenario.
- **Operating the dashboard.** Use the [Strategy Research guide](../guides/strategy-research.md) and [local setup](../guides/local-setup.md). For a new verified replay use the offline regression described in [test commands](../ai/TEST_COMMANDS.md). Preserve reports with unresolved simulated positions and review their evidence before creating any separate setup.

## Short offline performance profile

Five fresh independent sessions per size used 80 prebuilt synthetic candles per symbol, three strategies and one validated quote snapshot. Totals are medians from this Windows host, with other test processes active. Each scan made one fixture call per symbol.

| Symbols | Scan and strategy evaluation | Snapshot processing | Fixture calls |
| --- | ---: | ---: | ---: |
| 1 | 1.242 ms | 0.163 ms | 1 |
| 5 | 9.365 ms | 1.011 ms | 5 |
| 14 | 23.648 ms | 0.840 ms | 14 |
| 20 | 26.827 ms | 1.960 ms | 20 |

The scan profile excludes outbound network pacing. A separate 20-write test measured median checkpoint latency of 4.68, 5.38, 6.44 and 7.40 ms for 1, 5, 14 and 20 symbols. Traced peak allocations ranged from 16,452 to 57,038 bytes. A three-book fixture measured 9.90 ms median service metrics query and 23.82 ms median JSON/CSV/HTML export over five calls. A separate synthetic curve-size test sampled five commits at each size. A four-curve payload with 360 points per curve wrote in a median 16.45 ms (155,648-byte database). With 4,500 points per curve it wrote in 44.36 ms (1,875,968 bytes). These short process-local measurements exclude report projection, browser polling and long-duration resource behavior.

## Regression before checkpoint follow-up

| Final | Actual result |
| --- | --- |
| Backend unittest discovery | 445 passed, 0 failed, 0 skipped, 112.855 s |
| Architecture | 4 passed separately, included in backend total, 2.297 s |
| Targeted research, report and feed suites | 61 passed, 4.682 s. The subsequent live rescan regression passed separately and in full discovery. |
| TypeScript and Vite | Passed, 66 modules, Vite 0.776 s |
| Playwright with one Edge worker | 24 passed, 0 failed, 0 skipped, 1.1 min. Includes one real research API/browser path. |

After the final checkpoint changes, the full Edge suite still passed all 24 cases in 1.0 min, the four architecture checks passed independently in 1.071 s, and TypeScript/Vite passed again. Final backend discovery passed all 452 tests with zero failures and zero skips in 113.237 s. This includes five checkpoint tests. A separate mocked prospective PAPER check exited once on a fresh quote before any rescan, with no historical cache access. The Starlette test client emitted an httpx compatibility deprecation warning. Browser evidence lives in the ignored `dashboard/test-results/playwright/` directory.

## Local commits

- `298ec1b` preserves PAPER exits during live rescan failure and filters unfinished candles.
- `1f59fc8` protects journal and export handling and adds financial, persistence and export checks.
- `08f7d8e` isolates research test paths and adds the real-backend browser case.

- `39f6772` adds durable same-day PAPER checkpoint recovery and restart/full-day tests.
- `4aa315e` retains valid quotes under partial feed outages and verifies VWAP loss isolation.
- `3440b46` restores the last committed checkpoint after an interrupted SQLite update.

## Dashboard and financial follow-up

- Edge started a saved independent setup through the real dashboard, then the test terminated the FastAPI process. A replacement process served the same disposable workspace. **Start Paper Session** restored both positions and the original research session with entries paused. An old quote was rejected. Fresh quotes created exactly two exit fills and retained the daily entry counters and loss halt. The test used **Resume New Entries** and **Stop Session**, checked the four fills remained stable, and verified the analytics shown for the recovered result.
- The independent ten-share Decimal example applies five basis points of adverse slippage to INR 100 and INR 105. The fills are INR 100.05 and INR 104.95. Estimated charges are INR 0.07 and INR 0.30. The result is INR 49.00 gross and INR 48.63 net. The original planned risk is INR 50.84, yielding 0.9565 realized R. Checks cover deployed cost, cash, marked equity, unrealized P&L, realized P&L, and repeated exit attempts.
- A reversed-input fixture verified sorted close-time streaks and break-even behavior, a 180-second mean hold, mean R of 0.4, 25% deployed-capital usage and 150% daily loss limit usage. Invalid timestamps or absent planned risk remain unavailable. A legacy-schema fixture proved the nullable migration preserves existing rows. In a separate synthetic controller run, planned risk was read from SQLite and all six new metrics matched the research API/service path and JSON/CSV morning exports. HTML included the same metric fields.
- `7e0d63f` adds the financial evidence and checks. `79b41c8` adds the dashboard process-restart regression. The full backend suite passed 455 cases in 122.107 s. Four architecture checks passed separately in 1.150 s. TypeScript and the production build passed. The first full Edge run passed the new recovery case but found that the pre-existing analytics assertion matched both tables. The assertion was scoped to its original table with the original expected values. Final Edge rerun passed all 25 tests in 1.3 minutes with zero failures or skips. The selector-only correction is `0de1a74`.

## Independent verification follow-up (December 25–26, 2026)

The follow-up reviewed the controller, strategy bridge, independent books/session, checkpoint, analytics, live feed, dashboard API/main, research journal/schema/routes/service/models, morning report, synthetic regime suite and all strategy-research/`PaperSessionSetup`/`main.tsx` frontend files. It ran offline only: no live broker requests, orders, production databases or holdout reads.

### Additional review fixes

| Severity | Location | Finding | Resolution |
| --- | --- | --- | --- |
| P1 | `controller.py`, quote marking | After a fully rejected quote batch (no valid quotes), `_last_quotes` retained earlier accepted quotes, so reports could keep marking open positions with superseded bids. | Clear `_last_quotes` when a batch has no valid quotes. Regression `test_all_rejected_quote_batch_clears_stale_marks_in_report`. |
| P1 | `PaperSessionSetup.tsx`, independent limits | Independent portfolio override inputs rendered only for strategies already stored in the saved setup, hiding fields for newly selected strategies. | Render fields for every strategy row; submission still restricts overrides to checked strategies. New E2E test `independent PAPER portfolio limits are shown for strategies added to a saved setup`. |
| P2 | `strategy_morning.py`, `build_morning_report` | Exports preferred the in-memory report bundle curve over supplied persisted journal history, so exported equity points could diverge from deduplicated `research_equity` rows. | Prefer non-empty supplied persisted equity history and fall back to the bundle curve when unavailable. Regression `test_persisted_equity_history_is_preferred_over_bundle_curve`. |
| P3 | `checkpoint.py`, `_decode_record` | Optional timestamp keys were read directly, raising `KeyError` for records without them. | Treat absent optional timestamp keys as unavailable; malformed or timezone-naive values still fail. Regression `test_legacy_trade_records_without_optional_timestamps_still_decode`. This is defensive branch-local hardening: the checkpoint module postdates the trade timestamp fields, so no released checkpoint format is affected. |
| Test-only | `dashboard/e2e/paper-recovery.spec.ts` | The fixed 5-second backend readiness poll was shorter than Python/FastAPI startup on the contended host. | Raise that readiness poll to 30 seconds without changing assertions or product behavior. |

The independent lifecycle API test (`test_independent_session_lifecycle_reads_exports_and_restart`) now reconciles exports and SQLite exactly: session metadata, 15 sections in JSON/CSV/HTML, trades, fills, signals, rejections, equity points, market-data counts, metrics, starting capital, peak and drawdown, plus exact exported equity-point equality with `research_equity`.

### Synthetic full-day regime matrix and resource profile

`tests/test_paper_full_day_regimes.py` runs real PAPER controller days from 09:14:30 to 15:30 IST on synthetic minute bars and quotes with disposable SQLite for nine regimes and all three strategies in independent mode:

- `uptrend` and `volatile`: complete days with ORB target exits.
- `downtrend` and `sideways`: complete days with no ORB fills.
- `failed_breakout`: injected feed disconnect and stale quote; ORB stop exit at 10:32 IST; complete.
- `illiquid` and `wide_spread`: every quote rejected for zero size or wide spread; no fills; incomplete with explicit event detail.
- `cutoff_recovery`: missing quote at 15:05 IST then recovery; ORB MIS-cutoff exit; complete.
- `cutoff_missing`: no fresh exit quotes after 15:05 IST; open positions remain; incomplete with explicit outcome reason.

Across all regimes the suite checks fill times within 09:15–15:30 IST, BUY times before 14:30 IST, no duplicate same-portfolio/symbol entry, matched exit quantity, P&L equal to gross minus entry and exit fees, open lots equal report positions, cash equal to starting cash plus realized P&L minus open cost, `synthetic_paper` classification, journal/report fill count equality and SQLite `quick_check`. These are synthetic fixtures, not prospective or live-market signals.

The module CLI profiles a complete synthetic volatile day with 30-second virtual polling on one process (windows `python -B -m tests.test_paper_full_day_regimes --symbols N --poll-seconds 30`). All sizes had status `complete`, 753 checkpoint commits, 753 research write transactions, 2,160 `research_equity` rows, 10 fills, 5 trades, 719 quote batches and no injected faults:

| Symbols | Elapsed s | Research row changes | Research DB bytes | Checkpoint bytes | Candle calls | Largest quote batch | Peak working set bytes | Final private commit bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 32.699 | 785,708 | 1,597,440 | 819,200 | 348 | 1 | 64,499,712 | 48,476,160 |
| 5 | 65.224 | 789,679 | 3,973,120 | 2,809,856 | 1,740 | 5 | 73,150,464 | 50,651,136 |
| 14 | 144.769 | 798,616 | 9,314,304 | 7,299,072 | 4,872 | 14 | 92,778,496 | 57,049,088 |
| 20 | 178.531 | 804,574 | 12,890,112 | 10,297,344 | 6,960 | 20 | 104,624,128 | 60,239,872 |

Row changes sum SQLite `total_changes` inside write transactions. Peak working set and private commit are OS process counters for the test process. This profile is an accelerated single-process synthetic run on this Windows host; it excludes network pacing and browser polling and does not replace a long-duration soak or live-market run.

### Non-blocking observations

- `ResearchService.download_export()` verifies the recorded export file exists but does not re-check containment under the configured reports root. Records are written only by server-side export code behind dashboard authentication; an explicit containment check would be defense-in-depth for a tampered local database.
- `ResearchService.status()` catches broad exceptions and returns a fallback status; useful for polling resilience, though it can mask programming errors in diagnostics.
- Monitor projection falls back to `_empty_metrics` when a journal row lacks stored analytics, showing zero/empty monitor values rather than recomputing from trades; trade/export analytics keep unavailable values explicit.
- `_inr()` and `_paise_from_inr()` catch broad conversion errors and return fallbacks rather than failing report rendering.
- `VisualAnalytics.tsx` labels first and last x-axis endpoints across flattened series, which is slightly ambiguous at series boundaries; `TradeResearch.tsx` paise-sign fallback preserves the sign.

### Final offline verification

| Check | Actual result |
| --- | --- |
| Backend unittest discovery | 459 passed, 0 failed, 0 skipped, 408.302 s (`python -B -m unittest discover -s tests -q`); baseline before follow-up fixes was 456 passed in 262.043 s on the same host. |
| Architecture | 4 passed separately in 4.727 s, also included in backend discovery. |
| TypeScript and Vite | Passed, 66 modules, Vite 6.4.6, 3.89 s (`npm run build`; baseline 1.10 s). |
| Playwright with one Edge worker | 26 passed, 0 failed, 0 skipped, 6.7 min; baseline earlier was 25 passed in 48.8 s with two workers. |
| Synthetic regimes and profile | Nine-regime matrix passed; four-size profile completed as tabulated above. |

The host slowed markedly during the follow-up: isolated mocked browser specs took 10–30× baseline (trace network entries showed 0.5–2 s per asset or action), two-worker runs hit 30 s test timeouts in unrelated mocked specs, and a single-worker run initially failed only `paper-recovery.spec.ts` at its fixed 5-second backend readiness poll while Python import alone took ~2.4 s. Raising that readiness poll to 30 seconds (test-only) let the recovery spec pass alone in 50.1 s and the final full run pass 26/26. No product timeout, assertion or existing test was removed or weakened. The slower backend and build times above occurred on the same contended host.

## Readiness

**NOT READY TO MERGE against the complete Phase 5 checklist** as of December 26, 2026. The offline gates pass: 459 backend tests, four architecture checks, TypeScript/Vite build, 26 Edge Playwright tests, synthetic nine-regime days, the short synthetic resource profile and the requested restart/financial/export checks. Live-market independent-mode PAPER validation, long-duration resource behavior and statement-backed actual charges remain open external evidence. Monday's prepared shared PAPER launcher and config were preserved in this branch byte-for-byte. Live startup and data quality for that session were outside this offline check. PAPER remains the default and LIVE_AUTO stays disabled.

**December 27, 2026 Phase 5.5 follow-up:** one-hour and 6 h 15 min synthetic wall-clock soaks and the combined synthetic fault campaign completed offline (see the [Phase 5.5 investigation](phase-5-5-performance.md)). Synthetic long-duration resource behavior is therefore covered; live-market independent-mode validation, measured live broker pacing, launcher/worker ownership verification and statement-backed actual charges remain open external evidence.
