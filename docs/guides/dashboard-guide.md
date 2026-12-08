# Dashboard guide

**Session report** shows paper cash and equity metrics, simulated fills, open positions, report status and recent blocked or interrupted feed events. It retains the last report during a temporary refresh failure. Switch to **Paper Session Setup** to enter the India date and ordered times, starting virtual balance, risk settings and watchlist. Save to the backend or export a JSON config.

Select **Synthetic test** for local generated quotes or **External quotes** for Kotak NSE cash depth. Sign in to Kotak for external quotes. Use **Start Paper Session**, **Pause New Entries**, **Resume New Entries** and **Stop Session**. Paused entries do not prevent paper exits. The backend owns the worker. Closing the tab or browser leaves it running if the host stays awake.

**Live Execution Test** shows the Kotak connection and optional expiry, last successful broker request, available funds, today's allocation, reserved and deployed capital, and remaining allocation. It also shows test orders, confirmed fills, holdings and positions. Use **Refresh broker data** to read the broker without submitting orders. Enter a positive INR allocation or choose a preset such as ₹100, ₹200, ₹500, ₹1,000, ₹5,000 or ₹10,000. A preset is accepted only if verified funding and committed capital permit it. An emergency stop and the cancellation flag affect local controls. The dashboard cannot send a real order.

Before the separately authorized sell, use **Disconnect Kotak** to release the dashboard's broker session. Use the [terminal runbook](../architecture/live-execution.md). Disconnecting Kotak affects external quotes. A full backend restart stops the worker and requires a fresh sign-in. Local settings, report files and journals remain.
