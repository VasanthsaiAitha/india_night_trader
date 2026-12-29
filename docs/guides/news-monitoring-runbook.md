# Automated news monitoring runbook

1. For offline operation, set `NIGHT_TRADER_NEWS_PROVIDERS=none` and point `NIGHT_TRADER_NEWS_ROOT` at dedicated storage before starting the local dashboard. Use authorized imports for stored news.
2. Open **News Intelligence** and check the provider gate and scheduler worker health. A fresh database starts disabled. Existing databases persist operator settings across restarts.
3. Enter the operator name and confirm activation. Review the IST schedule and alert thresholds. Stored-event alerts and reports can run with collection blocked. Reports support HTML, Markdown and JSON.
4. Use pause for a temporary interruption, resume to continue, and disable to turn scheduling off across restarts. An in-flight task may finish. The worker lease is released on graceful shutdown or becomes available at expiry.
5. Check recent runs and provider health for cooldowns and failures. Acknowledge or dismiss alerts in the dashboard. Alerts have no external delivery.
6. Use a disposable SQLite copy to investigate integrity. Check `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Review the audit retention setting, which defaults to 90 days.
7. Use the blind quality queue to submit independent judgments before reviewing algorithm agreement. Use report and research cutoffs corresponding to when the information could actually have been observed.

Keep the [provider permission matrix](news-provider-permissions.md) in effect. PAPER remains the default and LIVE_AUTO remains disabled.
