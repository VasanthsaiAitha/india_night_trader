# News live verification (Phase 6.1)

## Recovered observations

The disposable December 28, 2026 run at commit c4473e5 recorded one successful dashboard refresh (HTTP 200). The SQLite journal passed quick_check. It contains 245 articles from Economic Times (50), Mint (35), CNBC-TV18 (150) and RBI (10). Stored labels are 121 neutral, 95 positive, 26 negative and 3 mixed. The original watchlist analysis recorded 12 articles covering 10 of 14 symbols. The baseline stored zero duplicate flags, zero corrections and zero imports.

Source publication times span December 24 04:12:24 through December 28 16:01:10 UTC. All 245 observations have the same timestamp, 16:43:35.396258 UTC, equal to the refresh start. The run ended at 16:43:46.750848 UTC. No timestamps were inferred or clamped. The v1 refresh passed the run reference into every ingest, so within-run visibility was overstated by up to the run duration. Actual receipt times cannot be recovered from this evidence.

Saved research responses show 0 events at 16:00 UTC and 245 at 17:00 UTC. HDFCBANK shows 0 and 2 respectively. All returned rows satisfied both stored visibility timestamps. The interval between start and receipt and correction reconstruction require offline regression coverage.

Saved screenshots 01–07 cover before and after refresh, provider health, symbol summary, feed, and the high-impact and Kotak watchlist explanations. The browser logs show no uncaught page errors and record resource errors including repeated HTTP 503 responses from the dashboard report route. The API access log shows the successful refresh and detail reads.

Read-only checks against the isolated backend returned 403 without the dashboard header, 404 for an unknown event and 422 for a naive research timestamp. The isolated live-test status reported PAPER with writes disabled. The GET call paths use journal reads, and offline tests instrument the fetcher. The saved network evidence covers browser-to-backend calls. Provider-side silence cannot be established from browser logs alone. Trading module boundaries are verified by architecture tests. No broker operation was exercised.

## Provider use

Public feed availability establishes technical access. Economic Times limits individual use and restricts aggregation, redistribution and commercial use without consent. Mint limits RSS to individual newsreader use and its site terms separately address software development and archived or cached datasets. Confirm applicable permission before relying on these feeds for development, shared deployment or extended storage. CNBC-TV18's feed permissions and RBI reuse conditions were not independently established in this review. Original evidence is local and the database copy is Git-ignored.

- [Economic Times RSS terms](https://economictimes.indiatimes.com/rss_index.cms)
- [Mint RSS terms](https://www.livemint.com/object/6dfbaxsrsdkwk4rit9gk3m/rsshome.html)
- [Mint site terms](https://www.livemint.com/Object/E2pEUrWSb5ByMuUfCFHp3M/termsofuse.html)
