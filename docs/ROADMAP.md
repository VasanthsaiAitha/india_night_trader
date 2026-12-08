# Development roadmap

## Current gate

1. **Pending:** Verify the YESBANK demat credit and broker-reported sellable quantity. Confirm any delivery authorization required by Kotak.
2. **Pending:** Obtain separate consent for one CNC limit sell, reconcile the order and trade books, and verify remaining holdings and charges.
3. **Pending:** Verify an entire dashboard-managed external paper session, including feed freshness at close and recovery after disconnection or session expiry.

## Planned work

| Sequence | Milestone | Acceptance evidence |
|---|---|---|
| 1 | Automatic stock discovery | Start from an explicit NSE universe. Record selection and exclusion reasons for price, spread, liquidity, and quote freshness. Run in paper mode. |
| 2 | Multiple strategies | Separate signal generation from execution. Replay and compare each strategy with fixed budgets and an untouched holdout. Start with paper strategies. |
| 3 | MIS execution research | Confirm account and broker eligibility, session cutoffs, margins, square-off rules, and short-position risks. Model and test in paper mode before any separately authorized supervised pilot. Current live code supports CNC only. |
| 4 | Ollama integration | Prototype optional local research summaries with explicit structured outputs. Keep broker credentials and order authorization outside the model. Measure whether it helps paper analysis. |
| 5 | Oracle Cloud evaluation | Evaluate cost, region, approved static IPv4, private access, storage and recovery. Start with paper-only infrastructure under a separate approval. |

Unattended real trading requires a separate decision, documented operational controls and production verification. LIVE_AUTO remains disabled.
