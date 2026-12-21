# Inventory and transaction charges

The December 8 CNC purchase and December 9 sale matched one share. The matched quantity leaves zero shares from this trade. Kotak can show the sale as a negative daily position alongside the previous holding. Preserve both raw rows. A matched delivery offset needs a later sync, and placing another order to cover it could create new exposure. [Kotak explanation](https://www.kotakneo.com/support/why-do-shares-that-are-sold-from-investments-reflect-a-new-negative-position/)

The dashboard shows FLAT evidence only for matched completed fills, zero held and sellable, and no nonzero matching position. Missing or contradictory records require review. Refresh after settlement and investigate persistent differences in Kotak.

## Estimated costs

For regular NSE cash orders, accounting.py assumes zero [Trade Free API brokerage](https://www.kotakneo.com/support/what-is-the-brokerage-for-using-neo-trade-api/), a [delivery sell DP charge](https://www.kotakneo.com/support/what-are-the-dp-outgoing-charges-in-the-trade-free-plan/) of 0.04% with ₹20 minimum, exchange 0.00307%, SEBI 0.0001%, and GST 18% on modeled taxable fees. Delivery STT is 0.1% both ways, MIS STT 0.025% on sells. Buy stamp duty is 0.015% delivery or 0.003% intraday. MIS assumes same-day closure and zero DP. Estimates round to paise. Contract-level rounding, account tariffs, separate depository fees and broker interventions can change results. [NSE statutory rates](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies) · [Exchange charges](https://support.zerodha.com/category/account-opening/resident-individual/ri-charges/articles/exchange-transaction-charges)

Keep actual fields empty until statements arrive.

## Record matched CNC statements locally

Download both [contract notes](https://www.kotakneo.com/support/where-can-i-get-the-contract-notes-for-the-trades-ive-taken/) and the [cash ledger](https://www.kotakneo.com/support/how-can-i-view-my-ledger-entries-or-trading-account-statement/). Match each fill, isolate attributable charges, and include any separately posted DP charge and GST exactly once. Exclude deposits and unrelated trades. Use the signed combined ledger cash flow after all charges. If amounts cannot be attributed, leave actuals pending.

```powershell
& .\.venv\Scripts\python.exe accounting.py --buy-fill <id> --sell-fill <id> --buy-note <buy-fees> --sell-note <sell-fees> --ledger-extra <additional-fees> --ledger-net <signed-net>
```

Replace placeholders locally. This operator-assisted import checks both IDs and the arithmetic before updating fill charges and saving the statement reconciliation in one transaction. Repeating identical evidence is safe. Conflicting evidence is rejected. The helper covers the single CNC pair. Keep statements outside source control.

The dashboard also accepts these amounts under **Statement reconciliation**. For MIS select the India date of both completed fills. The backend isolates the product and date, validates both IDs and ledger arithmetic, and records actual amounts separately from estimates. The optional command above covers CNC only.

## MIS entry limits and duplicate orders

MIS statement charges match the exact buy and sell fills for each linked pair. Multiple pairs can appear for the same date. Existing date-level statement evidence remains readable.

## External MIS exit reconciliation

A broker-verified external MIS sell participates in the same matched-pair P&L and capital calculations as an in-app sell. Actual charges remain pending until statement evidence is recorded.

## Reusable capital, realized P&L and estimated versus actual charges

`accounting.reconcile_mis()` now reports `gross_pnl`, `estimated_charges` and `estimated_net_pnl` even while `actual_charges` and `net_pnl` are `None` pending contract notes. Estimates use the same modeled MIS rates as `estimate_charges()` and are never presented as actual charges.

`Journal.capital()` calculates deployed cost from remaining FIFO buy lots, respecting MIS `entry_order_key` links, instead of clearing an entire product whenever one sell completes. Completed same-day matched lots contribute realized gross P&L; documented charges are prorated for partial quantities or a sell spanning lots. Realized P&L is reflected in reusable/remaining capital as actual net when all realized charges are documented, otherwise gross. Closing a position releases its deployed cost but does not reset the cumulative buy spending or MIS daily entry count. Estimated charges, actual charges, actual net and gross realized values remain separate fields.

The December 21, 2026 live journal verifies: both MIS orders complete, zero remaining exposure, reserved ₹0, deployed ₹0, gross realized P&L −₹0.04, estimated charges ₹0.01, estimated net P&L −₹0.05, actual charges/net pending (`None`), reusable/remaining capital ₹99.96 against the ₹100 allocation, cumulative daily spending ₹18.53 and MIS entries today 1/1. Recording contract-note charges later updates actual/net P&L and revalues reusable capital using actual net; tests cover the statement transition.
