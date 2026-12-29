# SQLite storage

Phase 7 uses the existing PAPER checkpoint and research journal schema. The SFeed cache and shadow trade candles are in memory. Simulated fill and unresolved position persistence stay with the controller. [Execution reliability](execution-reliability.md)

## News schema v2

The isolated news database uses transactional additive initialization and migration. The schema version is recorded in `news_meta` and SQLite `user_version`. Version 2 adds provider permission audit records, singleton scheduler state with worker lease and heartbeat, scheduler settings and run history, dashboard alerts and preferences, saved reports, and independent quality labels. Version 1 event data is retained. The news database has its own lifecycle and path.

## Paper state

Each paper run owns a separate `state.sqlite3` under its output directory. Dashboard-managed runs use `output/dashboard/session-<revision>/`. A saved change creates a new revision. A configuration fingerprint prevents an incompatible config from reusing an existing run's state.

| Table | Contents and key |
|---|---|
| `state` | Singleton JSON row with configuration hash, cash, positions, quote history and session/risk counters. |
| `snapshots` | Snapshot ID primary key and payload digest. |
| `events` | Incrementing ID, timestamp, event kind, symbol and detail. |
| `fills` | Incrementing ID, timestamp, symbol, side, quantity, price, fee, P&L and reason. All fills are simulated. |
| `equity` | Timestamp primary key with equity value. |

`output/dashboard/settings.sqlite3` uses the shared journal schema and stores the browser paper setup as a JSON settings entry with its revision number. Paper engine state and paper settings stay in separate databases.

## Strategy research journal

`output/research/research.sqlite3` is separate from paper state, dashboard settings and the live journal. It stores simulated PAPER strategy evidence only — no broker credentials, tokens or real order identifiers. `ResearchJournal.record_report()` is called by the strategy controller after each report snapshot; identical report payloads are deduped, distinct sessions are preserved, and prior trades/fills are never duplicated. Morning report export metadata is recorded on export and survives restart. Tables are `research_sessions`, `research_reports_seen`, `research_portfolios`, `research_trades`, `research_fills`, `research_signals`, `research_rejections`, `research_equity`, `research_market_data` and `morning_report_exports`. Report files are written to non-overwriting directories under `output/research/reports/<session_id>/`. See [strategy research](strategy-research.md) for columns, dedupe keys, classification and export layout.

## News intelligence journal

`output/news/news.sqlite3` (override with `NIGHT_TRADER_NEWS_ROOT`) is separate from paper state, dashboard settings, research and the live journal. All timestamps are UTC ISO-8601 strings; schema version 1 is recorded in `news_meta`. Tables are `news_events`, `news_symbol_matches`, `news_corrections`, `news_providers`, `news_ingest_runs` and `news_imports`. `news_events` preserves `published_at`, `published_at_raw`, `published_at_inferred`, `published_at_clamped` and `first_observed_at` per item; duplicate rows are retained with `is_duplicate`/`duplicate_of` for provenance and excluded from defaults and aggregates; content changes append before/after snapshots to `news_corrections` so point-in-time research can revert corrections observed after `as_of`; `news_providers` tracks validators, cooldowns and failures; `news_imports` audits explicit authorized imports. See [news intelligence](news-intelligence.md#storage) for columns and semantics.

## Live journal

`output/live-test/journal.sqlite3` is separate from paper state. Keep the original journal and any SQLite-aware local backups. The session lock uses another SQLite file and does not contain Kotak credentials.

| Table | Contents and constraints |
|---|---|
| `settings` | JSON values by key. Includes account hash, instrument and baseline budget binding, date-keyed allocation, halt latch, funds, holdings, positions and sanitized Kotak session health. |
| `orders` | Local order key primary key, unique correlation tag, product CNC or MIS, unique CNC side per journal, unique MIS side per India trading date and unique broker ID when known. Includes current `limit_price`, immutable `original_limit_price`, submission and trading dates, state, broker state, cancellation intent and optional MIS `entry_order_key`. |
| `fills` | Composite key `(order_key, fill_id)`. Includes executed quantity, execution price, timestamp and optional charges. Linked to an order. |
| `actions` | Composite key `(order_key, action)`. Includes submission timestamp, action state and requested modification price. Linked to an order. |
| `order_events` | Append-only sync/broker change evidence keyed by autoincrement `event_id` with unique deterministic `dedupe_key`. Stores order key, kind, source, original/current price, broker state and timestamp, reported/executed quantity, optional normalized history JSON and recorded timestamp. Kinds: `EXTERNAL_MODIFY`, `EXTERNAL_CANCEL`, `EXTERNAL_REJECT`, `PARTIAL_FILL`, `LOCAL_MODIFY_CONFIRMED`. Linked to an order. |

Live prices and charges use decimal text. Complete actual charges are not available from the documented trade book. Estimated and actual amounts are distinct. The journal stores broker identifiers locally. Do not publish the database, raw account snapshots, IP addresses, credentials or account identifiers. See [order lifecycle and change evidence](live-execution.md).

The first writable journal connection transactionally migrates legacy orders as CNC, preserving fills, actions and settings. Schema migration adds `original_limit_price` (backfilled from `limit_price`), creates `order_events`, and links a legacy same-day MIS sell to a matching buy only when exactly one buy exists. Read-only views support the original schema, returning empty events and `original_limit_price = limit_price`. Back up before upgrading and close older processes. Settings also retain separate MIS positions, their refresh timestamp and optional CNC statement evidence. Dashboard challenges live only in backend memory.

Statement evidence is stored under `cnc_statement_reconciliation` or `mis_statement_reconciliation:<India date>` in settings. Matched charges are written to the corresponding fills in the same transaction.

## MIS entry limits and duplicate orders

MIS exits use entry_order_key, a self-reference to the covered entry, with a unique index for at most one exit intent per entry. Migration links old same-day and same-symbol pairs before dropping the former day-and-side index. The durable order tag and broker order ID remain unique. CNC restrictions are unchanged.

## Market data cache

`output/market-data/historical_cache.sqlite3` stores historical candles separately from paper state and the live journal. Daily timestamps are midnight UTC; intraday bars retain their UTC timestamps.

| Table | Contents and constraints |
|---|---|
| `candles` | Primary key `(symbol, token, trade_timestamp)`. Integer paise OHLCV, derived trade date, source marker and fetch time. Validated source rows only. |
| `coverage` | Primary key `(symbol, token)`. First/last stored date, distinct trading days, expected trading days and raw completeness. |
| `update_log` | Append-only source update attempts with symbol/token, range, requested/fetched/stored counts and errors. |
| `daily_absences` | Primary key `(symbol, token, trade_date, source)`. Trading dates omitted by a structurally valid successful daily response, with confirmation time. Metadata only; never a fabricated candle. A later stored daily candle from the same source deletes the matching absence. |
| `minute_absences` | Primary key `(symbol, token, trade_timestamp, source)`, with `trade_date` indexed for range queries. Regular-session (09:15–15:29 IST) one-minute timestamps on NSE trading days that a broker-confirmed no-trade session omitted, with confirmation time. Metadata only; never a fabricated candle. A later stored candle with the same timestamp and source deletes the matching absence. |

Coverage and ranking completeness remain based on actual returned candles rather than treating absences as filled observations; confirmed no-trade minutes are used only to judge whether a one-minute session is complete for strategy comparison. See [market data](market-data.md#daily-absences) and [no-trade minutes](market-data.md#no-trade-minutes-full-mode) for how the historical pilot applies these records.

## External MIS exit reconciliation

An imported external MIS exit uses a reserved local tag prefix, a unique broker order ID and the existing entry_order_key association. The sell and its broker fill are recorded in one transaction. A conflicting or already matched exit is not imported again.

## Automated PAPER recovery database

The strategy controller stores a single versioned checkpoint transaction in `strategy-checkpoint.sqlite3` inside the session output directory. The independent `strategy-owner.sqlite3` lease prevents more than one controller operating the directory. The existing research and supervised journal schemas remain separate. See [checkpoint recovery](paper-checkpoint.md).

### Planned PAPER risk evidence

The research writer migrates older `research_trades` tables by adding nullable `planned_risk_paise`. It stores the original fee-inclusive position risk recorded by the PAPER entry check. Older records remain readable with unavailable risk evidence. Trade identity and fill deduplication stay unchanged. Open and closed risk evidence is optional in the version-one PAPER checkpoint so earlier checkpoints remain readable.

At PAPER startup, the controller initializes the configured research journal before launching the worker. The first status request can read an empty initialized journal while the first report is pending. Initialization errors still reach the existing health counters.
