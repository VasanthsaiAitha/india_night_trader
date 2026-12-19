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

## Strategy comparison

Run all three strategies (ORB, Momentum, VWAP) on identical cached OHLCV data with identical budget constraints:

```powershell
python compare_strategies.py --from-date 2026-11-01 --to-date 2026-12-03 --max-symbols 50
```

The comparison report includes trades, win rate, gross/net P&L, transaction charges, maximum drawdown, exit reasons and data coverage. All strategies use the same per-bar replay, MIS cutoff (15:05 IST), adverse entry and exit slippage, and charge estimator. Opening-range signals use the 09:15–09:29 IST window and require the breakout bar to be from the same session at or after 09:30 IST. The holdout window (2026-12-04 onward) is preserved for separate evaluation after parameters are finalized.

**Prerequisite:** The historical cache must be populated with authorized Kotak data before meaningful comparisons can be made. Without cached OHLCV candles, all strategies report zero trades.

The dashboard Historical Data pilot tests three strategies on the same complete minute series and displays missing timestamps and source failures separately. Full-mode coverage allows broker-confirmed no-trade minutes only when each session reconciles with the cached daily bar (high/low exact, volume within 1%); strategies receive only traded bars and no candle is fabricated. The flow, including full-mode completion and comparison, is mock-tested with a fake broker. A first live read-only full-mode batch 1 returned `partial` with zero confirmed no-trade minutes (5 skipped response rows and a strict chunk guard) and no comparison; three of nine sessions also fail reconciliation on volume/low. Live full-mode completion and real-data strategy comparison remain unverified pending a decision on guard/data handling. The legacy offline baseline above is unchanged and was not recomputed.
