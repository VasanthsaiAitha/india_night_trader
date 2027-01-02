# Kotak market data

The prospective PAPER adapter gates quotes and minute candles through one monotonic REST pacer. The opt-in SFeed adapter uses an authenticated client and an in-memory generation-aware depth cache. Shadow trade candles have no strategy or historical-cache consumer. The research-only dynamic scanner consumes cached market data only and never contacts a broker by default. [Execution reliability](execution-reliability.md) [Streaming guide](../guides/market-data-streaming.md) [Dynamic selection](dynamic-selection.md)

## TejHQ historical watchlist pilot

The pilot reads local JSON captures of dated NSE equity snapshots and corporate actions. The snapshot row's observed ticker, EQ series and ISIN are used to validate each session. The keyless date comes from the source request; captured metadata is checked when present. TejHQ's per-symbol OHLCV route can follow names through ticker changes and its row schema lacks the historical identity fields. INR OHLC values stay decimal until the daily pipeline converts them once to integer paise. Volume retains its reported share count. [TejHQ OpenAPI](https://api.tejhq.dev/openapi.yaml) · [Snapshot exporter](https://github.com/tejhq/tej-bazaar/blob/master/pipeline/export_json.py) · [Published dataset schema](https://huggingface.co/datasets/tejhq/indian-markets/blob/main/README.md)

The existing `DailyPipeline` owns the SQLite storage and dates corporate actions by both their ex-date and evidenced availability. The pilot uses a dedicated SQLite application ID and a pilot manifest before opening a file for writes. Bars, observed identity records and accepted corporate actions commit in the same transaction. Identical bars deduplicate, conflicting observations roll back the batch, and later files can fill holes below the latest stored date. Split ratios use old face value over new face value. Bonus ratios use total shares after the issue over original shares. Adjustments change prior prices at the query horizon. Volume stays on its raw share basis. Unsupported actions and actions without a matching ex-date EQ identity stay outside adjusted research calculations.

`StagedScanner` ranks the bounded watchlist with the same eligibility and scoring stages as Dynamic Selection. This pilot passes an ISIN validator and a research EOD calendar while the other callers continue using their defaults. The November 8 Muhurat session counts only for EOD research. Ranking depends on the observed dated identities and pre-holdout bars. It is a retrospective watchlist comparison. The configured watchlist does not establish historical universe membership, and a snapshot obtained later does not establish the historical release time of a corrected price.

The dashboard API reads the optional `NIGHT_TRADER_MARKET_DATA_PILOT_DB` in SQLite read-only mode. The six loopback dashboard GET endpoints under `/api/market-data` are `/health`, `/providers`, `/coverage`, `/providers/{provider_id}/health`, `/circuit-breakers` and `/budgets`. Coverage accepts `start_date`, `end_date` and comma-separated watchlist tickers in `tokens`. The report states the historical scope, input type, sampled ticker count and actual symbol-session counts. The state endpoints expose in-process transport metrics. They do not store or report authorization references, file paths or upstream exception text.

TejHQ's keyless transport has an explicit enable switch and must pass the code-owned provider permission matrix. Attempt reservation is serialized. A 4-per-10-second local limit provides headroom under the published cap, daily attempts use the 05:30 IST reset, and each HTTP 429 starts a cooldown honoring `Retry-After`. Repeated failures open the breaker and one probe is admitted on recovery. State is process-local. The application starts with transport disabled and has no TejHQ scheduler or market-data write endpoint. [Operator guide](../guides/market-data-pilot.md) · [TejHQ terms](https://tejhq.dev/data-terms)

## Current paths

- Dashboard-managed external paper quotes use the authenticated backend. It maps configured NSE cash symbols to instrument tokens, requests REST depth in batches, preserves `lstup_time`, and writes complete atomic snapshots. A failed request publishes a disconnect marker when the file can be written. Synthetic mode generates local sample quotes.
- The independent WebSocket adapter uses the SDK's `SFeedScrip.last_update_time` for source time and tracks receipt time separately. It publishes only fresh batches with every instrument and clears pending quotes on disconnect. Restart the adapter after disconnect.
- The engine independently checks timestamps, depth, duplicates, spread and watchlist completeness. It blocks paper fills when the feed is invalid. Windows sharing retries cover snapshot replacement and reads. Intermediate report errors do not imply a final report exists.
- Prospective live PAPER strategy validation uses `KotakReadOnlyMarketData` in `live_market_data.py` with `NEO_CONSUMER_KEY` only. It calls read-only `historical/details` (`1min`, single-day) and `NeoAPI.quotes` snapshots, validates shape, trade date, identity and staleness, never signs in, never calls order endpoints and never writes the historical cache. Requests are paced at 6.5 seconds by default to stay under the observed historical throttle (~10 requests/minute); HTTP 429 starts a 60-second cooldown recorded as an explicit rejection. The December 24, 2026 live PAPER run observed 232 one-minute bars per symbol for 14/14 watchlist symbols in its final scan; that run loaded the earlier 0.75-second interval and hit 429/cooldown before the final scan. The 6.5-second default is mock-tested and awaits live observation over a full scan sequence. This path is separate from historical replay and never touches the holdout. See [strategy validation](../testing/strategy-validation.md).

### Diagnostics and standalone feed

The default quote checker calls REST. `--snapshot` and `--stream` use the authenticated WebSocket. `--holdings` checks the broker portfolio without submitting an order. For the separate WebSocket paper feed, supply an external paper config plus a JSON token-to-symbol mapping, such as `{"123":"EXAMPLE"}` with a verified real token and matching configured rule.

```powershell
python kotak_quote_check.py --paper-feed --config paper.json --instruments instruments.json --output output/latest.json --feed-seconds 120
python night_trader.py watch --config paper.json --input output/latest.json --output output/connected-paper
```

Use separate terminals and the same snapshot path. Offline fixtures can be published with `python quote_adapter.py --instruments instruments.json --input quotes.json --output output/latest.json`. The message array uses `instrument_id`, `timestamp` with an offset, `bid`, `ask`, `bid_size` and `ask_size`. Use `quote_adapter.py --disconnect --output output/latest.json` to publish a disconnect.

### Evidence and limitations

A December 4 IST WebSocket smoke test observed depth updates with independently changing last-update and last-trade timestamps. An external paper run on TRIDENT, YESBANK and HCC recorded three simulated buys and three stop exits, closing at ₹198.83 on ₹200 after ₹0.28 modeled fees. The feed stopped early with a Windows PermissionError. Reproducing a snapshot lock established a plausible cause, and later tests covered sharing failure recovery. It did not identify the exact original failing operation. Full-session coverage of the dashboard-managed REST worker remains pending.

### Historical data diagnostics

When a Kotak historical API call returns HTTP 200 but the payload fails validation, structural diagnostics are written to `output/live-test/historical_debug.json`. The file captures the top-level status field, echoed interval, whether `data.candles` is a list, the candle count, response keys and data type. This allows post-hoc diagnosis without re-requesting data from the broker.

The `broker_rows()` parser in `historical_dashboard.py` validates each layer of the response independently (payload type, status, interval echo, data container, candles list) and includes the actual values in error messages. Malformed individual candle rows are skipped rather than rejecting the entire response.

Kotak's official candle format is a 7-element positional array: `[timestamp, open, high, low, close, volume, oi]`. The OI field is not yet populated (Phase 1). The parser reads only the first 6 elements.

### Daily History Diagnostic

The Historical Data dashboard panel includes a "Daily History Diagnostic" button that performs a single-stock daily candle probe for 20MICRONS-EQ. It reuses the existing authenticated Kotak session, requests only daily candles (never one-minute), preserves the rate-limit cooldown, and captures the full redacted response structure including HTTP status, interval echo, broker codes, validation result and the exact failure message. Candles are stored only if all validation checks pass. The December 4 holdout is enforced by clamping the end date. The diagnostic verifies the documented interval format by comparing the broker's echoed interval against the requested "D".

### Kotak Historical Data API Limits

From the [official Kotak historical-data documentation](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md):

| Interval | Max Range (calendar days) |
|---|---|
| 1min, 3min, 5min | 30 |
| 10min, 15min | 60 |
| 30min, 60min | 90 |
| D (daily), W (weekly) | 180 |

The `HistoricalJob` automatically splits date ranges that exceed these limits into multiple requests. The daily-only mode uses at most 89 calendar days for ranking lookback, well within the 180-day limit.

### Daily-Only Download Mode

The historical dashboard supports two modes:

- **Daily-only** (default): Downloads daily candles for stock ranking only. Never requests one-minute data. Suitable for gradual expansion to 5, 10, 20, 40 stocks while respecting rate limits. Ranking runs on available daily data.
- **Full**: Downloads both daily and one-minute candles for strategy comparison. Requires separate rate-limit budget for each interval.

Without an explicit coverage target, batch sizes expand through 1 → 5 → 10 → 20 → 40 on successive completions. Each batch respects the existing rate-limit cooldown between requests. A caller may set an explicit target up to 200 stocks per run, subject to the request cap and Kotak limits.

### Observed Broker Response Format

The live 20MICRONS-EQ daily probe (December 19, 2026) returned HTTP 200 with the following characteristics that differ from the Kotak documentation:

- **Status casing**: The broker returned `"SUCCESS"` (uppercase), not `"success"` (lowercase). The parser now uses case-insensitive comparison via `.casefold()`.
- **Missing interval field**: The broker omitted the `interval` field entirely. A missing interval is treated as matching the request; only a conflicting value (e.g., `"1D"` when `"D"` was requested) is rejected.
- **Candle format**: 7-element positional arrays `[timestamp, open, high, low, close, volume, oi]`, consistent with the official documentation.

These differences are handled without weakening validation: error statuses are still rejected, conflicting intervals are still rejected, and malformed candle rows are still skipped.

[Official REST quote reference](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/quotes.md) · [Kotak SDK WebSocket guide](https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/guides/websocket.md) · [Kotak historical data API](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md)

## Dashboard historical pilot

Sign in using the existing dashboard, open **Strategy Intelligence → Historical Data**, confirm that your Kotak terms permit collection, local storage and PAPER research, then select **Fetch Data**. The checkbox records operator confirmation. It does not grant broker entitlement. The dashboard calls the documented Kotak SDK historical data method and does not use NSE website downloads or a paid data provider.

Without an explicit target, the pilot advances through the default batch sizes 1 → 5 → 10 → 20 → 40. The dashboard and `POST /api/dashboard/historical-data` also accept a coverage target up to 200 stocks, a maximum price per share, a minimum average daily volume and a per-run broker request cap (default 100; maximum 1000). Candidate prioritization happens before any broker request using only cached daily evidence available as of the window end: cached latest close and recent average volume filter out symbols already above the budget or below the liquidity floor with explicit pre-fetch reasons (`Price above budget INR ...` or `Avg volume below ...`); eligible cached symbols are scored and ordered first, and uncached symbols follow deterministically for post-fetch evaluation. The selected candidates and skipped-before-fetch rejections are recorded in job state and shown in the dashboard, separately from post-fetch ranking rejections. Sample counts are always reported separately from the NSE master size.

The December 4 holdout boundary is preserved. In default daily-only mode the job requests only daily (`D`) data over up to 90 calendar days, ending before both the current India date and December 4, 2026. Full mode also requests one-minute data over 14 calendar days and checks the regular 09:15–15:29 IST minute grid, using the provider's bar-start timestamps. Trade-minute omissions confirmed against the daily bar count as no-trade minutes for completeness (see below); no candle is fabricated. Timestamp freshness in this panel means the latest stored or confirmed-covered bar matches the expected end of the historical window. It does not indicate a current live quote.

Valid rows are stored in the existing SQLite cache with explicit rupee units and a Kotak dashboard source marker. Subsequent jobs reuse matching validated bars from that source and request only contiguous missing trading-date spans, split to Kotak's per-interval request limits; cached dates are not re-fetched. Each run tracks `requests_made` against `max_requests`, requested ranges, coverage ratio and target completion. Reaching the request cap or observing a rate-limit/auth diagnostic pauses the run with a reason and cooldown time instead of sending further requests. The shared Kotak session paces reads, honors persisted rate-limit cooldowns, and stops further calls in the run on HTTP 429/401/403 rather than repeatedly retrying a throttled request. A paused run can be resumed from the button. Progress and errors are process-local and sanitized. Cached candles survive a restart. Legacy or archived data without matching provenance is not automatically imported. The existing three-symbol archive has documented gaps and requires a separate date, interval, identity, and permission audit.

The dashboard Historical Data panel includes a "Kotak sign-in and historical-data permission" checklist: sign in until the session is ACTIVE, confirm Kotak data terms permit historical collection/local storage/PAPER research, tick the permission checkbox, and re-sign-in/check entitlement if an auth diagnostic appears. It never scrapes NSE. Pre-fetch selection, skipped-before-fetch rejections, request diagnostics, paused/cooldown/auth alerts, coverage detail and unresolved minute/daily sessions are displayed in the panel. The API validates `daily_only` as a boolean and accepts `target_size`/`coverage_target`, `max_price_inr`/`budget`, `min_average_volume` and `max_requests`.

### Daily absences

Some symbols legitimately have no daily candle on an NSE trading day (for example, no trade that session). `broker_rows` validates the surrounding response shape, status and interval first; when a structurally valid, successful daily response omits a trading day, `HistoricalJob` can record that date in `daily_absences` for that symbol/token/source. It never fabricates an OHLCV bar.

Absence confirmation is conservative: the bar series must still contain a valid bar (at least 80% coverage of the expected window), no malformed or invalid row may have been involved, and the latest returned bar must equal the expected window end. Empty responses, sparse data below the guard, failures, and every unresolved one-minute timestamp leave the batch `partial`. Ranking completeness still uses actual returned bars rather than filled absences, so a symbol with confirmed absent days reports its raw coverage (for example 58/59).

On resume, the job reuses persisted absences and makes no extra broker request for those dates. If a later broker response supplies the missing daily candle, storing it clears the absence record. Coverage entries expose `confirmed_absent` and `unresolved_missing`. When a run is `partial`, the dashboard action retries the same batch; only a `complete` batch advances to the next batch size.

### No-trade minutes (full mode)

Kotak's one-minute endpoint returns trade-minute bars only and omits minutes with no trade. In full mode, `HistoricalJob` requests daily bars before one-minute bars (`("D", "1min")`) so each session can be reconciled against its cached daily bar. The policy is implemented and covered by fake-broker tests. The first live full-mode batch (December 19, 2026) returned `partial` with no confirmed no-trade minutes and no strategy comparison; see [Live full-mode attempt](#live-full-mode-attempt-december-19-2026).

- **Eligibility:** only minute-aligned timestamps on NSE trading days inside the regular session `[09:15, 15:30)` IST can be recorded. Omitted minutes are stored in `minute_absences` with symbol, token, timestamp, trade date, source and confirmation time. No candle is fabricated.
- **Conservative confirmation:** an omitted minute is confirmed only when the `1min` response chunk was non-empty, structurally valid, carried no malformed or invalid rows, and each affected day's traded minute bars reconcile with the cached daily bar via `minute_day_reconciles()`: the daily volume is positive, summed minute volume is within 1% of daily volume, and minute high/low match the daily high/low exactly. A day with no daily bar or without reconciliation leaves its minutes unresolved and the series `partial`.
- **Coverage and reuse:** confirmed absences satisfy the 1-minute window and freshness checks for comparison and are exposed as `confirmed_absent`; unresolved omitted minutes remain `unresolved_missing`. A repeated run reuses persisted absences without a broker request. A later stored candle for that timestamp and source deletes the matching absence.
- **Comparison semantics:** confirmed no-trade minutes count as complete without entering the candle series. Strategies and indicators receive only actually traded bars. Symbols with complete one-minute coverage (stored trade bars plus confirmed no-trade minutes) feed `compare_strategies()`; the dashboard shows `compared_symbols` and the three strategy results.

The dashboard ranks the sample from verified-source daily candles in both modes. Full mode also compares ORB, Momentum and VWAP on the same complete one-minute series before the holdout; daily-only mode never requests one-minute candles and records `comparison: null`. Results are simulated. Current-master membership implies survivorship bias. The test environment verified the flow with a fake broker and no real orders. Authorized live daily-only runs on December 19, 2026 verified batches 1, 5, 10, 20 and 40 plus zero-request reuse at 40: all requests were `D` only, the cache ended at 2,348 daily bars across 40 symbols through `2026-12-03`, and 12 broker-confirmed omitted days were recorded without fabricating candles. The 40-symbol ranking produced one PAPER shortlist candidate and 39 rejections. A subsequent read-only `1min` diagnostic for `20MICRONS-EQ` returned 172 structurally valid bars for `2026-12-03` (HTTP 200, `SUCCESS`) that reconcile with the daily volume and high/low, showing that Kotak returns trade-minute bars only and omits minutes without trades. That session covers 172 of the 375 expected regular-session grid timestamps; the no-trade minute policy was subsequently implemented to handle such sessions and is mock-tested. The first live full-mode batch (batch 1, `20MICRONS-EQ`) later returned `partial` with zero confirmed no-trade minutes, so live full-mode coverage and real-data strategy comparison remain unverified.

[Official Kotak historical data API](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/historical-data.md)

The live diagnostic starts with one daily symbol and daily-only jobs expand through 5, 10, 20 and 40 stocks after a complete fetch, reusing the prior subset and its cached bars. A broker throttle stops further requests. The dashboard reports the exact HTTP status, allowlisted broker codes, Retry-After header and resume time when supplied. The broker cooldown is stored locally across dashboard restarts. A missing Retry-After uses the existing 60-second fallback. The three-second browser status poll reads local state. The backend order monitor still makes broker reads on its 20-second cadence and shares session pacing with history. Do not suspend supervised monitoring to increase download throughput.

### Historical host fallback on HTTP 503

Live daily probes on December 19, 2026 showed the authenticated session's data-center host (`cis`/`e41`/`e43`) returning `HTTP 503 — Circuit breaker is open - too many recent failures`, while the same read-only daily request succeeded on `mis`/`e21`/`e22`. `kotak_session.py` therefore retries a `historical_data` request once on `HISTORICAL_FALLBACK_BASE_URL = "https://mis.kotaksecurities.com"` when the session host returns an upstream-dependency 503. The original `configuration.base_url` is restored in a `finally` block, and the diagnostic records `fallback_used: true`. HTTP 429 is never retried on the fallback host, and non-historical requests keep using the session host.

### Live daily-only verification (December 19, 2026)

Authorized read-only dashboard runs used the authenticated Kotak session in daily-only mode. Sample sizes are reported separately from the 2,435-instrument master. An initial run verified batches 1, 5 and 10, then stopped at batch 20 (`GANGESSECU-EQ` 58/59) before broker-confirmed absences were implemented. After that fix, a backend restart and fresh sign-in, the full sequence completed:

| Batch | Result | Coverage | Stored / reused | Notes |
|---|---|---|---|---|
| 1 | Complete | 1/1 at 59/59 | 0 / 59 | Reused from the initial run (which stored 38, reused 21). |
| 5 | Complete | 5/5 at 59/59 | 0 / 295 | Reused from the initial run (which stored 59, reused 236 across cooldown resumes). |
| 10 | Complete | 10/10 at 59/59 | 0 / 590 | Reused from the initial run (which stored 59, reused 531; one out-of-grid row skipped then). |
| 20 | Complete | 20 symbols; 1,179/1,180 present, 1 confirmed absent, 0 unresolved | 0 / 1,179 | `GANGESSECU-EQ` 58/59 with `2026-09-29` recorded as broker-confirmed absent from a valid `D` response; no fabricated candle. |
| 40 | Complete | 40 symbols; 2,348/2,360 present, 12 confirmed absent, 0 unresolved | 118 / 2,230 | Completed after 10 automatic 60-second cooldown waits for `HTTP 429`. Two skipped rows were already-cached enclosing-range bars (`VENUSREM-EQ`, `WAKEFIT-EQ`). |
| 40 repeat | Complete | 40 symbols; 2,348 present, 12 confirmed absent, 0 unresolved | 0 / 2,348 | Zero broker attempts and zero failures. |

During that daily-only verification run, all live historical attempts and coverage rows used interval `D`; no `1min` request or strategy comparison occurred (`comparison: null`, `compared_symbols: 0`). Live historical attempts recorded `fallback_used: true` and `HTTP 200` for successful series; `HTTP 429` enforced the 60-second cooldown and resumes made incremental progress. Cache verification at that stage (after batch 40, before intraday work): 2,348 rows across 40 symbols, all source `kotak_dashboard_history`, dates `2026-09-07` to `2026-12-03`, zero rows on or after `2026-12-04`, zero intraday timestamps, and 12 `daily_absences` records with no date overlapping a stored candle.

Confirmed absences: `GANGESSECU-EQ` 58/59 (1), `SHRIKRISH-EQ` 56/59 (3), and `SONAL-EQ` 51/59 (8). All three are very low-volume names (average volume 1,189-2,196) and were rejected on price; ranking completeness used their raw returned coverage rather than filling absent dates.

Ranking the 40-symbol sample produced a shortlist of **1** and **39** rejections. Shortlist: `MADHAVIPL-EQ` (MADHAV INFRA PROJECTS L), price INR 7.97, average volume 178,883, relative volume 1.86, ATR 4.91%, completeness 1.0, score 59.51. Rejections: 37 `Price above max 25.0`, 1 `Avg volume below 50,000` (`DGCONTENT-EQ`), and 1 `Relative volume below 1.0` (`NECLIFE-EQ`). This is a PAPER research ranking, not an order. The earlier 20-symbol ranking produced an empty shortlist and 20 rejections. The no-trade minute policy, opening-range window and walk-forward backtest replay are implemented and mock-tested. A first live full-mode batch returned `partial` without confirmed no-trade minutes or a strategy comparison; real-data comparison remains unverified.

The daily diagnostic reports out-of-grid response dates and compares cached OHLCV with the fresh Kotak response before and after storing validated rows. The one-minute diagnostic requests one stock for the final regular session before the holdout and reports its timestamp coverage. The pilot continues to use regular sessions and excludes special sessions from comparisons.

### Daily reconciliation and one-minute diagnostics (December 19, 2026)

- **Daily OHLCV reconciliation:** `20MICRONS-EQ` daily diagnostic for `2026-11-03` to `2026-12-03` returned HTTP 200 `SUCCESS`, validation passed, 21/21 cached daily bars matched the fresh response before and after storing, missing 0, and one out-of-grid row dated `2026-11-08` (Sunday special session) was ignored and not stored.
- **One-minute session:** `20MICRONS-EQ` one-minute diagnostic for `2026-12-03` returned HTTP 200 `SUCCESS`, validation passed, and stored 172 valid bars out of 375 expected regular-session grid timestamps (missing 203), covering 09:17–15:29 IST with irregular 1–13 minute gaps and no zero-volume bars. Summed minute volume (30,083 shares) and high/low matched the daily bar (29,961 shares; high 181.98; low 176.00), showing the broker returns only minutes with trades.
- **Status (before the no-trade minute policy):** one-minute broker access worked read-only, but the strict regular-session minute grid marked this symbol incomplete. The subsequent no-trade minute policy (daily-first fetch plus per-day reconciliation with the daily bar) and opening-range window fix are implemented and mock-tested. Cache after these diagnostics: 2,348 daily rows across 40 symbols plus 172 intraday rows for `20MICRONS-EQ` on `2026-12-03`, no rows on or after `2026-12-04`, and 12 `daily_absences` records.

### Live full-mode attempt (December 19, 2026)

Read-only full-mode batch 1 was attempted after restarting the backend and signing in with a fresh operator TOTP (`POST /api/dashboard/historical-data` with `daily_only: false`). The job stayed at batch size 1 and returned `partial` with the 1-minute failure `Missing expected historical timestamps.`

- **Daily series:** complete from cache; 59/59 bars reused, fresh through `2026-12-03`, zero broker requests.
- **One-minute series:** one request for `2026-11-20` to `2026-12-03` (`fallback_used: true`, `HTTP 200`, `SUCCESS`, 1,777 candles) stored 1,772 valid bars across 9 sessions and skipped 5 rows. Coverage: 1,772 present, 3,375 expected, 0 confirmed no-trade minutes, 1,603 unresolved missing; window freshness true at `2026-12-03 15:29 IST`. The chunk did not pass the malformed/invalid-free confirmation guard, so no `minute_absences` were recorded.
- **Reconciliation evidence:** comparing stored minute bars against cached daily bars shows three sessions fail the guard: `2026-11-23` volume 38,125 vs 39,466 (−3.40%), `2026-11-26` 36,163 vs 36,715 (−1.50%), and `2026-11-27` low 177.25 vs daily 176.00 with volume 27,398 vs 28,814 (−4.91%). `2026-11-20`, `2026-11-25`, `2026-11-30`, `2026-12-01`, `2026-12-02` and `2026-12-03` (after the single-day refresh below) reconcile within tolerance.
- **Single-day refresh:** a follow-up read-only single-day `1min` diagnostic for `2026-12-03` returned 172 candles with 0 ignored and 0 storage-rejected; 7 of 172 OHLCV bars differed from the full-range response and the upsert restored the session to 30,083 minute shares vs 29,961 daily (+0.41%). Kotak's multi-day and single-day one-minute responses can therefore differ slightly for the same session.
- **Result:** `compared_symbols: 0`, no strategy comparison and no real-data strategy results; one daily-ranked rejection (`20MICRONS-EQ`, `Price above max 25.0`). No order was submitted and `LIVE_AUTO` was not enabled.
- **Cache after the attempt:** 4,120 candle rows = 2,348 daily across 40 symbols through `2026-12-03` plus 1,772 intraday rows for `20MICRONS-EQ` across 9 sessions (`2026-11-20`–`2026-12-03`); 12 `daily_absences`; 0 `minute_absences`; zero rows on or after `2026-12-04`. The real-data comparison remains unverified under the current conservative guard.

### Opening range and opening-window timestamps

`HistoricalCache.opening_range(candles, opening_minutes=15, trade_date=None)` computes the range from traded candles whose IST timestamps fall in `[09:15, 09:15 + opening_minutes)` on the session date (`trade_date` when supplied, otherwise the last candle's date). It no longer assumes the first 15 returned rows are the opening range. Sparse trade-minute data is supported, a window with no traded bars yields `None`, and `OpeningRangeStrategy` only emits a breakout when the latest completed candle is from the same session at or after the window end (09:30 IST for the default). `report_api` and the backtester apply this to cached intraday candles; daily bars are excluded by the timestamp window. The Strategy Intelligence API presents the opening range in rupees for the dashboard as `high_inr`, `low_inr`, `midpoint_inr`, `width_inr` with `minutes` and `bars`; strategies continue to receive paise internally.

## Minute reconciliation investigation (Phase B)

The strict `minute_day_reconciles()` guard remains unchanged: a day's summed traded-minute volume must be within ±1% of a positive cached daily volume, and minute high and low must match the daily bar exactly. No candle is fabricated and no tolerance or high/low check was weakened. `minute_day_reconciliation()` now returns the same boolean decision plus a redacted reason and minute/daily volume, difference, percentage, high and low values. `HistoricalJob` records unreconciled sessions in `minute_reconciliation_failures`, and the Historical Data panel lists each unresolved session, its unresolved minute count and the reason; confirmed no-trade minutes are still withheld for those sessions.

### Cached evidence (read-only, no new broker requests)

The local cache holds 1,772 intraday rows for `20MICRONS-EQ` across 9 sessions (`2026-11-20` to `2026-12-03`), 2,348 daily rows across 40 symbols, 12 `daily_absences`, 0 `minute_absences` and zero rows on or after `2026-12-04`. All 9 intraday sessions are sparse trade-minute data: 162–257 bars per session, first bar 09:15–09:17 IST and last bar 15:29 IST, gaps of up to 15 missing minutes between bars (16-minute intervals), 118–213 of 375 expected regular-session minutes absent, and no zero-volume bars. Six sessions reconcile within ±1% volume and exact high/low; three fail:

| Session | Minute bars | Minute volume | Daily volume | Volume delta | Other difference |
|---|---|---|---|---|---|
| `2026-11-23` | 217 | 38,125 | 39,466 | −1,341 (−3.398%) | low/high match |
| `2026-11-26` | 257 | 36,163 | 36,715 | −552 (−1.503%) | low/high match |
| `2026-11-27` | 164 | 27,398 | 28,814 | −1,416 (−4.914%) | minute low ₹177.25 vs daily low ₹176.00; high ₹180.00 matches |

Prior live diagnostics also found that a single-day `1min` response for `2026-12-03` (172 candles) differed in 7 of 172 OHLCV bars from the multi-day response for the same date; the single-day refresh reconciled at 30,083 vs 29,961 shares (+0.41%), while the multi-day chunk had failed/skipped and contributed to the strict `partial` result. This shows broker multi-day and single-day payloads can vary for the same session.

### Root cause assessment

The rejection is not caused by expecting a dense 375-minute candle series: the no-trade policy explicitly handles omitted minutes after day-level reconciliation. The strict guard is rejecting real aggregate inconsistencies between the broker's one-minute bars and its cached daily bar. The most supported explanation is that the one-minute series omits at least one trade reflected in the daily aggregate (including a trade at the daily low on `2026-11-27`), and/or the broker's multi-day one-minute aggregation differs from single-day data. The exact mechanism (broker aggregation convention, missing/late trade prints, session/auction treatment, or a multi-day response defect) cannot be established from cached evidence alone.

### Blocker and proposed fix

Raw multi-day and single-day broker payloads for the three failing sessions were not retained locally, and fresh comparison requires an operator-authorized signed-in Kotak session with historical-data permission and available rate-limit budget. Do not repeatedly retry throttled requests or scrape NSE. Until an authorized read-only diagnostic is available, the affected sessions remain unresolved and the batch remains `partial`; no no-trade minutes are confirmed or fabricated for them.

Proposed next step: after an operator signs in and any persisted cooldown expires, run a bounded read-only diagnostic for only the three failing sessions, requesting single-day `1min` bars and comparing redacted metadata/bar differences against the cached multi-day bars and daily bars (respecting `max_requests` and the holdout clamp). If single-day responses reconcile all three sessions, the proposed implementation is to request one-minute data in per-session chunks or refresh only failing sessions, updating the request budget and rate/cooldown accounting accordingly. If single-day responses still disagree, keep the strict guard, leave those sessions unresolved, and seek broker clarification or an explicit documented session/auction aggregation rule before changing validation. Do not loosen the volume tolerance or high/low exactness without operator approval.

### Current live verification boundary

Phase A is implemented and mock-tested; the existing live daily-only cache (40 symbols, 2,348 daily bars through `2026-12-03`) remains unchanged. No new live historical request or expanded-target (>40) live verification was performed in this update; the dashboard provides sign-in/permission instructions and reports paused/cooldown/auth reasons. Real-data full-mode completion and strategy comparison remain unverified under the strict reconciliation guard.


## Historical universe and amendment reserves

Intraday comparison uses the newest YYYY-MM-DD.json master in output/discovery dated no later than the day before replay. Without that snapshot, the job stops before retrieval. Daily-only diagnostics still use the latest master. Master size counts the full unfiltered snapshot. Eligibility and the selected sample are reported separately.

## PAPER observation recorder

Normalized candles are tapped at the signal feed and accepted quotes and execution results at the automated PAPER controller. The producer queues allowlisted records for a dedicated SQLite writer, which seals each worker run and retains sequence evidence for gap detection. Historical cache schema upgrades are transactional and independent of the recorder. [Recorder design and use](../guides/paper-market-recording.md)

## Offline historical dataset research

Local Parquet and CSV imports, isolated quality reports, and holdout-protected synthetic strategy replay are available. Real-data pilots require verified source rights and an approved local sample. [Dataset review and pilot instructions](../guides/historical-dataset-research.md)
