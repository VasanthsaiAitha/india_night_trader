# News shadow evaluation

The evaluator runs after the PAPER session. It compares two virtual INR 200 books using the recorded ORB fill tape. The baseline retains every completed ORB entry and exit. The shadow omits entries with eligible material negative news. It keeps the baseline fill prices and charges for retained trades. No freed-capital replacement signals are simulated, so this measures the effect of suppressing recorded entries. It does not count signals that never filled or estimate hypothetical drawdown between exits.

## Next overnight session

1. In the existing local dashboard, open PAPER setup. Select the existing live ORB-only strategy, watchlist, schedule and risk settings. Confirm the ORB portfolio starts with INR 200 and that the execution mode is PAPER. Use the usual supervised PAPER startup and retain its completed report.json. The Phase 7 full-day comparison launcher enforces a different profile and is unsuitable for this INR 200 run.
2. Keep automated news collection disabled. Use only authorized material observed through the existing manual refresh or import flow before decisions. Preserve the matching news journal through close. Exclude legacy archives with known inaccurate observation timestamps and imports collected only after the session.
3. Once the session is complete and flat, generate the comparison from the repository root.

```powershell
& ./.venv/Scripts/python.exe -B -m scripts.utilities.evaluate_news_shadow --news-db output/news/news.sqlite3 --output output/news/shadow.json path/to/report.json
```

Pass one completed report per date for cumulative results. The default news window is 24 hours and the deterministic materiality threshold is 0.65. Set both before the session. Use `--observe-only` to record context without hypothetical skips. Open the resulting local file in the News Shadow Evaluation panel. No file upload or new feed request is needed.

## Independent review

Run the same command with `--reviewer reviewer1` and a separate output filename, omitting the session report argument. It exports an existing blind review queue, including duplicate candidates. Review issuer identity, sentiment, category and materiality against authorized source evidence. Submit independently confirmed labels through the existing quality panel. Until reviewers submit labels, accuracy is unavailable. Missing, stale, ambiguous and conflicting evidence must be interpreted separately from neutral news. The comparison counts missing, stale, conflicting, unavailable and bounded-query coverage separately.

No scheduled provider has documented permission for this use. ET, Mint, CNBC-TV18 and RBI stay blocked. Prefer authorized local imports, a licensed feed with explicit storage rights, or an official issuer source after verifying scope and retention. See the [provider matrix](news-provider-permissions.md).

Fee totals come from recorded PAPER fills, and modeled slippage is reflected in fill prices. Individual tax components, separate spread/slippage attribution, full signal counts and intratrade drawdown are unavailable in this comparison. The win-rate interval is descriptive and assumes independent outcomes. Trades from the same day or issuer can be correlated.
