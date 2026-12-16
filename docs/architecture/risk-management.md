# Risk management

## Paper controls

The paper engine checks the configured session, complete watchlist, valid prices and size, spread and freshness. Replayed IDs and stale or repeated quote times cannot make new fills. Cash, max position, planned entry risk, daily loss and entry counts limit buys. Stops, targets and scheduled exits use available bid depth and modeled costs. Quotes may gap past stops. A missing or unusable quote leaves the position open and visible.

Pause blocks new paper entries and keeps evaluating exits. Stop ends the watcher and saves the report. Session completion requires reaching the configured close with recent complete quote coverage. Earlier interruptions remain visible in events. Use separate output state for independent experiments.

## Supervised real controls

Orders require the configured NSE EQ instrument, one share, CNC delivery or supervised MIS, a validated tick and price band, a reviewed weekday window, a whitelisted IPv4 session, operator reviews, explicit arming, and a one-time dashboard or terminal challenge. Buy and sell confirmations are separate. The module checks cash and margin, rejects an outstanding or ambiguous order, and verifies a prior buy and settled sellable CNC inventory or the corresponding same-day MIS long before selling.

### Margin, cash and daily allocation

1. The product-specific margin preview must return OK status/code, RMS validation and zero shortfall. The broker's cash figure must cover required order margin plus charge reserve.
2. Verified cash uses reported cash (NotionalCash), optionally raised by a confirmed pay-in when pay-out and used-margin fields are present. Count the pay-in only when both payout and used-margin are present. Deduct reported payouts and used margin. Cap the result by Net and the broker's order-affordability cash (avlCash).

   CollateralValue is treated as effective available cash only when all of the following hold:
     * NotionalCash is zero (no separate cash to use),
     * an operator-verified Neo withdrawable balance matches CollateralValue exactly,
     * margin_used is zero (no shares pledged as collateral).
   Genuine pledged-share collateral (margin_used > 0) is never counted as cash.

   Net is the primary available margin/buying-power variable for budget caps and display, but it is not a substitute for verified cash in funding checks.
3. Require enough verified cash for the greater of the one-share limit or required margin, plus reserve. Enforce the limit and the remaining India-date budget. The dashboard validates the unused part of a new allocation against fresh cash and accounts for already committed capital. Pending buys reserve capital. A verified fill deploys its cost. A reconciled sell releases the position cost.

Kotak's pay-in behavior was observed in production. The conservative calculation is app policy. The broker's SDK issue does not establish a universal ledger formula. Reconcile unexplained balances using the broker's Cash Ledger and support. [Kotak Limits API](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/portfolio-and-funds-apis/limits.md) · [Kotak SDK issue 51](https://github.com/Kotak-Neo/kotak-neo-python/issues/51)

### Emergency stop

The dashboard or terminal latches the local stop. It blocks new placement and modification. A request already sent can still fill. Use broker records to identify pending orders and actual exposure. A browser cancellation flag is local only. Verify the broker's result and any fill before recovery. See [live execution](live-execution.md).

See [intraday cutoff and failed exit procedures](../guides/supervised-mis.md). Emergency stop also blocks in-app exit placement. Use direct broker recovery for any residual exposure.


See the [December 10 MIS readiness report](../MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.
