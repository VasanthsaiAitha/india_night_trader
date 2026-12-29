# News live verification (Phase 6.1)

## Recovered observations

The disposable December 28, 2026 run at commit c4473e5 recorded one successful dashboard refresh (HTTP 200). The SQLite journal passed quick_check. It contains 245 articles from Economic Times (50), Mint (35), CNBC-TV18 (150) and RBI (10). Stored labels are 121 neutral, 95 positive, 26 negative and 3 mixed. The original watchlist analysis recorded 12 articles covering 10 of 14 symbols. The baseline stored zero duplicate flags, zero corrections and zero imports.

Source publication times span December 24 04:12:24 through December 28 16:01:10 UTC. All 245 observations have the same timestamp, 16:43:35.396258 UTC, equal to the refresh start. The run ended at 16:43:46.750848 UTC. No timestamps were inferred or clamped. Re-parsing all 245 saved publication strings produced the stored UTC values. Independent SQL over the saved matches reproduced 12 watchlist events and 10 distinct watchlist symbols. The v1 refresh passed the run reference into every ingest, so within-run visibility was overstated by up to the run duration. Actual receipt times cannot be recovered from this evidence.

Saved research responses show 0 events at 16:00 UTC and 245 at 17:00 UTC. HDFCBANK shows 0 and 2 respectively. All returned rows satisfied both stored visibility timestamps. Running the revised research reader on a disposable copy yielded 0 articles at 16:43:35.396258 and 16:43:40 UTC, then 245 at the recorded 16:43:46.750848 UTC completion. Mocked transport and correction regressions cover the new timestamp path.

Saved screenshots 01–07 cover before and after refresh, provider health, symbol summary, feed, and the high-impact and Kotak watchlist explanations. The browser logs show no uncaught page errors and record resource errors including repeated HTTP 503 responses from the dashboard report route. The API access log shows the successful refresh and detail reads.

Read-only checks against the isolated backend returned 403 without the dashboard header, 404 for an unknown event and 422 for a naive research timestamp. The isolated live-test status reported PAPER with writes disabled. The GET call paths use journal reads, and offline tests instrument the fetcher. The saved network evidence covers browser-to-backend calls. Provider-side silence cannot be established from browser logs alone. Trading module boundaries are verified by architecture tests. No broker operation was exercised.

## Provider use

Public feed availability establishes technical access. Economic Times limits individual use and restricts aggregation, redistribution and commercial use without consent. Mint limits RSS to individual newsreader use and its site terms separately address software development and archived or cached datasets. Confirm applicable permission before relying on these feeds for development, shared deployment or extended storage. CNBC-TV18's specific RSS permissions remain unresolved. RBI allows accurate, attributed reproduction of its own material and excludes third-party material. The applicability of RBI's unmodified reproduction condition to transformed excerpts remains open. Original evidence is local and the database copy is Git-ignored.

- [Economic Times RSS terms](https://economictimes.indiatimes.com/rss_index.cms)
- [Mint RSS terms](https://www.livemint.com/object/6dfbaxsrsdkwk4rit9gk3m/rsshome.html)
- [Mint site terms](https://www.livemint.com/Object/E2pEUrWSb5ByMuUfCFHp3M/termsofuse.html)
- [RBI website copyright policy](https://rbi.org.in/scripts/Disclaimer.aspx)

Two additional read-only screenshots captured the HDFCBANK research results before and after observation. They are stored locally as `research-before.png` and `research-after.png` under `output/news/verification`. The SQLite hash matched the disposable copy. Subsequent HTTP read checks appended normal access log entries. The original log prefix and saved artifacts are retained locally. The two temporary listeners and the API's verified Python launcher were stopped after checking ports, command lines and parent IDs. Both protected worktrees kept their recorded branch and HEAD and had clean Git status at the end of verification.

## Independent implementation review

| Severity | Finding | Disposition |
| --- | --- | --- |
| High | The original first-observation timestamp used the refresh start for every provider. | Receipt captured after body reads. Legacy research uses recorded completion as a conservative boundary during the original run. |
| High | Broad keyword polarity conflated price action with company fundamentals and missed cybersecurity risks. | Versioned business rules and separate price and risk evidence. Sparse, thematic and indirect evidence still needs review. |
| High | Terms for source aggregation, developer evaluation and redistribution vary. | Terms reviewed for ET, Mint and RBI. Authorization beyond individual use and CNBC-TV18 terms remain unresolved. |
| Medium | Short parent brand phrases, provider disclosures and transaction counterparties inherited issuer attribution. | Narrower matching and persisted contextual roles. Parent-only, counterparty, uncertain and sector exposure matches are excluded from per-symbol score contributions. |
| Medium | Title or URL similarity missed reworded contract announcements between providers. | Cross-provider contract grouping and bidirectional source detail. Other event identity schemas and ambiguous canonical corrections remain open. |
| Medium | Multi-worker refresh locking is process-local. Historical retention and bounded candidate searches limit reconstruction and grouping. | The current operating target remains a single local app process. Existing bounded inputs, cooldown, retention and per-run journaling remain in place. |
| Medium | Most journal readers use the normal SQLite connection, which can initialize schema or issue connection PRAGMAs. | GETs do not call the provider fetcher or write article data. Filesystem-level immutability for ordinary API reads remains open. |
| Low | The dashboard authorization gate relies on loopback, a required dashboard header and request-origin checks for writes. | This is a local-origin boundary. Public deployment would require a different trust model and authentication design. |
| Low | The parser limits body size and item count, rejects XML declarations for DTDs/entities and strips HTML. The AI integration sends bounded sanitized excerpts to loopback when enabled. | Existing safeguards remain in place. The local model and provider behavior under unusual conditions have only offline coverage. |

Review of module dependencies found no trading path that consumes news. SQLite provider rows, article revisions, source provenance and role/classification JSON remain isolated in the news journal. Appending company and event evidence required no existing schema migration.
