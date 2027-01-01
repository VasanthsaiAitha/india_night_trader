# Architecture index

- [Intelligent Dynamic Stock Selection (Shadow)](dynamic-selection.md)
- [PAPER Entry Validation Shadow](entry-validation-shadow.md)

- [PAPER execution reliability](execution-reliability.md)

Start with the [system overview and API map](system-overview.md). See the [documentation index](../README.md) for operational guides, status and testing.

- [Decisions and history](decisions.md)
- [Broker session management](session-management.md)
- [Market data](market-data.md)
- [SQLite storage and journal](database-schema.md)
- [Risk and recovery](risk-management.md)
- [Supervised live execution runbook](live-execution.md)

- [Inventory and charges](accounting.md)
- [Strategy research platform](strategy-research.md)
- [Breaking news intelligence](news-intelligence.md)
- [Intraday controls](../guides/supervised-mis.md)

### December 28, 2026 · Breaking News Intelligence (Phase 6)

A separate `backend/news` package and `output/news/news.sqlite3` journal provide research-only breaking news intelligence: four verified free RSS providers with conditional GET and backoff, bounded untrusted-content ingestion, duplicate/correction provenance, curated NSE symbol matching with ambiguity guards, deterministic explainable classification and heuristic scoring (no calibrated probabilities), optional loopback-only AI assessment disabled by default, authenticated `/api/news/*` routes, look-ahead-safe point-in-time research, and the `NEWS INTELLIGENCE` dashboard section. News code imports no trading or HTTP layers and trading packages never import news; scores never affect PAPER signals or orders. See [news intelligence](news-intelligence.md) and the [user guide](../guides/news-intelligence.md).

### December 24, 2026 · Strategy research platform (Phase 5)

`evaluation_mode` selects legacy `shared` PAPER books (default) or isolated per-strategy `independent` portfolios with separate cash, positions, limits and counters. A single market-data fetch and immutable quote snapshot are shared by all books; no broker code is imported and no account is pooled. Decimal analytics over integer paise, SQLite `research.sqlite3` persistence with dedupe/classification, 15-section non-overwriting morning reports and `/api/strategy-research/*` are implemented and offline-tested. The eight-panel `STRATEGY RESEARCH` dashboard section reuses existing components and is verified with mocked-API Playwright tests; real-backend offline browser flows (recorded sessions, exports, setup inputs and process-restart recovery), nine synthetic full-day market regimes, one-hour and 6 h 15 min synthetic wall-clock soaks and a combined synthetic fault campaign also pass. Live-market independent verification, measured broker pacing and statement-backed charges remain pending. See [strategy research](strategy-research.md) and the [user guide](../guides/strategy-research.md).

### December 24, 2026 · Prospective live PAPER strategy validation

`strategy.signal_mode` now separates historical cached replay (default) from explicit live read-only PAPER validation (`live`). `live_market_data.py` provides read-only consumer-key 1-minute bars and quotes with pacing/cooldown and no sign-in, order endpoints or cache writes. The controller, report and `/api/session` expose live data/quote sources, per-symbol provenance and per-strategy `signal`/`actionable_signal`/`entry`/`exit` verification; the dashboard adds live setup controls and verification views. The live run record, observed fills, unverified legs and historical replay blockers are documented in [strategy validation](../testing/strategy-validation.md). No real orders; LIVE_AUTO disabled; PAPER default.

### December 21, 2026 · Reconciliation, capital, coverage and minute diagnostics

- External order changes are now detected during broker sync and stored as append-only, deduped `order_events` alongside an immutable original limit price; local and external actions stay distinct, and missing history is recorded as unavailable rather than invented. See [live execution](live-execution.md#external-order-change-reconciliation) and [database schema](database-schema.md).
- `Journal.capital()` uses FIFO open lots and reflects realized P&L in reusable capital while reporting estimated and actual charges separately. Dec 21 journal verification gives reusable/remaining ₹99.96 on the ₹100 allocation after the −₹0.04 gross loss, estimated charges ₹0.01, actual/net pending, cumulative daily spending ₹18.53 and MIS entries 1/1; closing does not reset the daily entry limit. See [accounting](accounting.md#reusable-capital-realized-pnl-and-estimated-versus-actual-charges) and [risk management](risk-management.md#reusable-capital-realized-pnl-and-daily-counters).
- Historical Phase A adds a configurable target up to 200 stocks, cached-evidence prioritization with recorded pre-fetch rejections, validated cache reuse, missing-span resume, request caps, cooldown/auth pauses and dashboard/API controls. Phase B keeps the strict minute/daily reconciliation guard, adds redacted session diagnostics, and documents the 3/9 failing cached sessions and multi-day vs single-day payload blocker. See [market data](market-data.md).
- Verification: 296 backend tests OK, dashboard TypeScript/Vite production build passed, 16 Playwright tests passed. New live broker writes and new live historical requests were not performed; existing Dec 21 journal and cached historical evidence were read only, PAPER remains default and LIVE_AUTO disabled.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](../architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

## Dashboard MIS session date

The [live execution design](live-execution.md) records how the dashboard derives and binds the MIS session date.

## Supervised MIS sell reliability

The live execution design describes the placement checks for dashboard MIS exits.

## MIS entry limits and duplicate orders

The live execution design and database schema document the separate MIS trade limit and per-entry exit association.

## External MIS exit reconciliation

The live execution design and database schema describe broker-verified external MIS exit recovery.

## Post-trade cash verification

The risk-management document records which evidence can establish post-trade cash.


## Historical universe and amendment reserves

See market data for the dated instrument universe used by historical replay.


## Dashboard MIS buy confirmation

See live execution for the dashboard MIS confirmation order and broker IP check.


## Automated PAPER strategy session

The strategy integration guide records the PAPER controller, data boundary and reporting design.
- [Modular monolith refactor](modular-monolith.md)
- [Directory and file migration report](modular-monolith-migration.md)

- [Automated PAPER checkpoint and recovery](paper-checkpoint.md)
