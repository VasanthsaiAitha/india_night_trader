# Full-day prospective PAPER session

Double-click `start-paper-full-day.cmd` before 09:15 IST on December 28, 2026. Start by 09:10 to allow time for the same-day Kotak NSE equity master lookup. Leave the console open until the controller writes its final report at 15:30 IST.

The launcher validates `config.paper-full-day.json` and all 14 watchlist symbols using the session-day master. For offline validation, run `start-paper-full-day.cmd --validate-only`. Offline validation checks a dated local master. The live launcher uses the existing consumer-key-only workflow for the master, intraday bars and quotes.

ORB, Momentum and VWAP share one ₹1,00,000 simulated cash book. The existing ₹25,000 position cap, ₹1,000 risk per entry, ₹2,000 daily loss cap, five-entry limit and two concurrent positions still apply. New entries stop at 14:30 IST. The controller attempts to close PAPER positions with fresh quotes at the 15:05 IST exit cutoff, then monitors the watchlist through 15:30 IST. If fresh exit data is unavailable and positions remain, the final report is incomplete.

The launcher creates `output/paper-full-day-2026-12-28/` on successful launch. Check `session.log` for the process ID, config, accepted market-data timestamps and observed request spacing against the 6.5-second target. The controller writes `report.json` and `report.html` with strategy signals, rejections, simulated fills, exits, charges and session outcome. An existing output directory blocks a restart and preserves that attempt's evidence.

PAPER is the only execution mode in this workflow. LIVE_AUTO stays disabled. The controller takes no real orders and opens no historical candle or holdout cache.
