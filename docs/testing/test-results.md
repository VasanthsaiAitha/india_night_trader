# Test results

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
