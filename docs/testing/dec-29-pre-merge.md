# December 28 PAPER review and December 29 merge gate

## December 28 shared portfolio

Reviewed the completed report, cutoff snapshot, session log and monitor in
the original checkout. Starting equity was ₹100,000 and ending equity
₹99,770.81. Five closed trades yielded gross P&L of −₹185.92, estimated
charges of ₹43.27 and net P&L of −₹229.19. The win rate was 20%, expectancy
−₹45.84 per trade, net profit factor 0.0454 and maximum drawdown 0.246%.

| Entry strategy and symbol | Entry IST, quantity, fill and signal | Stop / target | Exit IST, fill and decision | Charges | Net |
| --- | --- | --- | --- | ---: | ---: |
| VWAP HINDUNILVR | 09:31:10, 11 × ₹2,123.06, VWAP pullback, RSI 54.9 | ₹2,119.89 / ₹2,130.72 | 09:33:39, ₹2,119.84, VWAP SELL below VWAP | ₹8.27 | −₹43.69 |
| VWAP ITC | 09:31:10, 84 × ₹295.95, VWAP pullback, RSI 61.7 | ₹295.26 / ₹297.48 | 09:33:39, ₹294.95, stop triggered by ₹295.10 bid | ₹8.80 | −₹92.80 |
| VWAP ICICIBANK | 09:33:39, 15 × ₹1,629.31, VWAP pullback, RSI 50.7 | ₹1,624.82 / ₹1,633.76 | 09:56:07, ₹1,628.89, Momentum SELL below EMA | ₹8.67 | −₹14.97 |
| VWAP RELIANCE | 09:33:39, 20 × ₹1,225.11, VWAP pullback, RSI 46.6 | ₹1,222.99 / ₹1,229.02 | 09:51:07, ₹1,226.09, Momentum SELL below EMA | ₹8.70 | +₹10.90 |
| ORB ITC | 09:51:07, 84 × ₹297.10, ₹296.70 close above ₹296.40 range high | ₹295.50 / ₹300.30 | 10:08:34, ₹296.15, Momentum SELL below EMA | ₹8.83 | −₹88.63 |

VWAP lost ₹106.12 gross and ₹140.56 net. ORB lost ₹79.80 gross and
₹88.63 net. The lone stop filled ₹0.31 per share below its threshold.
Four strategy exits and zero target or cutoff fills were recorded. Positions
were zero at cutoff and close. Modeled adverse slippage of 5 bps is already
embedded in the prices. Applying it to simulated fill notional gives an
approximate ₹122 slippage estimate, with fees recorded separately.

Each strategy evaluated 1,960 times. BUY/SELL/HOLD observations were ORB
771/54/1,135, Momentum 963/768/229 and VWAP 478/379/1,103. These counts
include recurring evaluations. The deduplicated Momentum rejections include
11 for the two-position cap, 14 for the five-entry cap and 14 outside the
entry window. Momentum SELL signals closed three positions entered by other
strategies. Shared ownership and budget prevent attributing the results
to three independently funded strategies.

Among 1,448 observed acceptance timestamps, the median gap was 6.512
seconds and the largest was 97.912 seconds. Sampled accepted quote ages
ranged from 0.048 to 3.825 seconds. The 97.5-second model combines 14
candle requests and one quote batch at 6.5-second spacing. Its 150.5-second
candle age includes the time from the first bar's completion to its
request and the remaining requests before the first quote. Exact transport
spacing and intragap fills cannot be recovered from the December 28
observations. A distinct ApiException at 13:41:14 IST occurred after
the last fill. The recorded stop used a bid below its threshold. No
observed stale snapshot executed, but the first threshold crossing between
polls is unknown. The final scan covered 14 of 2,469 master instruments.

## December 29 operation

ORB, Momentum and VWAP independently receive ₹100,000 each, with ₹25,000
per position, ₹1,000 entry risk, ₹2,000 daily loss, five entries and
two concurrent positions per portfolio. The same 14 symbols and 6.5-second
pacing apply. One provider supplies candles and quotes across portfolios.
The timetable is 09:15 open, 14:30 entry cutoff, 15:05 exit cutoff and
15:30 close, all IST. December 29 is a Tuesday and is absent from the
[NSE capital-market holiday circular](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf).
Kotak's December 28 master covered all 14 symbols. A read-only after-hours
quote request returned HTTP 200 and a matching row with one-sided depth.
The launcher still requires the session-dated master and applies the existing
two-sided quote and freshness checks.

Windows task `IndiaNightTrader-PAPER-Independent-20261229` is set for
09:10 IST. Its first on-demand supervisor process was interrupted. The
restarted process logged startup and a waiting heartbeat on December 28.
The 09:10 trigger remains registered and uses the current Windows user
session. Actual worker startup and live session results are pending.

If manual startup is needed, run from the research worktree at **09:10
IST on December 29**, after verifying no supervisor or PAPER worker is active.

```powershell
../india_night_trader/.venv/Scripts/python.exe -B run_paper_full_day.py --config config.paper-full-day-2026-12-29.json --credential-file ../india_night_trader/.env --baseline-report ../india_night_trader/output/paper-full-day-2026-12-28/report.json
```

The standalone output contains health samples, request spacing, SQLite
research and checkpoint data, and a morning export with the prior shared
baseline. Different prices, opportunities, feed conditions, capital and exit
ownership limit cross-day comparisons. The new timing counters cover one
worker lifetime and measure candle age from bar completion to the first
accepted quote after each scan.

## Verification evidence

| Check | Result |
| --- | --- |
| Full backend unittest discovery | 463 passed in 285.388 seconds |
| TypeScript and Vite production build | Passed |
| Playwright on Edge | 26 passed with one worker, including the System Health panel and real FastAPI restart fixtures. The first two-worker run was stopped after action timeouts on the contended host. |
| Architecture | 4 passed |
| Independent portfolios, market data, checkpoint, operational readiness and morning reports | 52 passed after preserving the existing pacing status contract |
| Final timing guard follow-up | 34 market data, independent portfolio and operational readiness tests passed |
| Offline dated configuration and disposable SQLite check | Passed. The broker and session-dated master require separate observation. |
| Synthetic standalone launcher | Created the isolated journal, recorded health, and exported the morning report with the December 28 baseline. The early-launch guard also rejected starting the market worker on December 28. |
| Pacing model | Reproduced the 97.5-second quote gap and 150.5-second candle age for 14 symbols. Session measurements are pending. |

## Merge gate and rollback

The fetched feature branch matched its remote before verification and was
28 commits ahead and zero behind main. Git prepared a merge tree without
conflicts. No credential files, SQLite files or session output were tracked.
Hold the merge for independent-session startup, pacing and freshness,
cutoff, SQLite integrity and report evidence. Verify the dashboard health
panel against its browser fixtures. The standalone worker writes the same
controller health fields to its local health journal.

Record main and feature commit IDs before merging. If rollback is needed,
revert the merge with main as first parent or revert the squash commit.
Run the main offline suite and preserve dated evidence. After acceptance
and worker exit, archive the evidence outside the worktree before pruning
the branch or removing a worktree.

## December 29 closeout and merge

The scheduled launcher stopped when Windows PowerShell treated normal Python
stderr logging as a terminating error. The recovered supervisor launched
one logical independent PAPER worker at 09:11:06 IST before market open.
The worker completed through 15:30 IST with candle coverage for 14/14
watchlist symbols and live-market evaluations for all three strategies.
The session ended flat, SQLite quick check returned `ok`, database write
failures were zero, and the morning export included the December 28
shared baseline. All fills were simulated and the audit recorded zero
real orders.

| Open issue | December 29 observation |
| --- | --- |
| Accepted quote gap | Maximum 104.973 seconds (about 105 seconds). The maximum age of an accepted quote was 3.675 seconds. The gap measures time between accepted observations. |
| Cutoff delay | Two opening-range positions remained open at 15:05 IST. Both simulated exits were stamped at 15:05:00.185714 IST, about 185 ms after cutoff. |
| API pacing discrepancy | Minimum observed transport interval was 6.485 seconds over 3,411 intervals, 15 ms below the configured 6.500 seconds. Zero rate-limit events were recorded. |

The archived closeout audit recommended HOLD due to the cutoff and pacing
checks. The operator reviewed the findings and authorized the software
merge subject to offline regression verification. The timing issues remain
open.

The supervisor logging fix is recorded at `81e9d71` in the
[dated supervisor](../../scripts/utilities/supervise-paper-dec-29.ps1).
It captures stdout and stderr separately and checks the native exit code.
The source passed PowerShell parsing without starting a worker. The
operational instance and scheduled task used for the session were left
in place.

The original operations and session directories were copied to the local
`india_night_trader_evidence/2026-12-29` directory beside the worktrees.
All 24 copied file hashes matched the originals. The archive contains the
closeout audit, both startup attempts, logs, health samples, SQLite
artifacts and morning exports. The repository records the closeout
summary.

Merge `eff3db9` integrates the research tip `81e9d71` (fetched tip
`f2d1889` plus the supervisor fix). The annotated backup tag
`backup/main-before-strategy-research-2026-12-29` points to pre-merge main
`a9b6a01`.

### Merged-main offline regression

| Check | Result |
| --- | --- |
| Backend unittest discovery | 463 passed in 250.309 seconds |
| Standalone architecture checks | 4 passed |
| TypeScript and Vite production build | Passed |
| Playwright on Edge, one worker | 26 passed |
| PAPER default and LIVE_AUTO guard | Offline smoke passed with no broker attached |
| Windows supervisor logging | PowerShell parser passed. A disposable Python child verified separate stdout/stderr capture and native nonzero exit-code reporting. |
