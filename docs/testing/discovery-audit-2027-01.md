# Discovery, screening, ranking and watchlist audit — January 1, 2027

Read-only audit of the existing stock discovery, screening, ranking and watchlist
infrastructure, performed before the Intelligent Dynamic Stock Selection phase.
No code was changed for this audit. Evidence below comes from source inspection
and the persisted January 1, 2027 research journal
(`output/research/research.sqlite3`, session `sess-ee62acda8d8245136cc848db`).

## 1. What is already implemented

| Component | File | Behaviour |
| --- | --- | --- |
| NSE master parsing | `backend/market_data/discovery.py` `master()` | CSV → token→instrument map; EQ, `nse_cm`, lot 1, ISIN/symbol/tick validation; rejects ambiguous masters; caches parsed master per India date under `output/discovery/`. |
| Universe quote scan | `discovery.py` `Discovery.scan()` | Rotating batches of 10 tokens, ≥3 s apart, consumer-key `quotes` only; evaluates freshness (≤30 s), volume ≥10,000, daily range sanity, tick-aligned uncrossed two-sided depth ≥10 shares, spread ≤50 bps via `screening.screen()`, budget/cap and ≤60 bps friction; ranks candidates by friction. Supports a market-driven scan order via `set_ranking_order()` / `build_ranked_discovery()`. Exposed through `POST /api/dashboard/discovery` (research only). |
| Snapshot screening | `backend/market_data/screening.py` | Small pure screener for adapter snapshots (spread, budget, cap, age). |
| Daily-candle ranking | `backend/market_data/ranking.py` `MarketRanker` | Point-in-time (`as_of`, lookback) scoring of the whole universe from cached daily candles: gates (max price ₹25, avg volume ≥50,000, relative volume ≥1.0, ATR% ≤8%, completeness ≥80%, ≥20 candles) plus a 0–100 weighted composite (liquidity 0.35, volatility 0.25, data quality 0.20, value 0.20). Shortlist 50–100, per-stock rejection reasons, JSON persistence. |
| OHLCV cache + indicators | `backend/market_data/cache.py` | SQLite paise cache, `compute_indicators` (avg volume, ATR, volatility, RSI, EMA, VWAP), session VWAP, opening range, windowed coverage, dated-master loading (`load_nse_instruments(as_of=...)`), holdout boundary `HOLDOUT_FROM = 2026-12-04`. |
| Bounded history downloads | `backend/market_data/historical.py` `HistoricalJob` | Daily-only by default, staged batches (1/5/10/20/40), cached-evidence pre-prioritisation with recorded rejections, request caps, 429 cooldowns, resume, holdout clamp. |
| Read-only live feed | `backend/market_data/live_feed.py` `KotakReadOnlyMarketData` | Consumer-key 1-minute candles + two-sided quotes; serialized transport, 6.5 s spacing (≈10 req/min), quote-priority admission, 429/Retry-After cooldowns, no cache writes, no sign-in, no order endpoints. |
| Strategy signal feed | `backend/execution/paper/strategy_bridge.py` `StrategySignalFeed` | Live mode evaluates the configured watchlist on today's live 1-min bars; historical mode evaluates the `MarketRanker` shortlist on cached candles. Runs ORB/Momentum/VWAP via `backend/strategies/registry.py`; per-candidate selection reasons and rejections. |
| Decision engine | `strategy_bridge.py` `DecisionEngine`, `PaperStrategySession`, `IndependentPaperSession` | Entry/exit simulation, entry window 09:15–14:30 IST, MIS cutoff 15:05, max concurrent positions, daily entry cap, daily loss cap, risk-based sizing, slippage and MIS charge models. |
| PAPER controller | `backend/execution/paper/controller.py` | Worker loop: background candle scans (single-worker executor), quote batches for open + actionable symbols, always-evaluated exits, checkpoint recovery, reports, Entry Validation Shadow capture. |
| Entry Validation Shadow | `backend/analytics/entry_validation_shadow.py` | Prospective entry evidence + trade-removal comparisons (preserved by this phase). |
| Dashboard discovery views | `StrategyIntelligence.tsx`, `HistoricalData.tsx`, `PaperSessionSetup`, Strategy Research panels | Ranked candidates, "Why this stock?", signals, charges, coverage; historical coverage controls; discovery save flow. |

## 2. What is incomplete

1. **No dynamic selection feeds the PAPER session.** Live mode only evaluates the
   manually configured `strategy.live_symbols` watchlist; historical mode only
   evaluates the daily-candle ranker shortlist, which requires cached candles
   (only ~40 symbols are cached).
2. **`Discovery.scan()` is standalone.** It is not wired into the PAPER controller
   or session and cannot drive selection automatically.
3. **No intraday-aware dynamic scoring.** Relative volume, intraday movement,
   opening-range behaviour, live spread and cost drag are not part of any ranking.
4. **No market-direction or sector-strength evidence pipeline.** Neither exists;
   the NSE master carries no sector field. Any such factor must be supplied by the
   operator or omitted (never fabricated).
5. **No fixed-vs-dynamic comparison.** Nothing records what a dynamic scanner
   would have selected versus the fixed baseline.
6. **Budget affordability is a crude price cap** in the ranker (₹25 default), not
   a budget→quantity model with expenses.
7. **Whole-universe intraday scanning is infeasible today.** At 6.5 s pacing,
   ~2,400 eligible instruments would need hours of quote/candle requests; staged
   filtering was therefore required (see `docs/architecture/dynamic-selection.md`).

## 3. How the current 14-stock watchlist is selected

It is **manually supplied**, not selected by the application:
`strategy.live_symbols` in `config.paper-full-day.json` lists 14 large-cap NSE EQ
names (RELIANCE, HDFCBANK, ICICIBANK, INFY, TCS, SBIN, BHARTIARTL, ITC, LT,
AXISBANK, KOTAKBANK, HINDUNILVR, SUNPHARMA, MARUTI — all `-EQ`). The controller
resolves them against the dated NSE master and evaluates exactly those symbols in
live mode (`StrategySignalFeed.scan()` live branch, `selection_source:
"live_watchlist"`). Symbols absent from the master are rejected with
"Symbol not in current NSE master."

## 4. Can the application dynamically discover stocks without a manual watchlist?

Partially, but not end-to-end:

- `Discovery` can rotate through the eligible universe with consumer-key quotes,
  and `MarketRanker` can rank from cached daily data; `build_ranked_discovery()`
  connects the two.
- However neither feeds the PAPER strategy session, the ranker depends on cached
  candles that cover only a small sample, and the ranker's default ₹25 price cap
  is inconsistent with the large-cap baseline watchlist.
- Conclusion: dynamic discovery exists as isolated research utilities; it is not
  an integrated, intraday-aware, budget-aware selection capability. That gap is
  what the Dynamic Selection Shadow phase fills without touching the baseline.

## 5. Why only four stocks generated completed trades on January 1

Evidence from the persisted session (independent mode, live signal mode, 14-symbol
watchlist, 12:02–15:30 IST):

- **Data was not the constraint.** All 14 watchlist symbols received 343–346
  one-minute bars (`research_market_data`), and 591 BUY signal rows were generated
  across the 14 symbols (`research_signals`).
- **The session started late.** First equity record is 12:02 IST, so the
  09:15–12:00 window (including opening-range formation) had already passed.
- **Per-portfolio risk limits were exhausted by the first signal batch.** Twelve
  completed trades touched only four distinct symbols (AXISBANK-EQ, BHARTIARTL-EQ,
  HDFCBANK-EQ, HINDUNILVR-EQ): momentum 5 trades (= daily entry cap), vwap 5
  trades (= cap), opening_range 2. Recorded rejections:
  - "Max concurrent positions (2) reached." ×28
  - "Outside entry window (09:15-14:30 IST)." ×25
  - "Max daily entries (5) reached." ×19
- **Interpretation.** The binding constraints were the entry admission funnel
  (concurrency + daily entries + entry window), not discovery coverage. The first
  symbols to fire signals consumed the budget; the remaining ten symbols' signals
  were rejected. This motivates ranking candidates by opportunity *before*
  admission limits are consumed — a core goal of the dynamic scanner.

## 6. Existing market data API limitations

- Consumer-key `historical/details` throttles at roughly 10 requests/minute;
  the live feed enforces 6.5 s spacing and honours HTTP 429 + `Retry-After` with
  a 60 s cooldown.
- Quote batches: 10 tokens per request worked live; a documented 50-token request
  returned HTTP 400 (unknown cause). Discovery rotates 10 per batch ≥3 s apart.
- Daily history is limited to the broker's documented 180-day daily window;
  1-minute data is trade-minute only (no-trade minutes are omitted, never
  fabricated).
- NSE automated collection is prohibited by NSE terms; sources are Kotak
  (consumer key or signed-in) or operator-supplied CSV.
- Quote freshness must be ≤30–60 s; stale quotes fail closed.
- Full-universe intraday scans are therefore request-budget-constrained; any
  dynamic scanner must stage-filter from cached data before spending live requests.

## 7. Existing ranking formulas and their weaknesses

`MarketRanker` composite = 0.35·liquidity + 0.25·volatility + 0.20·data quality +
0.20·value, computed from **daily candles only**:

1. **No intraday evidence.** Relative volume is last daily candle volume ÷ 20-day
   average (single-day noise); no intraday movement, opening-range behaviour or
   live spread enters the score.
2. **Volatility score monotonically prefers calm stocks** (100 − ATR%/4%·100):
   it rewards the absence of movement, which is not opportunity. There is no
   sweet-spot band and no risk-adjusted reward/risk factor.
3. **Value score prefers cheap price levels** (1 − price/₹25), a budget-fit proxy
   rather than expected tradability; the ₹25 default cap also excludes the very
   large caps the baseline trades, making the two discovery paths inconsistent.
4. **No transaction-cost or spread factor**; cost drag can erase the edge on
   small budgets, yet costs only appear as a discovery-stage friction gate.
5. **No trend-strength factor** (EMA/RSI exist as indicators but are not scored).
6. **Shortlist bounds force breadth** (`min_shortlist` 50 even when few pass the
   gates), and every instrument must be accounted for, which hides the difference
   between "rejected by a gate" and "out-ranked".
7. **No market-direction or sector context** (none available; must not be
   fabricated).

## 8. Consequences for the next phase

- Build an optional, research-only dynamic scanner with staged filtering
  (eligibility → cached daily evidence → optional intraday evidence → scoring)
  that reuses the existing cache, master, indicators and charge model.
- Keep it fully isolated from the PAPER baseline: the fixed 14-symbol watchlist,
  trades, positions, risk limits and orders must not change.
- Treat missing evidence as missing information, never as a zero or a fabrication.
- Support NO SUITABLE STOCKS as a valid outcome and label scores as rankings,
  not profit probabilities.

See `docs/architecture/dynamic-selection.md` for the implemented design and
`docs/guides/dynamic-selection.md` for operation.
