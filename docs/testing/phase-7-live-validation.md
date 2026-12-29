# Supervised PAPER validation

Run these steps only during a separately authorized supervised market session. Offline development and regression testing use synthetic feeds.

1. On the feature branch, prepare a config for the approved India trading date with the 14-symbol independent watchlist, 09:15 opening, 14:30 entry deadline, 15:05 exit cutoff and 15:30 close. Provision the date-matched NSE cash master locally and use a dedicated output directory.
2. Verify that no PAPER owner is running, no dated output already exists and the dashboard is in PAPER mode. Run the offline check before 09:10 IST.

   ```powershell
   ../india_night_trader/.venv/Scripts/python.exe -B run_paper_full_day.py --config <approved-config.json> --validate-only
   ```

3. At 09:10 IST, start the approved REST-default run. Replace placeholders with the approved config and credential-file paths. Keep the credential file outside the worktree.

   ```powershell
   ../india_night_trader/.venv/Scripts/python.exe -B run_paper_full_day.py --config <approved-config.json> --credential-file <authorized-local-env-file> --exit-buffer-seconds 30
   ```

4. Record local health, accepted quote gap and exchange age separately, request counts, minimum measured start spacing, cooldowns, and whether position observation continues during scans. Record position counts before 15:04:30 and at 15:05 IST. Keep actual fill timestamps. If quotes fail, inspect the unresolved positions and preserve the checkpoint.
5. At close, verify the research SQLite quick check reported by the launcher, reconcile simulated BUY and SELL identifiers per portfolio, verify zero real orders and preserve the test artifacts outside the worktree. Compare measured pacing with 6.500 seconds and record any late cutoff, write failure, coverage loss or unresolved position.
6. For a separately approved streaming test, use a supervised harness with an already authenticated SDK client and the approved local NSE token mapping. Check exact subscription acknowledgments, timestamp encoding, quote units, depth, freshness, a controlled disconnect and bounded fallback. Confirm account entitlement before expanding the watchlist. Compare any proven trade-by-trade shadow bars with matching authorized broker bars. Keep streaming and shadow bars out of production strategy inputs until independently verified.
