# Kotak market data

## Current paths

- Dashboard-managed external paper quotes use the authenticated backend. It maps configured NSE cash symbols to instrument tokens, requests REST depth in batches, preserves `lstup_time`, and writes complete atomic snapshots. A failed request publishes a disconnect marker when the file can be written. Synthetic mode generates local sample quotes.
- The independent WebSocket adapter uses the SDK's `SFeedScrip.last_update_time` for source time and tracks receipt time separately. It publishes only fresh batches with every instrument and clears pending quotes on disconnect. Restart the adapter after disconnect.
- The engine independently checks timestamps, depth, duplicates, spread and watchlist completeness. It blocks paper fills when the feed is invalid. Windows sharing retries cover snapshot replacement and reads. Intermediate report errors do not imply a final report exists.

### Diagnostics and standalone feed

The default quote checker calls REST. `--snapshot` and `--stream` use the authenticated WebSocket. `--holdings` checks the broker portfolio without submitting an order. For the separate WebSocket paper feed, supply an external paper config plus a JSON token-to-symbol mapping, such as `{"123":"EXAMPLE"}` with a verified real token and matching configured rule.

```powershell
python kotak_quote_check.py --paper-feed --config paper.json --instruments instruments.json --output output/latest.json --feed-seconds 120
python night_trader.py watch --config paper.json --input output/latest.json --output output/connected-paper
```

Use separate terminals and the same snapshot path. Offline fixtures can be published with `python quote_adapter.py --instruments instruments.json --input quotes.json --output output/latest.json`. The message array uses `instrument_id`, `timestamp` with an offset, `bid`, `ask`, `bid_size` and `ask_size`. Use `quote_adapter.py --disconnect --output output/latest.json` to publish a disconnect.

### Evidence and limitations

A December 4 IST WebSocket smoke test observed depth updates with independently changing last-update and last-trade timestamps. An external paper run on TRIDENT, YESBANK and HCC recorded three simulated buys and three stop exits, closing at ₹198.83 on ₹200 after ₹0.28 modeled fees. The feed stopped early with a Windows PermissionError. Reproducing a snapshot lock established a plausible cause, and later tests covered sharing failure recovery. It did not identify the exact original failing operation. Full-session coverage of the dashboard-managed REST worker remains pending.

[Official REST quote reference](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/quotes.md) · [Kotak SDK WebSocket guide](https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/guides/websocket.md)
