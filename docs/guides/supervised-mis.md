# Supervised NSE cash MIS pilot

**Mock-tested. Account eligibility and live execution remain pending.** Kotak supports [cash MIS](https://www.kotakneo.com/support/which-segments-can-i-trade-in-with-mis/) and may restrict [individual stocks](https://www.kotakneo.com/support/why-are-mis-and-cover-order-not-allowed-for-some-stocks/). Obtain confirmation for the specific account, residency and segment, Trade API access, instrument and trading date. Check the broker's current RMS restrictions and regular session schedule. A successful margin response alone cannot establish permission.

Kotak publishes both [15:05](https://www.kotakneo.com/support/what-is-the-margin-intraday-square-off-mis-order/) and [15:20](https://www.kotakneo.com/support/what-are-the-auto-square-off-timings-for-open-intraday-positions/) equity cutoffs. Earlier liquidation is possible. Confirm the applicable cutoff and charges directly. Skip a pilot if these local times leave insufficient room, including shortened sessions.

1. Refresh broker records and resolve residual holdings, positions and ambiguous orders. Keep the same journal and its bound instrument. Review the local policy date, band, tick, static IP, account and sandbox settings. Only after verification set both mis_eligibility_confirmed and mis_cutoff_confirmed true for the reviewed session. Both default false. Require a reviewed close after 15:00 IST and at most 15:15.
2. Start a supervised dashboard, sign in, refresh and allocate sufficient verified cash. Use one share, NSE EQ DAY LIMIT. Each India date defaults to one MIS buy intent. A higher account policy limit allows additional sequential entries within the cumulative allocation. Each filled entry has its own separately authorized exit. Margin, full cash, reserve, daily allocation, current broker inventory and recent depth are checked. Leverage and opening shorts are excluded. Keep a direct Kotak recovery path available.
3. Preview MIS Buy. Review the quote, costs and allocation. Confirm only the exact action. Check order and trade books. For an exit choose MIS Sell to exit. It requires one verified same-day buy and one matching broker long. Reconcile outstanding orders before acting. A sell limit may exceed the buy allocation.
4. At 14:30 IST new MIS entries and entry modifications stop. Review and cancel outstanding entries immediately. By 14:45 review exits. At 15:00 unresolved exposure triggers urgent escalation. Start earlier when needed. The backend polls about every 20 seconds while signed in. The dashboard displays alerts and the backend logs recurring exit warnings. Failed, stale or inconsistent reconciliation needs direct attention.
5. If an exit fails, check order status, trade book and positions in Kotak immediately. Cancel a working entry or review a working exit before considering manual recovery. A rejected or ambiguous exit consumes the local intent. Use Kotak directly or contact the broker if the app is blocked, halted or offline. Verify zero open orders and zero net MIS quantity, then check charges. Never clear the journal to retry.

The operator must stay available. Every action including exit requires approval. Alerts are local and cannot guarantee a fill or prevent overnight exposure during illiquidity, outages, broker rejection, sleep or an unattended session. There is no automatic liquidation or remote notification. PAPER stays default and LIVE_AUTO stays disabled.

## Dashboard verification sequence

Use Get fresh quote during the reviewed session. Preview one share, check the margin, reserve and estimated total against verified cash, then authorize only the exact reviewed action. Stay present through both fills. Check the trade book and confirm no open orders and zero MIS exposure. Use Statement reconciliation for actual net P&L once the ledger and notes are available. A scheduled readiness check can only inspect prerequisites and prepare a preview.


See the [December 10 MIS readiness report](../MIS_READINESS.md). Live entry remains blocked. The updated backend stops MIS placements and modifications at 15:05 IST. Resolve exposure earlier and check Kotak directly if an exit fails.

## Supervised MIS sell reliability

If the broker IP endpoint prevents an in-app sell, reconcile before retrying. Keep Neo available for a direct covered exit. A successful external exit can leave the app journal unmatched. Verify position and fill in Neo and do not send a second exit for a flat position.

## MIS entry limits and duplicate orders

Set mis_daily_entry_limit in the ignored local account policy only if you want more than one entry per India date. The default is 1. The daily allocation covers cumulative buy cost and reserves, and a new entry requires the previous position to be reconciled and flat. Replace stale reviews with a fresh review of the exact action.

## External MIS exit reconciliation

For a completed same-day direct exit on the base policy instrument, the local supervised dashboard recovery endpoint can import an exact order-book and trade-book match after flat inventory is verified. Never clear the journal to open another entry. If broker records are ambiguous or an unresolved order remains, recovery stops.

## Post-trade cash verification

After an exit, refresh Limits and recheck verified cash. If prompted, record the current Neo withdrawable balance. A passing RMS or positive buying power alone does not unlock another entry.
