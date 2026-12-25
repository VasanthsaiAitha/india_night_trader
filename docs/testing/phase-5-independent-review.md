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
| P1 | `controller.py`, `start` and `_persist_report` | A fresh worker refuses to restart over recorded open positions. Reports are historical evidence, and the controller has no transactional checkpoint and restore of decision-engine state. | Open. Keep the existing refusal. Recovery needs an atomic, versioned checkpoint of cash, fills, positions, limits, observation state and dedupe identifiers. |
| P2 | `research_journal.py`, `record_report` | The dedupe lookup happened before a write transaction reserved SQLite's writer lock. Concurrent reporters could both see a missing record. | Begin the transaction before the lookup. Test eight calls from four workers and one accepted record. |
| P2 | `service.py`, `export_report` | Export summaries read `section_id` from rendered sections that use `id`, yielding null API identifiers. | Return each rendered ID under the API's `section_id`; regression checks 15 unique, populated values. |
| P2 | `strategy_morning.py`, `render_csv` and `write_morning_report` | Formula-like text was written directly to CSV cells. Output directory allocation used a check followed by a separate mkdir. | Keep textual metadata literal and use exclusive mkdir with retry. Normalize ambiguous session folder names and enforce the export root. |
| P2 | `SessionExplorer.tsx` | Selection changed sooner than its detail request, leaving previous details and download controls visible under the new selection. | Gate detail rendering on the selected session ID. |
| P2 | `main.py`, lifespan | The research journal did not follow the test harness's isolated dashboard and broker paths. | Add `NIGHT_TRADER_RESEARCH_ROOT` for the research database and reports. The original default path is preserved. |

## Evidence by workflow

- **Portfolio isolation.** Existing deterministic suites cover the three independent books holding one symbol, isolated sizing and entry counters, malformed and missing quotes, isolated fill accounting, and one scan with a frozen quote snapshot. A dedicated VWAP daily-loss scenario, every exit permutation, and automatic open-position recovery still need evidence.
- **Market data.** The provider now rejects unfinished and future candles using its response clock. Existing tests cover malformed input, partial coverage and 429 cooldown. The controller now drops stale decisions following a failed rescan while processing available risk exits. The maximum signal age across long successful scans and reconnect paths remains unverified. The complete requested connection-failure matrix remains pending.
- **Money.** Decimal references give INR 50 and INR −50 gross for the two ten-share scenarios. At INR 1.10 in modeled charges per round trip the corresponding net outcomes are INR 48.90 and INR −51.10. Declining from INR 105,000 to INR 94,500 is a 10% drawdown. A synthetic controller fixture separately reconciles each persisted closing cash balance against starting capital plus net round trips using integer paise. These checks do not establish tariff accuracy. Holding duration, realized R, streaks, and comprehensive utilization verification remain pending.
- **Browser and reports.** The real-browser regression generates a research session with the real PAPER controller using synthetic cache fixtures and a virtual clock. React reads the result from real FastAPI and SQLite. The regression compares portfolio cash and trade counts and exports and downloads JSON, CSV and HTML. It captures 1440, 768 and 390 px screenshots and checks browser exceptions. Browser-driven session startup and restart, a comprehensive accessibility pass and every control remain pending.
- **Persistence and recovery.** Duplicate writes and report downloads have offline tests. Open-position restart is a production-readiness blocker. A failed journal write and interruption should be part of the checkpoint acceptance tests.
- **Accelerated simulation.** The fixture advances from 10:00 IST through the 15:05 MIS exit policy to a configured 15:06 close. It is a bounded synthetic scenario, with full-day, multiple-regime and interrupted-feed scenarios pending.
- **Shared compatibility.** Existing shared-mode controller and API regressions run in the suite. The prepared full-day config, Windows launcher and supervised policy example match `main` byte-for-byte. A short shared-mode replay against `main` matched the ORB and Momentum BUY signals, VWAP HOLD, buy and sell fills (prices, quantities, charges and P&L), rejection output and ending equity of 10,900,935 paise. A full-session comparison remains pending.
- **Operating the dashboard.** Use the [Strategy Research guide](../guides/strategy-research.md) and [local setup](../guides/local-setup.md). For a new verified replay use the offline regression described in [test commands](../ai/TEST_COMMANDS.md). Preserve reports with unresolved simulated positions and review their evidence before creating any separate setup.

## Short offline performance profile

Five fresh independent sessions per size used 80 prebuilt synthetic candles per symbol, three strategies and one validated quote snapshot. Totals are medians from this Windows host, with other test processes active. Each scan made one fixture call per symbol.

| Symbols | Scan and strategy evaluation | Snapshot processing | Fixture calls |
| --- | ---: | ---: | ---: |
| 1 | 1.242 ms | 0.163 ms | 1 |
| 5 | 9.365 ms | 1.011 ms | 5 |
| 14 | 23.648 ms | 0.840 ms | 14 |
| 20 | 26.827 ms | 1.960 ms | 20 |

The sample excludes outbound network pacing, API and export latency, SQLite write frequency and long-running memory behavior.

## Final regression

| Final | Actual result |
| --- | --- |
| Backend unittest discovery | 445 passed, 0 failed, 0 skipped, 112.855 s |
| Architecture | 4 passed separately, included in backend total, 2.297 s |
| Targeted research, report and feed suites | 61 passed, 4.682 s. The subsequent live rescan regression passed separately and in full discovery. |
| TypeScript and Vite | Passed, 66 modules, Vite 0.776 s |
| Playwright with one Edge worker | 24 passed, 0 failed, 0 skipped, 1.1 min. Includes one real research API/browser path. |

The Starlette test client emitted an httpx compatibility deprecation warning. Browser evidence lives in the ignored `dashboard/test-results/playwright/` directory.

## Local commits

- `298ec1b` preserves PAPER exits during live rescan failure and filters unfinished candles.
- `1f59fc8` protects journal and export handling and adds financial, persistence and export checks.
- `08f7d8e` isolates research test paths and adds the real-backend browser case.

## Readiness

**NOT READY TO MERGE.** Open-position recovery requires an implementation and restart test. The requested comprehensive market interruption, full-day, financial metrics and performance evidence remains incomplete. Monday's prepared shared PAPER launcher and config were preserved in this branch. Live startup and data quality for that session were outside this offline check. PAPER remains the default and LIVE_AUTO stays disabled.
