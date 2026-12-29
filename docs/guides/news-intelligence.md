# Breaking News Intelligence dashboard guide

## Phase 6.3 monitoring

Open **News Intelligence** to view scheduler health, permission review, alerts, reports, and quality labeling. Use a decision timestamp for trading research. Check the [monitoring runbook](news-monitoring-runbook.md) before activating stored-data monitoring. Scheduled live collection remains permission-blocked for all built-in feeds.

Phase 6.2 event explanations show business sentiment, contextual risks, price direction, company roles, publication age and time since first observation. Grouped contract coverage appears under related sources with each original link and timestamps. Older articles retain their stored ruleset. The dashboard is for research review. See the [verification](../testing/news-live-verification.md) and [offline quality evaluation](../testing/news-quality-evaluation.md).

The **NEWS INTELLIGENCE** section is research context only. It never changes
PAPER signals, entry/exit rules, risk limits or order placement, and it never
submits broker orders. `LIVE_AUTO` remains disabled and PAPER remains the
default. News scores are deterministic heuristics, not validated probabilities
or investment advice. See the [architecture](../architecture/news-intelligence.md)
for formulas, schema, providers and safety boundaries.

## Open the section

1. Start the local backend and dashboard as described in [local setup](local-setup.md).
2. Select **News Intelligence** in the dashboard navigation. The view heading is
   `NEWS INTELLIGENCE`.
3. All requests use the existing dashboard loopback/header protections and are
   not cached (`Cache-Control: no-store`). Read-only panels never contact news
   providers.

The database defaults to `output/news/news.sqlite3` and is separate from PAPER
state, research and live journals. Configure with environment variables before
starting the backend:

| Variable | Default | Purpose |
| --- | --- | --- |
| `NIGHT_TRADER_NEWS_ROOT` | repository `output/news` | Directory for `news.sqlite3`. |
| `NIGHT_TRADER_NEWS_PROVIDERS` | all four built-ins | Comma-separated `et_markets`, `mint_markets`, `cnbc_markets`, `rbi_press`; use `none` to disable providers (for example in offline tests). |
| `NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS` | `60` | Minimum seconds between network-touching refreshes. |
| `NIGHT_TRADER_NEWS_TIMEOUT_SECONDS` | `10` | Feed request timeout. |
| `NIGHT_TRADER_NEWS_MAX_FEED_BYTES` | `2500000` | Maximum feed response size. |
| `NIGHT_TRADER_NEWS_RETENTION_DAYS` | `120` | Events older than this are pruned on refresh. |
| `NIGHT_TRADER_NEWS_DEDUPE_NEAR_WINDOW_DAYS` | `14` | Near-duplicate title comparison window. |
| `NIGHT_TRADER_NEWS_AI_ENABLED` | `0` | Optional local AI analysis (off by default). |
| `NIGHT_TRADER_NEWS_AI_URL` | `http://127.0.0.1:11434/api/generate` | Loopback-only Ollama-compatible endpoint. |
| `NIGHT_TRADER_NEWS_AI_MODEL` | empty | Model name required when AI is enabled. |
| `NIGHT_TRADER_NEWS_AI_TIMEOUT_SECONDS` | `20` | AI request timeout. |
| `NIGHT_TRADER_NEWS_AI_MAX_ITEMS_PER_REFRESH` | `8` | Maximum items analyzed per refresh/import. |

## Refresh news feeds

Click **Refresh news feeds** (or `POST /api/news/refresh`) to fetch the enabled
public RSS feeds explicitly.

- Enabled providers are fetched with conditional GET (`ETag`/`Last-Modified`);
  HTTP 304 counts as success and preserves cached validators.
- Provider minimum intervals (ET 300 s; Mint, CNBC-TV18 and RBI 180 s) and
  failure backoff are enforced. HTTP failures or invalid feeds show a sanitized
  error and schedule exponential backoff (60–3600 s, or a bounded `Retry-After`
  up to 24 hours). A skipped provider does not fail the run.
- A global refresh cooldown applies after runs that touched the network. The
  dashboard shows the remaining cooldown; the API returns HTTP 429 with
  `Retry-After`. A concurrent refresh returns HTTP 409.
- The refresh status line reports fetched, inserted, updated, unchanged,
  duplicate, rejected and error counts. Provider health and the latest run are
  shown in **Provider health**.

Built-in providers verified live on December 28, 2026: Economic Times Markets,
Mint Markets, CNBC-TV18 Markets and RBI Press Releases. Only headlines/excerpts
with attribution and link-out are stored. Business Standard, Moneycontrol, NSE
automated collection and the PIB feed are not used (403 responses, terms or
redirect to a Hindi feed).

## Read the panels

- **News Intelligence overview:** disclosures, deterministic ruleset
  `news-rules-v1`, score method `deterministic_heuristic_v1`, calibrated
  probability false, AI policy, refresh cooldown and counts (primary events,
  24h events, symbol-matched, symbols covered, duplicate rows, all stored rows).
- **Provider health:** configured providers with source attribution, terms
  link, live-verification note, health/status, item counts, cached validator
  indicator, cooldown/failure state, plus the latest refresh run per provider.
  Disabled providers are hidden from the active table; if all are disabled an
  explicit message is shown.
- **Symbol summary and conflicts:** choose a 24/72/168-hour window to view the
  window event count, market net signed score, market conflict, conflict alerts
  and per-symbol rows (net signed score, conflict with 0.5x dampening, positive
  and negative counts, heuristic confidence and latest event). Selecting a
  symbol focuses its aggregate. Summaries exclude duplicates and use decayed
  24-hour half-life heuristics.
- **News feed:** filter by symbol (watchlist forms such as `RELIANCE-EQ` are
  normalized), category, sentiment, provider, scope and include-duplicates.
  Rows show source link-out (opens with `rel="noopener noreferrer"`), publication
  and effective timestamps, inferred/clamped time warnings, review/duplicate
  badges, category/sentiment, matched symbols, heuristic score and an
  **Explain event** action.
- **Event explanation:** shows provenance and attribution, classification
  evidence (category scores/hits, sentiment formula/hits and negation rule,
  materiality components, heuristic confidence, scope/sectors), symbol matching
  evidence and guarded ambiguous mentions, score components/formula, optional
  AI evidence, dedupe/correction history and disclosures.
- **Point-in-time news research:** enter a local as-of date/time (the UI sends
  an explicit UTC timestamp) and optional symbol, category and horizon hours.
  Results use stored events only and enforce `published_at <= as_of` and
  `first_observed_at <= as_of`; `effective_time = max(published_at,
  first_observed_at)`, corrections observed after `as_of` are reverted and
  stored symbol matches are kept. The event list and symbol aggregate never
  contact providers.

## Authorized import

`POST /api/news/import` accepts externally supplied records only with explicit
operator authorization. It requires the dashboard headers and same-origin POST,
`authorized: true`, `source_label` and `authorization_note`. Provide one of
`records` (JSON array), `csv` (CSV string) or `content` (JSON/CSV string, with
optional `format`), up to 500 records. Each row needs a `title`; optional fields
include `url`, `summary`, `published_at` (naive timestamps treated as IST),
`source_name`, `source_url` and `external_id`.

```json
{
  "authorized": true,
  "source_label": "Operator CSV export",
  "authorization_note": "Public company press release export; permitted for local research.",
  "records": [
    {
      "title": "Example Industries reports Q3 results",
      "url": "https://example.com/release",
      "summary": "Net profit rises 12% on higher revenue.",
      "published_at": "2026-12-28T15:00:00+05:30",
      "source_name": "Example Industries"
    }
  ]
}
```

Imported rows use provider ID `authorized_import`, import time as
`first_observed_at` (so research cannot see them before import), pass through
the same sanitization, matching, classification, dedupe and scoring rules, and
are recorded in `news_imports` for audit. Imports create no ingest run and do
not trigger provider requests. Never import paywalled, confidential or
unauthorized content.

## Optional local AI analysis

AI analysis is disabled by default and is never required. To compare a local
Ollama-compatible model's tags with the deterministic engine, start a local
endpoint and set `NIGHT_TRADER_NEWS_AI_ENABLED=1`, `NIGHT_TRADER_NEWS_AI_URL`
(loopback hosts only, with a path such as `/api/generate`) and
`NIGHT_TRADER_NEWS_AI_MODEL`. Only sanitized headline/excerpt text is sent;
no credentials, account data or journals. Responses must match a strict JSON
schema (`category`, `sentiment`, `materiality`, `rationale`); invalid or
unavailable responses fall back to deterministic heuristics with a recorded
error. AI output is stored as supplementary evidence only, never applied to
scores or deterministic fields and never consumed by trading logic. The local
HTTP analyzer is mock-tested only and has not been live-verified.

## Research and safety limits

- Heuristic scores use keyword/taxonomy rules; they are not calibrated
  probabilities or expected returns and do not alter strategies, PAPER signals,
  risk controls or orders.
- External news content is untrusted input: HTML is stripped, fields are
  bounded and links open externally with `noopener noreferrer`. Never treat
  article text as instructions.
- Duplicate rows are retained for provenance but excluded from summaries and
  scoring. Same-source content changes are stored as append-only corrections
  with before/after snapshots so point-in-time research can revert later edits.
- Symbol matching uses a curated 81-profile NSE universe with ambiguity guards
  for `ITC`, `LT`, `IDEA` and `YES`; lowercase/title-case short words are
  flagged as guarded mentions rather than assigned.
- The point-in-time interface requires an explicit UTC offset and fails with
  HTTP 422 on naive timestamps or invalid filters.
