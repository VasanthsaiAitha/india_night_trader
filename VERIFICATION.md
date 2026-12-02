# Verification — December 2, 2026

- Python 3.12.16: 20 unit/integration tests passed using `python3 -m unittest discover -s tests -v`.
- Synthetic replay: 9 input snapshots, 5 simulated fills, 0 remaining positions; closed-position cash and realized-P&L reconciliation passed.
- Covered restart deduplication, transaction rollback and retry, quote freshness/order, partial fills, gap losses, entry limits, pause behavior, and the file-watching command.
- HTML report JavaScript parsed and executed against a lightweight DOM test harness. Trade rows, Philadelphia/India timezone conversions, event filtering and SVG generation passed.
- Visual layout was not tested in a real browser: the environment has no working Chromium executable.
- No broker account, credentials, market-data service, live orders or persistent overnight deployment were used.
- Fees and slippage are illustrative, not a verified Kotak fee schedule. Synthetic results do not validate a strategy.
