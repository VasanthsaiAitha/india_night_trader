# Standalone PAPER monitor

Set NIGHT_TRADER_STANDALONE_DIR in the dashboard server process to the selected standalone session output or an approved local archive copy. Optionally set NIGHT_TRADER_STANDALONE_METADATA to its operator-supplied metadata JSON path. Open /standalone-paper in the dashboard. It polls one GET endpoint every 15 seconds. It never constructs a broker client, opens SQLite, submits controls or starts a worker.

The view reads atomic reports plus the latest complete heartbeat and displays session state, branch/commit when available, account-level PAPER results, positions, completed trades, fees, feed health and process samples. A running heartbeat older than 45 seconds or from the future is flagged stale. An unavailable endpoint marks retained values stale. Clock offset is explicitly unmeasured. Offline archive projection returned all three books and the completed session at the expected commit. The Playwright fixture checks stale status and the exclusive GET request. The December 30 worker did not run this integration live.

To supply an optional offset reading, run scripts/utilities/check-paper-clock.ps1 before the session and save its JSON as clock-health.json in the active output directory. The monitor shows the measured instant and Windows Time state. Without a file, the offset remains unmeasured. Leave archived sessions untouched.
