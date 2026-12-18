# Architecture index

Start with the [system overview and API map](system-overview.md). See the [documentation index](../README.md) for operational guides, status and testing.

- [Decisions and history](decisions.md)
- [Broker session management](session-management.md)
- [Market data](market-data.md)
- [SQLite storage and journal](database-schema.md)
- [Risk and recovery](risk-management.md)
- [Supervised live execution runbook](live-execution.md)

- [Inventory and charges](accounting.md)
- [Intraday controls](../guides/supervised-mis.md)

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
