# Automated PAPER checkpoint recovery

The same saved automated PAPER setup can restart within its India trading date and before its configured close. This applies to both shared and independent books. Recovery keeps the original session ID and reconciles money, open positions, closed trades, fills and daily counters before resuming the worker.

- `strategy-checkpoint.sqlite3` stores one versioned row under the session output directory. The transaction contains all books and signal/quote progress. The controller commits it before generating JSON and HTML or projecting the report into the research journal. A new worker uses the checkpoint even when the projection is missing or stale. The owner reads an existing database with write access so SQLite can roll back an interrupted transaction.
- `strategy-owner.sqlite3` holds an exclusive SQLite transaction for the active controller. It releases ownership on shutdown or process loss. Reports and checkpoint writes use their own files.
- Saved holdings and trades reconcile to cash, fees, realized P&L, reservations, entry counts and loss halts by India date. A configuration hash binds the checkpoint to the original strategy and risk settings. Corrupt, unsupported or mismatched state blocks recovery.
- On restart new entries remain paused. Fixed historical signals retain their evaluated decisions. Prospective mode waits for a new scan and keeps open-position quote lookup separate from instrument selection. The worker rejects quotes at or before the prior committed timestamp. The existing stop, target and MIS limits apply to fresher accepted quotes.
- Prior-date open exposures and legacy reports without sufficient checkpoint evidence require operator review. The worker preserves their records. It can't fill exits outside its configured session, and the dated full-day launcher retains its original launch window.

SQLite and report outputs are ignored runtime files. The strategy checkpoint has no connection to supervised execution or broker order journals. See the [dashboard guide](../guides/strategy-research.md#recover-a-running-paper-setup) and [independent review](../testing/phase-5-independent-review.md).
