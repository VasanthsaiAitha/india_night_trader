# Dashboard guide

**Session report** shows paper cash and equity metrics, simulated fills, open positions, report status and recent blocked or interrupted feed events. It retains the last report during a temporary refresh failure. Switch to **Paper Session Setup** to enter the India date and ordered times, starting virtual balance, risk settings and watchlist. Save to the backend or export a JSON config.

Select **Synthetic test** for local generated quotes or **External quotes** for Kotak NSE cash depth. Sign in to Kotak for external quotes. Use **Start Paper Session**, **Pause New Entries**, **Resume New Entries** and **Stop Session**. Paused entries do not prevent paper exits. The backend owns the worker. Closing the tab or browser leaves it running if the host stays awake.

**Live Execution Test** shows the Kotak connection and optional expiry, last successful broker request, available funds, today's allocation, reserved and deployed capital, and remaining allocation. It also shows test orders, confirmed fills, holdings and positions. Use **Refresh broker data** to read the broker without submitting orders. Enter a positive INR allocation or choose a preset such as ₹100, ₹200, ₹500, ₹1,000, ₹5,000 or ₹10,000. A preset is accepted only if verified funding and committed capital permit it. An emergency stop and the cancellation flag affect local controls. Real actions require a separately armed backend and an exact one-use review.

## Supervised order workflow

Close the previous terminal owner before signing into the dashboard. Start the local launcher in supervised mode only for a reviewed session. Sign in once, refresh broker data, and save the daily allocation. The backend refreshes order and trade books, holdings and positions approximately every 20 seconds. Use manual refresh for funds. The journal display polls locally every three seconds.

Choose CNC or MIS and Buy, Sell, Modify or Cancel. Select the existing order for changes. Review the exact instrument, side, one-share quantity, limit, quote, estimated fees and margin where applicable. Type the displayed phrase and confirm within 45 seconds. Discarding a review leaves it unused until replacement or expiry. A timeout requires reconciliation before further action. Check broker status, action history and matching fills. A cancellation flag alone only records local intent.

Disconnect releases the local session and affects external quotes. A restart requires a new sign-in. See [MIS supervision](supervised-mis.md), [charges](../architecture/accounting.md) and [recovery](../architecture/live-execution.md).

Use **Get fresh quote** to read the configured instrument before choosing a limit. Check the quote timestamp. The backend rejects stale depth and the wrong reviewed trading date. The buy preview includes required margin, estimated charges and estimated total cost. After both fills, open **Statement reconciliation**, select CNC or the MIS trading date, enter the matching fill IDs, attributable charges and signed ledger cash flow, then save. Leave amounts pending if either statement is missing. The dashboard shows reconciled MIS results by trading date.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](../architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.
