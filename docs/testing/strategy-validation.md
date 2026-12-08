# Strategy validation

The offline opening-range strategy uses the first 15 minutes to form a range and evaluates confirmed breakouts. Historical candle replay uses the next available candle open, with conservative assumptions for execution. Candles lack depth, so fees and fills are modeled. Watchlist screening and multiple strategy selection remain planned.

```powershell
python opening_range.py --output output/opening-range-example
python historical_opening_range.py --source output/opening-range-history/raw --output output/opening-range-history/study
python historical_opening_range.py --source output/opening-range-history/raw --output output/opening-range-history/coverage --coverage-only
```

The historical input directory needs separate `TRIDENT.json`, `YESBANK.json`, and `HCC.json` candle arrays. Use fresh output paths. The fixed study used 20 complete shared sessions from September 22 through December 2, 2026, ₹200 starting cash, and a strict entry cap below ₹25. It recorded 12 closed simulated trades and 48 skipped symbol-sessions. Ending equity was ₹192.49 after modeled costs, with ₹15.18 maximum drawdown. **December 4 onward is reserved for holdout evaluation.** Preserve the rules and dataset split when comparing changes.

The follow-up data audit found 50 candidate dates, 21 complete and 29 excluded. September 21 was complete but fell outside the latest 20 baseline dates. The audit counted 30 invalid 09:15 opening candles, 21 later missing minutes and no duplicate timestamps. HCC accounted for 14 of those 21 later gaps. Re-fetching October 28 reproduced the invalid opening prices in Kotak's raw data. A November 12 HCC minute was still missing, and the December 2 control had all 360 required minutes per symbol. No replacement recovered the excluded samples. Local raw data and traces are ignored by Git.

The historical baseline verifies behavior under fixed assumptions. It does not establish profitability, fill quality or live strategy performance.
