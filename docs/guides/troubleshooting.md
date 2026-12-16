# Troubleshooting

| Symptom | Check and recovery |
|---|---|
| Dashboard has no paper report | Start a configured paper session or generate an offline replay report. Verify the proxy target and report path. A temporary report lock can return 503. |
| Paper watcher will not start | Save a paper configuration with today's India date and an upcoming or open window. Stop an existing watcher before editing its settings. |
| External paper feed disconnected or stale | Check Kotak session status, symbol mappings and quote times. Reauthenticate if needed. Preserve open simulated positions until valid quotes return. |
| Same-origin error at sign-in | Open the loopback dashboard through Vite's documented proxy. Preserve the original Host across the proxy. |
| TOTP rejected or trading session expired | Check device clock and enter a fresh code locally. Sync with the broker after reauthenticating. Never share a code in chat or logs. |
| Kotak sees IPv6 or a different IPv4 | Compare an IPv4-only lookup to the broker's session result. Use the verified IPv4 transport and correct whitelist. Create a fresh session after a network change. |
| Another local session owns the terminal | Disconnect the dashboard session or close the other terminal. Retry after the live journal's session lease is released. |
| Net positive but cash insufficient | Read cash, collateral, pay-ins, payouts, used margin and CNC margin separately. Compare with Cash Ledger in Kotak. Preserve the cash-only gate. |
| Order received, rejected, or request timed out | Check saved tag and broker ID using the order book, history and trade book. Keep the journal and do not resubmit an ambiguous order. |
| CNC shows −1 after a matched sale | Check the raw holding, product and fills. A delivery offset can persist until settlement. Refresh later and avoid another sell. |
| MIS alert, exit failure or missing sync | Inspect Kotak immediately, reconcile outstanding orders, close remaining exposure under operator control and verify the final position. See [MIS recovery](supervised-mis.md). |
| Preview locked or expired | Check the backend startup mode, current dashboard login and reviewed policy. Request a fresh preview. Check existing orders first if a confirmation timed out. |
| Holdings show T1 or zero sellable | Verify the actual demat credit and delivery authority with Kotak. Check sellable holdings after settlement and request separate authorization before a sell. |

See [market data](../architecture/market-data.md), [risk controls](../architecture/risk-management.md) and [manual recovery](../architecture/live-execution.md#emergency-stop-and-manual-recovery).
