# Automated News Monitoring and Reporting Runbook

This guide covers operating Phase 6.3 Automated News Intelligence, Scheduled Monitoring, Alert Center, Automated Reports, Quality Evaluation, and the Isolated Trading Research Interface.

## Safety & Boundaries

- **Research Context Only:** News scores and alerts NEVER alter PAPER signals, entry/exit rules, risk limits or orders.
- **LIVE_AUTO Disabled:** PAPER is default, LIVE_AUTO remains disabled. No real orders are submitted.
- **Provider Permission Gate:** All built-in RSS feeds (`et_markets`, `mint_markets`, `cnbc_markets`, `rbi_press`) currently have `live_collection_allowed: false`. The scheduler will not fetch live feeds until explicit written permission is recorded.
- **Local Dashboard Only:** Alerts and reports are displayed only in the loopback Web UI. No external emails, webhooks, SMS, or push notifications are sent.

---

## 1. Operating the Scheduler

### Lifecycle States
- `disabled` (Default): State is persisted in `news_scheduler_state`. Polling loop reads state without executing network calls or task ticks.
- `active` / `enabled`: Requires explicit operator activation with `confirmed: true` and an operator identifier.
- `paused`: Explicit operator pause for maintenance.

### Activation Steps (Dashboard UI)
1. Open **News Intelligence** in the dashboard.
2. Scroll to **Scheduler and worker health**.
3. Check **Confirm explicit scheduler activation**.
4. Enter an operator label (e.g. `operator`).
5. Click **Activate scheduler**.

### Single-Worker Lease & Heartbeat
- The scheduler uses a single-worker SQLite lease (`news_scheduler_state.worker_id` and `lease_expires_at`).
- Default lease duration is 120 seconds (`NIGHT_TRADER_NEWS_SCHEDULER_LEASE_SECONDS`).
- Heartbeat runs every poll interval (default 30 s, `NIGHT_TRADER_NEWS_SCHEDULER_POLL_SECONDS`).
- If a worker process crashes, another worker automatically takes over the lease after expiration.

---

## 2. Dashboard Alert Center

Alerts are generated during scheduled ticks or manual evaluation (`POST /api/news/alerts/evaluate`).

### Alert Types
- `material_negative_event`: Material event (`materiality >= 0.60`) with negative sentiment. High severity.
- `high_impact_event`: High-impact event (`impact_score >= min_impact_score`). Severity `high` or `medium`.
- `symbol_conflict`: Coexisting positive and negative events for the same symbol in a trading session.
- `provider_failure`: Provider HTTP failures (401/403/429 high severity, other errors medium).

### Operator Actions
- **Acknowledge:** Mark alert as reviewed (`status: acknowledged`).
- **Dismiss:** Hide alert from active unread view (`status: dismissed`).
- **Reopen:** Restore alert to `status: unread`.
- **Preferences:** Configure thresholds (`min_impact_score`, `high_severity_impact_score`, `min_materiality`), watched symbols, and muted symbols.

---

## 3. Automated News Reports

Reports are point-in-time safe and reconstruct events as of `as_of` using stored correction history.

### Report Schedule
- **Pre-market Briefing:** Generated daily before market open (default `08:30` IST). 24-hour lookback window.
- **Intraday Summary:** Generated periodically during market session (default every 60 min between `09:15` and `15:30` IST). Window covers session open to current time.
- **End-of-Day (EOD) Report:** Generated after market close (default `15:45` IST). Full trading session summary.

### Exporting Reports
- Select any report in **Automated news reports**.
- View **HTML Preview** (sandboxed iframe), **Markdown text**, or **Structured JSON**.
- HTML output strictly escapes dynamic values and executes no JavaScript.

---

## 4. Human Quality Labeling Workflow

Quality evaluation measures algorithm classification/scoring accuracy against human ground truth.

### Blind Queue & Label Submission
1. Navigate to **Human quality evaluation** -> **Blind labeling queue**.
2. Queue endpoint (`/api/news/quality/queue?labeler=...`) hides ALL algorithm fields (`category`, `sentiment`, `materiality`, scores, symbols, explanations).
3. The operator reads headline/summary text and assigns ground truth tags: `human_sentiment`, `human_category`, `human_materiality`.
4. Check **Confirm independent label** (`independent_confirmed: true`).
5. Click **Submit quality label**.

### Accuracy Metrics
- Accuracy, Precision, Recall, F1, and Confusion Matrix are calculated ONLY from independently confirmed human labels.
- Evaluates sentiment classification, category taxonomy, and materiality MAE.
- Displays a small-sample warning if fewer than 30 independent labels exist.

---

## 5. Isolated Trading Research Interface

Provides decision-window context (`pre_entry`, `during_position`, `pre_exit`) for synthetic strategy research.

- Accessible via `GET /api/news/trading-research/context?symbol=...&decision_time=...&phase=...`.
- Reconstructs events strictly at `decision_time` without look-ahead bias.
- Fully isolated from PAPER engine, strategies, execution, risk controls, and broker orders.
