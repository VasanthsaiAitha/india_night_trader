# December 30 PAPER trade and execution audit

The December 30 worker at `4198e0cc68a010a68523ecd8241766c08faa52d5` closed all 13 trades before 13:11 IST. Three independent INR 100,000 books ended at INR 299,157.87 combined. The audit matched the dated configuration, journal, checkpoint and report. All 28 manifest entries matched SHA-256 before analysis, and the copies matched again. The signed provenance of the original market observations cannot be established from a file manifest.

| Portfolio | Trades | Wins | Gross INR | Charges INR | Net INR | Maximum book drawdown INR |
|---|---:|---:|---:|---:|---:|---:|
| ORB | 3 | 0 | −506.82 | 21.64 | −528.46 | 640.92 |
| Momentum | 5 | 1 | −41.18 | 42.58 | −83.76 | 280.74 |
| VWAP | 5 | 1 | −106.86 | 43.15 | −229.91 | 288.23 |
| Total | 13 | 2 | −734.76 | 107.37 | −842.13 | — |

## Strategy findings

**ORB — strategy limitation and insufficient market evidence.** All three longs stopped out. MARUTI lost INR 159.75 net, BHARTIARTL lost 173.44 and KOTAKBANK lost 195.27. The implemented long rule uses a completed close above the 09:15–09:29 high, a midpoint stop and a target two opening widths above the signal close. It requires no volume threshold or second confirming candle. Recorded signals identify three upper-range breaks. At the actual fills, reward divided by risk to the recorded stop was 3.04, 2.03 and 3.07 respectively. The local ledger provides derived range bounds, widths, reference-to-fill distance, actual risk multiples and holding times. Live REST rejects unfinished and future minutes. The archive lacks sufficient underlying candles to independently reproduce each opening range, certify complete volume coverage, or classify a session-wide false-breakout regime.

**Momentum — strategy outcome and cost sensitivity.** Each long signal recorded a close above EMA with RSI below 70. The implemented stop is EMA less ATR, with a two-risk-unit target from the signal reference. SELL decisions use a close below EMA and RSI above 30. There is no separate volume confirmation. Four strategy exits and one target produced gross losses of only INR 41.18. The ICICIBANK gross gain of INR 5.10 became a net loss of INR 3.69. The second AXISBANK entry followed a pending scan about 60.6 seconds after its recorded evaluation. The smaller gross losses explain the smaller net loss, despite paying nearly twice ORB's charges. The sample gives no reliable strategy ranking.

**VWAP — strategy behavior and execution limitation.** The indicator weights typical price (high + low + close) / 3 by traded volume, restricted to the most recent session date. A long requires a close from VWAP through 0.2% above it and RSI below 70. The corresponding sell band extends 0.2% below VWAP with RSI above 30. “From above” in the recorded reason describes that band and does not require a preceding cross. Stops reference VWAP minus ATR and targets use twice signal-to-stop risk. BHARTIARTL reached target, two ICICIBANK trades stopped and two other trades closed on strategy exits. Costs increased a gross loss that was already present. Individual indicator arithmetic and the day's trend/range classification cannot be verified from the saved aggregates.

### ICICIBANK re-entry

The first VWAP BUY filled at 09:33:05.841 IST. Its scan used 16 bars. A later scan at 09:42:26.340 used 24 bars and recorded different VWAP, RSI, stop and target values. The engine held the original position when it saw this signal. It leaves a new-generation BUY pending while the symbol is held. The ordered portfolio fills show the original 15-share SELL first and a new 15-share BUY second at the same decision time, 09:44:18.685. The latter stopped at 09:44:33.624, 14.939 seconds later. Net losses were INR 90.69 and INR 39.69.

The second decision used a different signal observed 112.345 seconds earlier. Both fills in that iteration used the same quote batch. Its stop-trigger bid was already below the new trade's planned stop, although the simulated buy price exceeded the stop. The engine checks existing risk before processing current-scan entries. It deduplicates within a scan generation, prevents simultaneous same-symbol holdings within a book and has no stop-reentry cooldown. This sequence followed those rules. It merits a prospective study of signal age and spread at re-entry. No cooldown or strategy rule changed.

## Excursions and costs

The journal retained net marked liquidation equity by portfolio at accepted batches. When exactly one position was open, subtracting initial capital and cumulative realized P&L isolates its modeled unrealized P&L. For overlapping holdings the split is indeterminate. Partial observed favorable marks of INR 26.90 on ORB BHARTIARTL and INR 55.92 on VWAP AXISBANK preceded net losses of INR 173.44 and INR 88.36. Observed giveback was at least INR 200.34 and INR 144.28 respectively. Exact extrema, unobserved target touches and immediate adverse movement cannot be inferred. The local CSV reports the isolatable sample count, times and observed estimates for each trade.

All 26 fee amounts matched a fresh application of the project's MIS model. Brokerage and DP are assumed zero. Turnover rates are 0.00307% for exchange, 0.0001% for SEBI, 0.025% STT on sells and 0.003% stamp on buys. GST is 18% of modeled taxable fees. The total is rounded half-up to paise per fill. Five basis points of adverse slippage are embedded in each fill price. Account-specific brokerage, daily rounding and future tariff changes require current broker terms and contract notes. These were simulated executions. [Accounting assumptions and references](../architecture/accounting.md)

Three trades had positive gross results. Mean gross gain/loss by gross sign was INR +33.69/−83.58. By net sign the two gains averaged +39.57 and the eleven losses averaged −83.75. Net expectancy was −64.78 per trade, profit factor 0.086, and the break-even win rate at these sample mean payoffs was 67.9%. Per-trade cost per share gives the required move between **modeled fill prices** at the observed charges. Raw executable prices also incur modeled slippage.

## Execution and two-day comparison

The 1,875 accepted batches out of 1,877 yielded 1,875 equity observations. Wall-clock decision interval P50/P95/P99 was 14.844/15.185/15.643 s. The wall-clock maximum while exposed was 16.964 s. The worker's monotonic maximum was 16.962 s, down 83.8% from December 29's 104.973 s. Per-symbol exchange timestamp series are missing. The maximum accepted age at validation was 3.383 s versus 3.675 s. The data do not separate receipt age from decision age at every fill.

Two empty or failed batches were recorded at 13:17:37.558 and 15:13:10.851. Accepted data resumed 7.501 and 7.508 s later. The books were flat before both, and no fills occurred during recovery. No HTTP 429s occurred. The precise upstream cause or specific stale-field rejection is unproven. All 2,941 measured REST intervals met 6.5 s. The minimum was 7.353555 s versus 6.485 s on December 29. From millisecond-rounded logs, median/P95 were 7.498/7.708 s. The 66.297 s maximum ended around 09:28:38, between scans before the first trade. The timeline is consistent with waiting between scans. The archive cannot apportion that interval between idle time and transport duration.

From 1,497 distinct ordered heartbeat samples, checkpoint completion to report publication took 42.0 ms median and 218.2 ms maximum. Publication to journal completion took 38.5 ms median and 873.1 ms maximum. These samples omit full report construction and checkpoint duration. Sampled quote processing peaked at 7.0 ms. The 4.411 s synthetic measurement covered more operations and remains a separate workload. A single worker process supplied 752 resource samples, consumed 309.34 CPU seconds by the final sample and reached a sampled working set of 115.6 MiB. Both SQLite backups passed integrity checks, with zero recorded write failures.

December 29's summary reported 13 trades, gross −346.98, charges 111.17 and net −458.15. On equal starting capital the two-day net was ORB −762.74, Momentum −228.78 and VWAP −308.76, totaling −1,300.28. December 29 per-trade fills, drawdown, detailed exit reasons, risk multiples and quote paths were unavailable for like-for-like review. Faster observations and worse trading P&L coexisted.

## Acceptance and next gate

PASS for zero real orders, LIVE_AUTO disabled, unique posted fills, zero recorded database write failures, REST spacing, entry cutoff, portfolio reconciliation and SQLite integrity. PARTIALLY VERIFIED for single-worker ownership over all instants, independent authenticity/timing of quotes, starvation, clock health and archive completeness. NOT EXERCISED for live mandatory exits, dashboard integration and WebSocket readiness. All permitted files listed in the manifest verified. That does not establish completeness of the decision evidence.

Hold the merge gate for supervised cutoff exposure with fresh/stale market evidence, timestamped position evaluations during scans, and live read-only monitor observation. The dated session's result stays partially verified. [Reconciliation](phase-7-reconciliation.md) · [Cutoff tests](phase-7-cutoff-validation.md) · [Dashboard validation](phase-7-dashboard-validation.md) · [Phase 8 research](../research/strategy-improvement-backlog.md)

## Defect classification

P1 execution limitation: derived HTML writes blocked the live loop. The deterministic blocked-writer regression and bounded publisher are described in the cutoff validation. Synchronous durability remains a measured residual risk. P2 observability defect: journal signal observed_at used the scan date even when an event instant existed. New reports carry the scan observation instant; the journal records the first occurrence of a deduplicated signal with that instant. Existing records preserve their original precision. A journal regression checks the distinction. Further P2 gaps include per-symbol quote paths and clock uncertainty. P3 research covers delayed re-entry and regime dependence. P4 usability covers the standalone monitor. No P0 accounting defect was reproduced.

The scan events and accepted-report candle summaries identify different last bars for both ICICIBANK VWAP signals. The first used the 09:30 bar and the second the 09:38 bar. Their modeled entries occurred 125.841 and 318.685 seconds after those minutes closed. For ORB, the corresponding bar-close-to-entry intervals were 42.378 s for MARUTI, 162.378 s for BHARTIARTL and 64.425 s for KOTAKBANK. These intervals include scan and decision cadence. They do not measure quote age or establish that a fresher signal would have improved the outcome.
