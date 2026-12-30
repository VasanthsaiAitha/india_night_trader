# December 30 reconciliation

Run `python -B -m scripts.utilities.audit_paper_session <read-only-copy> <separate-output>` from the feature worktree. Verify each SHA-256 manifest entry before copying. The audit opens the two cold SQLite backups with mode=ro and immutable=1. These flags are suitable for the frozen copies only.

The dated JSON configuration and session metadata are in the external evidence directory. The session changed only the December 29 session date and used the launcher's 30-second exit buffer. Recorded source commit was 4198e0cc68a010a68523ecd8241766c08faa52d5. The new monitor and reporting changes postdate the session.

Match the journal trade key to two distinct fill keys by portfolio, symbol, side and instant. Compare report and checkpoint fills, apply MIS charges independently, replay each book's cash in integer paise and enforce single holdings and per-book position counts. The final books have zero positions and zero reserved capital. No checkpoint fill was unmatched. Intermediate reservation history was not archived. The order of same-time fills is taken from the portfolio checkpoint.

| Book | Symbol | Qty | Exit | Net INR |
|---|---|---:|---|---:|
| VWAP | BHARTIARTL | 12 | Target | +68.93 |
| VWAP | ICICIBANK | 15 | Stop | −90.69 |
| VWAP | HDFCBANK | 29 | Strategy | −80.10 |
| Momentum | HINDUNILVR | 11 | Strategy | −12.39 |
| Momentum | BHARTIARTL | 12 | Strategy | −23.49 |
| ORB | MARUTI | 1 | Stop | −159.75 |
| ORB | BHARTIARTL | 12 | Stop | −173.44 |
| VWAP | ICICIBANK | 15 | Stop | −39.69 |
| VWAP | AXISBANK | 17 | Strategy | −88.36 |
| Momentum | AXISBANK | 17 | Target | +10.21 |
| Momentum | AXISBANK | 17 | Strategy | −54.40 |
| Momentum | ICICIBANK | 15 | Strategy | −3.69 |
| ORB | KOTAKBANK | 47 | Stop | −195.27 |

The local JSON and CSV include fee breakdowns, identifiers, timing, observed signal reasons, modeled price distances, risk multiples and sampled liquidation estimates. A model-implied pre-slippage level is an inference. Per-fill quote timestamps, independent position IDs and complete bid/ask pairs are missing from this archive. Exact exchange-time replay is unavailable. Starting equity of INR 300,000 plus net realized −842.13 equals final cash and equity of INR 299,157.87.
