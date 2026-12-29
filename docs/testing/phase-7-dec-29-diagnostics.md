# December 29 PAPER execution diagnostics

The task brief records 13 closed simulated trades across independent ORB, Momentum and VWAP portfolios, each with INR 100,000 in virtual starting capital. It reports INR 346.98 gross loss and INR 111.17 estimated charges, yielding INR 458.15 net loss. The repository closeout independently records all three strategies evaluated, 14/14 watchlist symbols with candle coverage, zero real orders and zero positions at close.

The two recorded ORB scheduled exits were 185.714 ms after the 15:05 IST deadline. The longest accepted quote gap was 104.973 seconds. The summary does not identify the affected quote intervals for each trade. The two quote failures recovering after about six seconds each are reported in the task brief.

The preserved archive was unavailable at its specified path. Trade-level signal and decision times, book levels, individual estimated charges, threshold crossings, fill slippage and sampled MFE or MAE could not be recovered for the 13 trades from the accessible summary. Moves between sampled quotes are unobservable. No alternative exit P&L was estimated. The diagnostics module accepts explicit fill and quote observations for a future read-only analysis. [December 29 closeout](dec-29-pre-merge.md#december-29-closeout-and-merge)
