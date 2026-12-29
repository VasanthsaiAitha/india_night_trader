# Strategy validation

The offline opening-range strategy studies the first 15 minutes to form a range and evaluates confirmed breakouts. The dashboard backtest engine (`strategy.py`, `backtest.py`) now defines the opening range from traded bars timestamped 09:15–09:29 IST on the session date and supports sparse trade-minute data; no-trade minutes are never fabricated. Backtest replay is causal: a signal on a completed bar enters at the next bar's open within the same session before the MIS cutoff (15:05 IST), exits resolve on subsequent bars (stop before target), and any open position is force-closed at the last pre-cutoff bar. At most one entry per symbol per session is taken and positions never carry overnight. Entry and exit fills both incur adverse slippage, and fees are modeled. Candles lack depth. Watchlist screening and multiple strategies are implemented in the research/dashboard modules; automated discovery remains research-only and no order is placed.

```powershell
python opening_range.py --output output/opening-range-example
python historical_opening_range.py --source output/opening-range-history/raw --output output/opening-range-history/study
python historical_opening_range.py --source output/opening-range-history/raw --output output/opening-range-history/coverage --coverage-only
```

The historical input directory needs separate `TRIDENT.json`, `YESBANK.json`, and `HCC.json` candle arrays. Use fresh output paths. The fixed study used 20 complete shared sessions from September 22 through December 2, 2026, ₹200 starting cash, and a strict entry cap below ₹25. It recorded 12 closed simulated trades and 48 skipped symbol-sessions. Ending equity was ₹192.49 after modeled costs, with ₹15.18 maximum drawdown. **December 4 onward is reserved for holdout evaluation.** Preserve the rules and dataset split when comparing changes.

The follow-up data audit found 50 candidate dates, 21 complete and 29 excluded. September 21 was complete but fell outside the latest 20 baseline dates. The audit counted 30 invalid 09:15 opening candles, 21 later missing minutes and no duplicate timestamps. HCC accounted for 14 of those 21 later gaps. Re-fetching October 28 reproduced the invalid opening prices in Kotak's raw data. A November 12 HCC minute was still missing, and the December 2 control had all 360 required minutes per symbol. No replacement recovered the excluded samples. Local raw data and traces are ignored by Git.

The historical baseline verifies behavior under fixed assumptions. It does not establish profitability, fill quality or live strategy performance.

## Prospective live PAPER validation (December 24, 2026)

A bounded read-only live PAPER validation ran on December 24, 2026 from 12:41:31 to 13:06:31 IST (1,500 seconds; ignored `output/live-paper-20261224/`). It used explicit `strategy.signal_mode: "live"`, `data_label: "external"`, a 14-symbol NSE EQ watchlist, ORB/Momentum/VWAP, virtual starting cash ₹1,00,000, max position ₹25,000, risk per entry ₹1,000, daily loss limit ₹2,000, max entries per day 5, max concurrent positions 2, quote age 60 seconds and spread limit 50 bps. It was stopped at the configured time bound before the 15:15 IST session close, so the recorded outcome is **`incomplete`** (`The session was stopped before the configured close.`). All simulated positions were closed by the end.

**Live data observed.** `KotakReadOnlyMarketData` used the consumer key only for read-only `historical/details` (`1min`) and `NeoAPI.quotes`; it did not sign in, call order endpoints or write historical/holdout data. The final scan at 13:06 IST evaluated all 14 watchlist symbols with 232 one-minute bars each (09:15–13:06 IST), 0 skipped rows and 14/14 validated quotes. Earlier scans used the old 0.75-second request interval loaded before the default was raised to 6.5 seconds, so they hit the historical endpoint throttle (HTTP 429) and 60-second cooldown and recorded unavailable symbols. The 6.5-second default pacing is implemented and mock-tested; it was not used by this run and awaits live observation over a full scan sequence. Final strategy scan: 14 sampled, 14 evaluated, 0 scan rejections; 145 live evaluations per strategy across the session.

**Actual simulated fills (5 closed round trips, 10 fills):**

| Strategy | Symbol | Simulated BUY | Simulated SELL | Exit reason | Net P&L (modeled) |
|---|---|---|---|---|---|
| Momentum | HDFCBANK-EQ | 29 @ ₹861.03 (12:42:36) | 29 @ ₹860.02 (12:52:53) | strategy_exit | −₹38.14 |
| Momentum | SBIN-EQ | 22 @ ₹1,094.55 (12:44:45) | 22 @ ₹1,091.05 (12:55:02) | strategy_exit | −₹85.52 |
| Momentum | ICICIBANK-EQ | 15 @ ₹1,631.72 (12:52:53) | 15 @ ₹1,633.88 (12:58:19) | target | +₹23.71 |
| VWAP | ICICIBANK-EQ | 15 @ ₹1,630.82 (12:42:36) | 15 @ ₹1,629.58 (12:44:45) | strategy_exit | −₹27.28 |
| VWAP | HDFCBANK-EQ | 29 @ ₹861.08 (12:55:02) | 29 @ ₹859.92 (12:56:15) | strategy_exit | −₹42.49 |

**Performance (modeled, one bounded run).** 5 closed trades; 1 win, 4 losses (20% win rate); exit reasons 4 `strategy_exit`, 1 `target`; gross P&L −₹126.13; estimated MIS fees ₹43.59; net P&L −₹169.72. Ending virtual equity ₹99,830.28 from ₹1,00,000. Momentum: 3 trades, 1 win, 2 losses, gross −₹73.89, fees ₹26.06, net −₹99.95. VWAP: 2 trades, 0 wins, 2 losses, gross −₹52.24, fees ₹17.53, net −₹69.77. Opening range: 0 closed trades. All P&L is simulated and fees are modeled estimates; this single 25-minute sample is not evidence of profitability.

**Per-strategy verification status (report and `/api/session`):**

| Strategy | `signal` | `actionable_signal` | `entry` | `exit` | Observed live evidence |
|---|---|---|---|---|---|
| Opening range (ORB) | verified | verified | **unverified** | **unverified** | 145 evaluations; 90 SELL, 50 HOLD, 5 BUY. No ORB entry fill occurred: BUY signals were rejected after position/entry limits were reached (latest rejection: max daily entries 5), and SELL signals were rejected because long-only PAPER had no open position. No ORB exit fill was observed. |
| Momentum | verified | verified | verified | verified | 145 evaluations; 76 BUY, 64 SELL, 5 HOLD; 3 entries and 3 exits filled. |
| VWAP | verified | verified | verified | verified | 145 evaluations; 25 BUY, 19 SELL, 101 HOLD; 2 entries and 2 exits filled. |

Summary: `signal_verified=[opening_range, momentum, vwap]`, `actionable_signal_verified=[opening_range, momentum, vwap]`, `entry_verified=[momentum, vwap]`, `exit_verified=[momentum, vwap]`, `all_strategies_entry_exit_verified=false`. Disclosures record `paper_only=true`, `real_orders_submitted=0`, `live_auto_enabled=false`, `historical_cache_written=false`, `holdout_touched=false`. The historical cache SHA-256 fingerprint before and after is identical (`253f60e6e58e2579b150789af493fd36eb793e7ab001720125b21e1f92442e2e`, 1,298,432 bytes), confirming no cache or holdout writes. 173 rejection records were logged: 4 provider HTTP 429, 22 provider cooldown, 91 stale/future quote rejections (broker quote timestamp ahead of the local clock by about 15 seconds), 26 SELL-without-long-position rejections, 16 max-daily-entries rejections and 14 max-concurrent-positions rejections.

**Remaining unverified:** ORB entry and exit; completion through the configured 15:15 IST close rather than a bounded stop; and the new 6.5-second default pacing in a live run. Historical replay remains separate and unresolved: the strict `minute_day_reconciles()` guard still fails 3/9 cached sessions, no complete 375-minute cached session exists, and real-data strategy comparison remains `compared_symbols: 0`. No live data or quotes from this run were applied to historical or holdout decisions.

## Strategy research platform (December 24, 2026)

The PAPER-only Strategy Research platform is implemented and offline-tested with mock data and temporary SQLite journals: shared (default) or independent isolated per-strategy virtual portfolios, one immutable quote snapshot shared per update, Decimal closed-trade analytics with explicit unavailable metrics, deduped research persistence/classification, 15-section non-overwriting JSON/CSV/HTML morning reports and `/api/strategy-research/*`. The eight-panel dashboard section is verified in Playwright with mocked API responses. No live-market independent-mode PAPER session, real-backend browser run or contract-note charge reconciliation was performed in this update. Independent book results are simulated research evidence only; shared-mode live PAPER validation records above are unchanged, and the December 4 holdout and December 28 prepared configuration/runbook remain untouched. See [strategy research](../architecture/strategy-research.md).

## Strategy comparison

Run all three strategies (ORB, Momentum, VWAP) on identical cached OHLCV data with identical budget constraints:

```powershell
python compare_strategies.py --from-date 2026-11-01 --to-date 2026-12-03 --max-symbols 50
```

The comparison report includes trades, win rate, gross/net P&L, transaction charges, maximum drawdown, exit reasons and data coverage. All strategies use the same per-bar replay, MIS cutoff (15:05 IST), adverse entry and exit slippage, and charge estimator. Opening-range signals use the 09:15–09:29 IST window and require the breakout bar to be from the same session at or after 09:30 IST. The holdout window (2026-12-04 onward) is preserved for separate evaluation after parameters are finalized.

**Prerequisite:** The historical cache must be populated with authorized Kotak data before meaningful comparisons can be made. Without cached OHLCV candles, all strategies report zero trades.

The dashboard Historical Data pilot tests three strategies on the same complete minute series and displays missing timestamps and source failures separately. Full-mode coverage allows broker-confirmed no-trade minutes only when each session reconciles with the cached daily bar (high/low exact, volume within 1%); strategies receive only traded bars and no candle is fabricated. The flow, including full-mode completion and comparison, is mock-tested with a fake broker. A first live read-only full-mode batch 1 returned `partial` with zero confirmed no-trade minutes (5 skipped response rows and a strict chunk guard) and no comparison; three of nine sessions also fail reconciliation on volume/low. Live full-mode completion and real-data strategy comparison remain unverified pending a decision on guard/data handling. The legacy offline baseline above is unchanged and was not recomputed.
