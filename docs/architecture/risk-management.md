# Risk management

## Paper controls

The paper engine checks the configured session, complete watchlist, valid prices and size, spread and freshness. Replayed IDs and stale or repeated quote times cannot make new fills. Cash, max position, planned entry risk, daily loss and entry counts limit buys. Stops, targets and scheduled exits use available bid depth and modeled costs. Quotes may gap past stops. A missing or unusable quote leaves the position open and visible.

Pause blocks new paper entries and keeps evaluating exits. Stop ends the watcher and saves the report. Session completion requires reaching the configured close with recent complete quote coverage. Earlier interruptions remain visible in events. Use separate output state for independent experiments.

## Supervised real controls

Orders require the configured NSE EQ instrument, one share, CNC delivery or supervised MIS, a validated tick and price band, a reviewed weekday window, a whitelisted IPv4 session, operator reviews, explicit arming, and a one-time dashboard or terminal challenge. Buy and sell confirmations are separate. The module checks cash and margin, rejects an outstanding or ambiguous order, and verifies a prior buy and settled sellable CNC inventory or the corresponding same-day MIS long before selling.

### Margin, cash and daily allocation

1. The product-specific margin preview must return OK status/code, RMS validation and zero shortfall. The broker's cash figure must cover required order margin plus charge reserve.
2. Verified cash uses reported cash (NotionalCash), optionally raised by a confirmed pay-in when pay-out and used-margin fields are present. Count the pay-in only when both payout and used-margin are present. Deduct reported payouts and used margin. Cap the result by Net and the broker's order-affordability cash (avlCash).

   Post-trade recovery: after a completed trade Kotak can report NotionalCash as zero while Net still holds cash. `kotak_live.funds()` computes `available_cash = Net - Collateral` per OpenAlgo production evidence (`Net = CollateralValue + RmsPayInAmt - RmsPayOutAmt + Collateral - MarginUsed`), and `verified_cash()` uses `available_cash` when NotionalCash reads zero but `available_cash` is positive and not purely collateral-backed. Verified cash updates automatically from fresh Limits after every trade via persistent per-day invalidation — no repeated manual verification required.

   CollateralValue is treated as effective available cash only when all of the following hold:
     * NotionalCash is zero (no separate cash to use),
     * an operator-verified Neo withdrawable balance matches CollateralValue exactly,
     * margin_used is zero (no shares pledged as collateral).
   Genuine pledged-share collateral (margin_used > 0) is never counted as cash. Collateral-only balances cannot fund a buy.

   Net is the primary available margin/buying-power variable for budget caps and display, but it is not a substitute for verified cash in funding checks.
3. Require enough verified cash for the greater of the one-share limit or required margin, plus reserve. Enforce the limit and the remaining India-date budget. The dashboard validates the unused part of a new allocation against fresh cash and accounts for already committed capital. Pending buys reserve capital. A verified fill deploys its cost. A reconciled sell releases the position cost.

Kotak's pay-in behavior was observed in production. The conservative calculation is app policy. The broker's SDK issue does not establish a universal ledger formula. Reconcile unexplained balances using the broker's Cash Ledger and support. [Kotak Limits API](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/portfolio-and-funds-apis/limits.md) · [Kotak SDK issue 51](https://github.com/Kotak-Neo/kotak-neo-python/issues/51)

### Persistent cash reconciliation and invalidation

Verified cash is reconciled once per India trading day and persisted in the journal (`cash_reconciliation:<date>`). A cached reconciliation is reused only when the fresh broker Limits snapshot (`NotionalCash`, `Net`, `CollateralValue`, `RmsPayInAmt`, `RmsPayOutAmt`, `MarginUsed`, `avlCash`) and the operator-verified Neo withdrawable balance still match the persisted snapshot, and nothing has invalidated it.

Invalidation — recompute verified cash against fresh broker data before the next funding check:
* a buy or sell order is placed (trade action), on both placement and subsequent refresh,
* an order is modified or cancelled,
* the operator records a new cash-evidence observation (deposit/withdrawal/withdrawable balance),
* the operator changes collateral or the broker reports a changed CollateralValue,
* a new India trading date begins (a fresh day key is used),
* `require_mis_current()` rejects a stale policy date.

Execution always recomputes verified cash from fresh broker Limits and margin responses; the persisted result is a cache/display aid and never substitutes for a fresh check. Net remains the buying-power cap for budget and display, never a substitute for verified cash in funding checks. Collateral-only balances cannot fund a buy.

### Reusable capital, realized P&L and daily counters

Open buy lots are tracked FIFO (with MIS `entry_order_key` linking where present). A verified sell releases only the matched lot cost and realizes gross P&L for the India date; charges are estimated separately, and actual net is used in capital only when documented charges exist for every realized lot and fill. Otherwise realized gross P&L is reflected. Realized losses therefore reduce reusable capital and cannot be hidden by closing the position.

Reusable capital is the available allocation after reserved intents, remaining deployed lot cost and realized P&L. Cumulative daily spending and MIS entry counts are separate counters: closing a position does not reset the daily entry limit, and a new entry still checks reusable capital, pending reservations, cleared MIS exposure and the configured daily entries. Estimated and actual charges are distinct; actual remains pending until statements. External broker order changes are recorded in appended `order_events` without overwriting original limits, preserving audit evidence for reconciliation.

December 21, 2026 journal verification: reserved ₹0, deployed ₹0, reusable/remaining capital ₹99.96 against the ₹100 allocation after the −₹0.04 gross loss, estimated charges ₹0.01, estimated net −₹0.05, actual charges/net pending, cumulative daily spending ₹18.53 and MIS entries 1/1.

### Emergency stop

The dashboard or terminal latches the local stop. It blocks new placement and modification. A request already sent can still fill. Use broker records to identify pending orders and actual exposure. A browser cancellation flag is local only. Verify the broker's result and any fill before recovery. See [live execution](live-execution.md).

See [intraday cutoff and failed exit procedures](../guides/supervised-mis.md). Emergency stop also blocks in-app exit placement. Use direct broker recovery for any residual exposure.


See the [December 10 MIS readiness report](../MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

## Post-trade cash verification

Net minus explicit pledged Collateral bounds cash when the field is present. With zero NotionalCash, the alternate broker balance is usable only when its gross or adjusted value matches recorded Neo withdrawable cash, all adjustment fields are present and the adjusted value equals Net minus Collateral. Used margin and payouts reduce this value once. A missing Collateral field leaves only independently verified NotionalCash or a confirmed pay-in. Net and avlCash are caps.

## Verified MIS round trip (December 21, 2026)

The first intraday MIS round trip completed on YESBANK-EQ: buy ₹18.53 / sell ₹18.49, gross P&L −₹0.04 before charges. Both fills confirmed in the order and trade books. Zero residual exposure. Verified cash post-trade: ₹217.60 (source `collateral_verified`). Capital positions released (reserved ₹0, deployed ₹0); after the realized-loss accounting fix reusable/remaining capital is ₹99.96 against the ₹100 allocation, with estimated charges ₹0.01, estimated net −₹0.05 and actual/net pending contract notes. MIS entries today 1/1; closing the position did not reset the daily limit. The date-keyed cash reconciliation correctly resets on a new IST trading date; no safeguard weakening was performed.
