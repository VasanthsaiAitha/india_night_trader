# Risk management

## Paper controls

The paper engine checks the configured session, complete watchlist, valid prices and size, spread and freshness. Replayed IDs and stale or repeated quote times cannot make new fills. Cash, max position, planned entry risk, daily loss and entry counts limit buys. Stops, targets and scheduled exits use available bid depth and modeled costs. Quotes may gap past stops. A missing or unusable quote leaves the position open and visible.

Pause blocks new paper entries and keeps evaluating exits. Stop ends the watcher and saves the report. Session completion requires reaching the configured close with recent complete quote coverage. Earlier interruptions remain visible in events. Use separate output state for independent experiments.

## Supervised real controls

Orders require the configured NSE EQ instrument, one share, CNC delivery, a validated tick and price band, a reviewed weekday window, a whitelisted IPv4 session, operator reviews, explicit arming, and a one-time terminal challenge. Buy and sell confirmations are separate. The module checks cash and margin, rejects an outstanding or ambiguous order, and verifies a prior buy and settled sellable inventory before selling.

### Margin, cash and daily allocation

1. The CNC margin preview must return OK status/code, RMS validation and zero shortfall. The broker's cash figure must cover required order margin plus charge reserve.
2. For buys, use the larger of reported cash and qualifying broker pay-ins after any negative cash balance. Count the pay-in only when payout and used-margin fields are present. Deduct reported payouts and used margin and cap the result by Net and CNC preview cash. Do not add pay-in to reported cash or count collateral as cash.
3. Require enough verified cash for the greater of the one-share limit or required margin, plus reserve. Enforce the limit and the remaining India-date budget. The dashboard validates the unused part of a new allocation against fresh cash and accounts for already committed capital. Pending buys reserve capital. A verified fill deploys its cost. A reconciled sell releases the position cost.

Kotak's pay-in behavior was observed in production. The conservative calculation is app policy. The broker's SDK issue does not establish a universal ledger formula. Reconcile unexplained balances using the broker's Cash Ledger and support. [Kotak Limits API](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/portfolio-and-funds-apis/limits.md) · [Kotak SDK issue 51](https://github.com/Kotak-Neo/kotak-neo-python/issues/51)

### Emergency stop

The dashboard or terminal latches the local stop. It blocks new placement and modification. A request already sent can still fill. Use broker records to identify pending orders and actual exposure. A browser cancellation flag is local only. Verify the broker's result and any fill before recovery. See [live execution](live-execution.md).
