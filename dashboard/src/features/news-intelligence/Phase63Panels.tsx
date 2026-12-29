import { useEffect, useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { InputField } from '../../components/InputField';
import { Metric } from '../../components/Metric';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import type {
  NewsAlert,
  NewsAlertPreferences,
  NewsAlertsResponse,
  NewsPermissions,
  NewsQualityEvaluation,
  NewsQualityLabelResult,
  NewsQualityQueueEvent,
  NewsQualityQueueResponse,
  NewsReportDetail,
  NewsReportSummary,
  NewsReportsResponse,
  NewsSchedulerSettings,
  NewsSchedulerStatus,
  NewsStatus,
  NewsTradingResearchContext,
} from './types';

const IST_FORMATTER = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  dateStyle: 'medium',
  timeStyle: 'short',
});

const REPORT_TYPES = ['premarket', 'intraday', 'eod'] as const;
const PHASES = ['pre_entry', 'during_position', 'pre_exit'] as const;

function formatIst(value?: string | null) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${IST_FORMATTER.format(date)} IST`;
}

function formatNumber(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '-';
  return value.toFixed(digits);
}

function formatSigned(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '-';
  return value > 0 ? `+${value.toFixed(digits)}` : value.toFixed(digits);
}

function pad(value: number) {
  return String(value).padStart(2, '0');
}

function toLocalInputValue(date: Date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function detailMessage(body: unknown, status: number) {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  return `Request failed (HTTP ${status}).`;
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    headers: dashboardHeaders,
    cache: 'no-store',
    signal: signal ?? AbortSignal.timeout(8000),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(detailMessage(body, response.status));
  return body as T;
}

async function postJson<T>(url: string, payload?: unknown): Promise<T> {
  const response = await fetch(url, {
    method: 'POST',
    headers: dashboardHeaders,
    cache: 'no-store',
    body: payload === undefined ? undefined : JSON.stringify(payload),
    signal: AbortSignal.timeout(12000),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(detailMessage(body, response.status));
  return body as T;
}

function errorMessage(cause: unknown, fallback: string) {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

type WorkspaceProps = {
  status?: NewsStatus;
  statusError: string;
  statusLoading: boolean;
  reloadToken: number;
  onReloadStatus: () => void;
  categories: string[];
  sentiments: string[];
};

function MonitoringHealthCard({
  status,
  statusError,
  statusLoading,
}: {
  status?: NewsStatus;
  statusError: string;
  statusLoading: boolean;
}) {
  const scheduler = status?.scheduler;
  const permissions = status?.permissions;
  const gate = scheduler?.permission_gate ?? permissions?.collection_gate;
  const failedProviders = (status?.providers ?? []).filter(
    provider => provider.enabled && (provider.health === 'error' || provider.health === 'backoff'),
  ).length;
  const blockedCount = gate?.blocked_providers?.length ?? 0;
  const unread = status?.alerts?.counts?.unread ?? 0;
  return (
    <Card title="Monitoring health and resource indicators">
      <p>
        Scheduler state, provider permission gate, alert backlog, provider failures and lightweight
        polling settings. The scheduler is disabled by default and never sends external
        notifications or touches trading state.
      </p>
      {statusError && (
        <p role="alert" className="news-warning">
          Monitoring status unavailable: {statusError}
        </p>
      )}
      {statusLoading && !status && <p role="status">Loading monitoring indicators...</p>}
      {status && (
        <>
          <dl className="news-metric-grid">
            <Metric label="Scheduler">
              {scheduler ? `${scheduler.health}${scheduler.active ? ' (active)' : ''}` : 'unavailable'}
            </Metric>
            <Metric label="Worker lease">
              {scheduler?.worker.lease_active ? 'active' : 'inactive'}
            </Metric>
            <Metric label="Unread alerts">{unread}</Metric>
            <Metric label="Blocked providers">{blockedCount}</Metric>
            <Metric label="Failing providers">{failedProviders}</Metric>
            <Metric label="Last refresh errors">{status.last_run?.error_count ?? 0}</Metric>
          </dl>
          <p className="news-muted">
            Poll interval {String(status.settings?.scheduler_poll_seconds ?? '-')}s, lease
            {' '}{String(status.settings?.scheduler_lease_seconds ?? '-')}s, schema version
            {' '}{String(status.schema_version ?? '-')}. External notifications:
            {' '}{status.integrations?.external_notifications
              ? String(status.integrations.external_notifications)
              : 'disabled_dashboard_only'}.
          </p>
        </>
      )}
    </Card>
  );
}

function SchedulerCard({
  scheduler,
  statusError,
  statusLoading,
  onReloadStatus,
}: {
  scheduler?: NewsSchedulerStatus;
  statusError: string;
  statusLoading: boolean;
  onReloadStatus: () => void;
}) {
  const [current, setCurrent] = useState<NewsSchedulerStatus | undefined>(scheduler);
  const [settingsDraft, setSettingsDraft] = useState<NewsSchedulerSettings | undefined>(scheduler?.settings);
  const [operator, setOperator] = useState('dashboard-operator');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (scheduler) {
      setCurrent(scheduler);
      setSettingsDraft(scheduler.settings);
    }
  }, [scheduler]);

  async function runControl(action: 'activate' | 'pause' | 'resume' | 'disable' | 'tick') {
    if (action === 'activate' && !confirmed) {
      setError('Explicit operator confirmation is required to activate the scheduler.');
      return;
    }
    setBusy(action);
    setError('');
    setMessage('');
    try {
      if (action === 'tick') {
        const result = await postJson<Record<string, unknown>>('/api/news/scheduler/tick');
        setMessage(
          `Scheduler tick: executed ${String(result.executed ?? false)}, status ${String(result.status ?? result.reason ?? '-')}, provider requests ${String(result.triggers_provider_requests ?? false)}.`,
        );
      } else {
        const payload: Record<string, unknown> = { operator: operator.trim() || 'operator' };
        if (action === 'activate') {
          payload.confirmed = true;
        } else if (action === 'pause') {
          payload.reason = 'Operator paused the scheduler from the dashboard.';
        }
        const result = await postJson<NewsSchedulerStatus>(`/api/news/scheduler/${action}`, payload);
        setCurrent(result);
        setSettingsDraft(result.settings);
        const control = result.control as Record<string, unknown> | undefined;
        const note = typeof control?.note === 'string'
          ? control.note
          : `Scheduler ${action} applied.`;
        setMessage(note);
      }
      setConfirmed(false);
      onReloadStatus();
    } catch (cause) {
      setError(errorMessage(cause, `Could not ${action} the scheduler.`));
    } finally {
      setBusy('');
    }
  }

  async function saveSettings(event: FormEvent) {
    event.preventDefault();
    if (!settingsDraft) return;
    setBusy('settings');
    setError('');
    setMessage('');
    try {
      const result = await postJson<NewsSchedulerStatus>('/api/news/scheduler/settings', settingsDraft);
      setCurrent(result);
      setSettingsDraft(result.settings);
      setMessage('Scheduler settings saved.');
      onReloadStatus();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not save scheduler settings.'));
    } finally {
      setBusy('');
    }
  }

  function updateSetting<K extends keyof NewsSchedulerSettings>(key: K, value: NewsSchedulerSettings[K]) {
    setSettingsDraft(previous => (previous ? { ...previous, [key]: value } : previous));
  }

  return (
    <Card title="Scheduler and worker health">
      <p>
        Persistent single-worker scheduler for stored-event alert evaluation and automated reports.
        Activation is an explicit operator action; scheduled live collection remains blocked while
        any enabled provider lacks verified automation/archival permission.
      </p>
      {statusError && (
        <p role="alert" className="news-warning">
          Scheduler status unavailable: {statusError}
        </p>
      )}
      {statusLoading && !current && <p role="status">Loading scheduler status...</p>}
      {!statusLoading && !current && !statusError && (
        <p className="news-muted">Scheduler status is not available.</p>
      )}
      {current && (
        <>
          <p className="news-status-line">
            Enabled {String(current.enabled)} - Paused {String(current.paused)} - Active
            {' '}{String(current.active)} - Health <span className={`news-badge news-health-${current.health}`}>{current.health}</span>
            {' '}- Live collection {current.live_collection.status}
          </p>
          <dl className="news-metric-grid">
            <Metric label="Worker health">{current.worker.health}</Metric>
            <Metric label="Lease active">{String(current.worker.lease_active)}</Metric>
            <Metric label="Lease owner">
              {current.worker.worker_id ?? 'none'}
              {current.worker.owned_by_this_worker ? ' (this worker)' : ''}
            </Metric>
            <Metric label="Heartbeat age (s)">
              {current.worker.heartbeat_age_seconds != null ? current.worker.heartbeat_age_seconds : '-'}
            </Metric>
            <Metric label="Lease expires">{formatIst(current.worker.lease_expires_at)}</Metric>
            <Metric label="Poll / lease (s)">
              {current.worker.poll_seconds} / {current.worker.lease_seconds}
            </Metric>
          </dl>
          <p className="news-muted">
            Permit gate: eligible {String(current.permission_gate.eligible)} - {current.permission_gate.reason}
            {' '}{current.permission_gate.next_action}
          </p>
          <p className="news-muted">
            Schedule: {current.schedule.timezone} - local {current.schedule.local_date}
            {' '}{formatIst(current.schedule.local_time_ist)} - trading day today
            {' '}{String(current.schedule.trading_day_today)} - trading-day-only
            {' '}{String(current.schedule.trading_day_only)} - refresh due {String(current.schedule.refresh_due)}
            {' '}- next refresh {formatIst(current.schedule.next_refresh_at)}
            {' '}- next premarket {formatIst(current.schedule.next_premarket_at)}
            {' '}- next intraday {formatIst(current.schedule.next_intraday_at)}
            {' '}- next EOD {formatIst(current.schedule.next_eod_at)}
            {' '}- next task {formatIst(current.schedule.next_task_at)}
          </p>
          <div className="news-toolbar">
            <InputField
              label="Scheduler operator"
              value={operator}
              maxLength={80}
              onChange={event => setOperator(event.target.value)}
            />
            <label className="news-check">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={event => setConfirmed(event.target.checked)}
              />
              Confirm explicit scheduler activation
            </label>
          </div>
          <div className="news-toolbar">
            <Button
              type="button"
              disabled={Boolean(busy) || !confirmed || (current.enabled && !current.paused)}
              onClick={() => void runControl('activate')}
            >
              Activate scheduler
            </Button>
            <Button
              type="button"
              disabled={Boolean(busy) || !current.enabled || current.paused}
              onClick={() => void runControl('pause')}
            >
              Pause scheduler
            </Button>
            <Button
              type="button"
              disabled={Boolean(busy) || !current.enabled || !current.paused}
              onClick={() => void runControl('resume')}
            >
              Resume scheduler
            </Button>
            <Button
              type="button"
              disabled={Boolean(busy) || !(current.enabled || current.paused)}
              onClick={() => void runControl('disable')}
            >
              Disable scheduler
            </Button>
            <Button
              type="button"
              disabled={Boolean(busy) || !current.enabled || current.paused}
              onClick={() => void runControl('tick')}
            >
              Run scheduler tick now
            </Button>
          </div>
          {error && <p role="alert" className="news-warning">{error}</p>}
          {message && <p role="status" className="news-muted">{message}</p>}
          {settingsDraft && (
            <details className="news-details">
              <summary>Edit scheduler settings</summary>
              <form className="news-filters" onSubmit={event => void saveSettings(event)}>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.refresh_enabled}
                    onChange={event => updateSetting('refresh_enabled', event.target.checked)}
                  />
                  Scheduled refresh enabled
                </label>
                <InputField
                  label="Refresh interval (minutes)"
                  type="number"
                  min="5"
                  max="240"
                  value={settingsDraft.refresh_interval_minutes}
                  onChange={event => updateSetting('refresh_interval_minutes', Number(event.target.value))}
                />
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.alerts_enabled}
                    onChange={event => updateSetting('alerts_enabled', event.target.checked)}
                  />
                  Dashboard alerts enabled
                </label>
                <InputField
                  label="Alert interval (minutes)"
                  type="number"
                  min="5"
                  max="240"
                  value={settingsDraft.alert_interval_minutes}
                  onChange={event => updateSetting('alert_interval_minutes', Number(event.target.value))}
                />
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.generate_reports}
                    onChange={event => updateSetting('generate_reports', event.target.checked)}
                  />
                  Generate scheduled reports
                </label>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.premarket_enabled}
                    onChange={event => updateSetting('premarket_enabled', event.target.checked)}
                  />
                  Premarket report enabled
                </label>
                <InputField
                  label="Premarket time (IST HH:MM)"
                  value={settingsDraft.premarket_time_ist}
                  onChange={event => updateSetting('premarket_time_ist', event.target.value)}
                />
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.intraday_enabled}
                    onChange={event => updateSetting('intraday_enabled', event.target.checked)}
                  />
                  Intraday report enabled
                </label>
                <InputField
                  label="Intraday interval (minutes)"
                  type="number"
                  min="5"
                  max="240"
                  value={settingsDraft.intraday_interval_minutes}
                  onChange={event => updateSetting('intraday_interval_minutes', Number(event.target.value))}
                />
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.eod_enabled}
                    onChange={event => updateSetting('eod_enabled', event.target.checked)}
                  />
                  EOD report enabled
                </label>
                <InputField
                  label="EOD time (IST HH:MM)"
                  value={settingsDraft.eod_time_ist}
                  onChange={event => updateSetting('eod_time_ist', event.target.value)}
                />
                <InputField
                  label="Market open time (IST HH:MM)"
                  value={settingsDraft.market_open_time_ist}
                  onChange={event => updateSetting('market_open_time_ist', event.target.value)}
                />
                <InputField
                  label="Market close time (IST HH:MM)"
                  value={settingsDraft.market_close_time_ist}
                  onChange={event => updateSetting('market_close_time_ist', event.target.value)}
                />
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={settingsDraft.trading_day_only}
                    onChange={event => updateSetting('trading_day_only', event.target.checked)}
                  />
                  Trading-day-only scheduling
                </label>
                <InputField
                  label="Audit retention (days)"
                  type="number"
                  min="1"
                  max="3650"
                  value={settingsDraft.audit_retention_days}
                  onChange={event => updateSetting('audit_retention_days', Number(event.target.value))}
                />
                <Button type="submit" disabled={Boolean(busy)}>Save scheduler settings</Button>
              </form>
            </details>
          )}
          <h3>Recent scheduler runs</h3>
          {current.recent_runs.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={['Task', 'Trigger', 'Status', 'Started', 'Finished', 'Error']}>
                {current.recent_runs.map(run => (
                  <tr key={run.run_id}>
                    <td>{run.task_type}</td>
                    <td>{run.trigger}</td>
                    <td>{run.status}</td>
                    <td>{formatIst(run.started_at)}</td>
                    <td>{formatIst(run.finished_at)}</td>
                    <td className={run.error ? 'news-warning' : 'news-muted'}>{run.error ?? '-'}</td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p className="news-muted">No scheduler runs recorded yet.</p>}
        </>
      )}
    </Card>
  );
}

function PermissionsCard({
  permissions,
  statusError,
  statusLoading,
}: {
  permissions?: NewsPermissions;
  statusError: string;
  statusLoading: boolean;
}) {
  return (
    <Card title="Provider permission matrix">
      <p>
        Code-owned permission review mirrored into SQLite. A provider can be used by scheduled live
        collection only when written permission for automated collection, excerpt storage and
        archival retention is verified. Manual refresh remains an explicit operator action.
      </p>
      {statusError && (
        <p role="alert" className="news-warning">
          Permission matrix unavailable: {statusError}
        </p>
      )}
      {statusLoading && !permissions && <p role="status">Loading provider permissions...</p>}
      {!statusLoading && !permissions && !statusError && (
        <p className="news-muted">Provider permission matrix is not available.</p>
      )}
      {permissions && (
        <>
          <p className="news-status-line">
            Checked {permissions.checked_at ?? '-'} - Scheduled collection ready
            {' '}{String(permissions.scheduled_collection_ready ?? false)} - Gate eligible
            {' '}{String(permissions.collection_gate.eligible)} - Verified providers
            {' '}{(permissions.verified_live_collection_provider_ids ?? []).join(', ') || 'none'}
          </p>
          <p className="news-muted">
            {permissions.collection_gate.reason} {permissions.collection_gate.next_action}
          </p>
          {(permissions.collection_gate.blocked_providers?.length ?? 0) > 0 && (
            <div className="news-conflicts" role="status" aria-label="Blocked providers">
              <strong>Blocked:</strong>{' '}
              {permissions.collection_gate.blocked_providers.map(provider => (
                <span key={provider.provider_id} className="news-badge news-badge-warn">
                  {provider.provider_id}: {provider.status ?? 'unverified'}
                </span>
              ))}
            </div>
          )}
          <div className="news-table-scroll">
            <DataTable columns={[
              'Provider', 'Review status', 'Automated collection', 'Scheduled archival',
              'Live collection allowed', 'Checked', 'Notes / next action', 'Terms',
            ]}>
              {permissions.providers.map(record => (
                <tr key={record.provider_id}>
                  <td>
                    <strong>{record.name}</strong>
                    <div className="news-muted">{record.provider_id}</div>
                  </td>
                  <td>{record.status}</td>
                  <td>{record.automated_collection}</td>
                  <td>{record.scheduled_archival}</td>
                  <td>
                    <span className={record.live_collection_allowed ? 'news-badge news-health-healthy' : 'news-badge news-badge-warn'}>
                      {String(record.live_collection_allowed)}
                    </span>
                  </td>
                  <td>{record.checked_at ?? '-'}</td>
                  <td>
                    {record.notes}
                    {record.next_action && <div className="news-muted">{record.next_action}</div>}
                  </td>
                  <td>
                    {record.terms_url
                      ? <a href={record.terms_url} target="_blank" rel="noopener noreferrer">terms</a>
                      : '-'}
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
          {permissions.disclosure && <p className="news-muted">{permissions.disclosure}</p>}
        </>
      )}
    </Card>
  );
}

function AlertsCard({
  reloadToken,
  onReloadStatus,
}: {
  reloadToken: number;
  onReloadStatus: () => void;
}) {
  const [data, setData] = useState<NewsAlertsResponse | undefined>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [actionError, setActionError] = useState('');
  const [prefsDraft, setPrefsDraft] = useState<NewsAlertPreferences | undefined>();

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams({ limit: '50' });
    if (statusFilter) params.set('status', statusFilter);
    setLoading(true);
    void getJson<NewsAlertsResponse>(
      `/api/news/alerts?${params.toString()}`,
      AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    ).then(body => {
      if (!lifetime.signal.aborted) {
        setData(body);
        setPrefsDraft(body.preferences);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(errorMessage(cause, 'Could not load dashboard alerts.'));
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setLoading(false);
    });
    return () => lifetime.abort();
  }, [reloadToken, statusFilter]);

  async function evaluateAlerts() {
    setBusy('evaluate');
    setMessage('');
    setActionError('');
    try {
      const result = await postJson<Record<string, unknown>>('/api/news/alerts/evaluate');
      setMessage(
        `Alerts evaluated: enabled ${String(result.enabled ?? true)}, scanned ${String(result.scanned_events ?? 0)}, created ${String(result.created_count ?? 0)}, updated ${String(result.updated_count ?? 0)}, unread ${String((result.counts as Record<string, unknown> | undefined)?.unread ?? 0)}.`,
      );
      onReloadStatus();
    } catch (cause) {
      setActionError(errorMessage(cause, 'Could not evaluate alerts.'));
    } finally {
      setBusy('');
    }
  }

  async function setAlertStatus(alert: NewsAlert, action: 'ack' | 'dismiss' | 'reopen') {
    setBusy(`${action}:${alert.alert_id}`);
    setMessage('');
    setActionError('');
    try {
      await postJson<Record<string, unknown>>(
        `/api/news/alerts/${encodeURIComponent(alert.alert_id)}/${action}`,
      );
      const label = action === 'ack' ? 'acknowledged' : action === 'dismiss' ? 'dismissed' : 'reopened';
      setMessage(`Alert ${alert.alert_id} ${label}.`);
      onReloadStatus();
    } catch (cause) {
      setActionError(errorMessage(cause, `Could not update alert ${alert.alert_id}.`));
    } finally {
      setBusy('');
    }
  }

  async function savePreferences(event: FormEvent) {
    event.preventDefault();
    if (!prefsDraft) return;
    setBusy('preferences');
    setMessage('');
    setActionError('');
    try {
      const result = await postJson<Record<string, unknown>>('/api/news/alerts/preferences', prefsDraft);
      const preferences = result.preferences as NewsAlertPreferences | undefined;
      if (preferences) setPrefsDraft(preferences);
      setMessage('Alert preferences saved. Alerts remain dashboard-only.');
      onReloadStatus();
    } catch (cause) {
      setActionError(errorMessage(cause, 'Could not save alert preferences.'));
    } finally {
      setBusy('');
    }
  }

  function updatePref<K extends keyof NewsAlertPreferences>(key: K, value: NewsAlertPreferences[K]) {
    setPrefsDraft(previous => (previous ? { ...previous, [key]: value } : previous));
  }

  return (
    <Card title="Dashboard alert center">
      <p>
        Dashboard-only alerts for material events, symbol conflicts, watched symbols and provider
        failures. Duplicate alerts are suppressed by dedupe key. No email, SMS, push, webhook or
        broker notification is ever sent, and alerts never trigger orders.
      </p>
      {error && (
        <p role="alert" className="news-warning">Alerts unavailable: {error}</p>
      )}
      {loading && !data && !error && <p role="status">Loading dashboard alerts...</p>}
      {data && (
        <>
          <dl className="news-metric-grid">
            <Metric label="Total alerts">{data.counts.total}</Metric>
            <Metric label="Unread alerts">{data.counts.unread}</Metric>
            <Metric label="Acknowledged alerts">{data.counts.acknowledged}</Metric>
            <Metric label="Dismissed alerts">{data.counts.dismissed}</Metric>
          </dl>
          <p className="news-muted">
            External notifications: {data.external_notifications ?? 'disabled_dashboard_only'} -
            Shown {data.count} alert(s).
          </p>
          <div className="news-toolbar">
            <label>Alert status filter
              <Select value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
                <option value="">All statuses</option>
                <option value="unread">Unread</option>
                <option value="acknowledged">Acknowledged</option>
                <option value="dismissed">Dismissed</option>
              </Select>
            </label>
            <Button type="button" disabled={Boolean(busy)} onClick={() => void evaluateAlerts()}>
              Evaluate alerts now
            </Button>
            <span className="news-muted" role="status">{message}</span>
          </div>
          {actionError && <p role="alert" className="news-warning">{actionError}</p>}
          {data.alerts.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Severity', 'Status', 'Type', 'Symbol', 'Alert', 'Source', 'Seen', 'Actions',
              ]}>
                {data.alerts.map(alert => (
                  <tr key={alert.alert_id}>
                    <td>
                      <span className={alert.severity === 'high' ? 'news-badge news-badge-warn' : 'news-badge'}>
                        {alert.severity}
                      </span>
                    </td>
                    <td>{alert.status}</td>
                    <td>{alert.alert_type}</td>
                    <td>{alert.symbol ?? '-'}</td>
                    <td className="news-headline-cell">
                      <strong>{alert.title}</strong>
                      <div className="news-muted">{alert.message}</div>
                      <div className="news-muted">
                        Occurrences {alert.occurrence_count} - dedupe {alert.dedupe_key}
                      </div>
                    </td>
                    <td>
                      {alert.source_url
                        ? <a href={alert.source_url} target="_blank" rel="noopener noreferrer">{alert.source_name || 'source'}</a>
                        : (alert.source_name || '-')}
                    </td>
                    <td>
                      <div>First {formatIst(alert.first_seen_at)}</div>
                      <div className="news-muted">Last {formatIst(alert.last_seen_at)}</div>
                    </td>
                    <td>
                      <div className="news-row-actions">
                        <Button
                          type="button"
                          aria-label={`Acknowledge alert ${alert.alert_id}`}
                          disabled={Boolean(busy) || alert.status === 'acknowledged'}
                          onClick={() => void setAlertStatus(alert, 'ack')}
                        >
                          Acknowledge
                        </Button>
                        <Button
                          type="button"
                          aria-label={`Dismiss alert ${alert.alert_id}`}
                          disabled={Boolean(busy) || alert.status === 'dismissed'}
                          onClick={() => void setAlertStatus(alert, 'dismiss')}
                        >
                          Dismiss
                        </Button>
                        <Button
                          type="button"
                          aria-label={`Reopen alert ${alert.alert_id}`}
                          disabled={Boolean(busy) || alert.status === 'unread'}
                          onClick={() => void setAlertStatus(alert, 'reopen')}
                        >
                          Reopen
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p className="news-muted">No stored alerts match the current filter.</p>}
          {prefsDraft && (
            <details className="news-details">
              <summary>Alert preferences</summary>
              <form className="news-filters" onSubmit={event => void savePreferences(event)}>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={prefsDraft.enabled}
                    onChange={event => updatePref('enabled', event.target.checked)}
                  />
                  Dashboard alerts enabled
                </label>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={prefsDraft.event_alerts_enabled}
                    onChange={event => updatePref('event_alerts_enabled', event.target.checked)}
                  />
                  Event impact alerts
                </label>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={prefsDraft.conflict_alerts_enabled}
                    onChange={event => updatePref('conflict_alerts_enabled', event.target.checked)}
                  />
                  Conflict alerts
                </label>
                <label className="news-check">
                  <input
                    type="checkbox"
                    checked={prefsDraft.provider_alerts_enabled}
                    onChange={event => updatePref('provider_alerts_enabled', event.target.checked)}
                  />
                  Provider failure alerts
                </label>
                <InputField
                  label="Minimum impact score"
                  type="number"
                  min="1"
                  max="100"
                  value={prefsDraft.min_impact_score}
                  onChange={event => updatePref('min_impact_score', Number(event.target.value))}
                />
                <InputField
                  label="High severity impact score"
                  type="number"
                  min="1"
                  max="100"
                  value={prefsDraft.high_severity_impact_score}
                  onChange={event => updatePref('high_severity_impact_score', Number(event.target.value))}
                />
                <InputField
                  label="Minimum materiality"
                  type="number"
                  min="0"
                  max="1"
                  step="0.05"
                  value={prefsDraft.min_materiality}
                  onChange={event => updatePref('min_materiality', Number(event.target.value))}
                />
                <InputField
                  label="Negative materiality threshold"
                  type="number"
                  min="0"
                  max="1"
                  step="0.05"
                  value={prefsDraft.negative_materiality_threshold}
                  onChange={event => updatePref('negative_materiality_threshold', Number(event.target.value))}
                />
                <InputField
                  label="Conflict minimum event count"
                  type="number"
                  min="2"
                  max="20"
                  value={prefsDraft.conflict_min_event_count}
                  onChange={event => updatePref('conflict_min_event_count', Number(event.target.value))}
                />
                <InputField
                  label="Scan window (hours)"
                  type="number"
                  min="1"
                  max="168"
                  value={prefsDraft.scan_window_hours}
                  onChange={event => updatePref('scan_window_hours', Number(event.target.value))}
                />
                <InputField
                  label="Maximum scan events"
                  type="number"
                  min="10"
                  max="2000"
                  value={prefsDraft.max_scan_events}
                  onChange={event => updatePref('max_scan_events', Number(event.target.value))}
                />
                <InputField
                  label="Maximum alerts per scan"
                  type="number"
                  min="1"
                  max="200"
                  value={prefsDraft.max_alerts_per_scan}
                  onChange={event => updatePref('max_alerts_per_scan', Number(event.target.value))}
                />
                <InputField
                  label="Watched symbols (comma-separated)"
                  value={prefsDraft.watched_symbols.join(', ')}
                  onChange={event => updatePref(
                    'watched_symbols',
                    event.target.value.split(',').map(item => item.trim().toUpperCase()).filter(Boolean),
                  )}
                />
                <InputField
                  label="Muted symbols (comma-separated)"
                  value={prefsDraft.muted_symbols.join(', ')}
                  onChange={event => updatePref(
                    'muted_symbols',
                    event.target.value.split(',').map(item => item.trim().toUpperCase()).filter(Boolean),
                  )}
                />
                <Button type="submit" disabled={Boolean(busy)}>Save alert preferences</Button>
              </form>
            </details>
          )}
        </>
      )}
    </Card>
  );
}

function ReportDetailPanel({ detail }: { detail: NewsReportDetail }) {
  const counts = detail.payload?.counts;
  const symbols = detail.payload?.symbols ?? [];
  const topEvents = detail.payload?.top_events ?? [];
  return (
    <div className="news-explanation" aria-label="Selected report detail">
      <h3>{detail.title}</h3>
      <p className="news-muted">
        Report {detail.report_id} - {detail.report_type} - session {detail.session_date} - generated
        {' '}{formatIst(detail.generated_at)} - as of {formatIst(detail.as_of)} - trigger {detail.trigger}
      </p>
      <p className="news-muted">
        Window {detail.payload?.window_start} to {detail.payload?.window_end}
        {' '}({formatNumber(detail.payload?.window_hours)}h) - look-ahead safe
        {' '}{String(detail.payload?.look_ahead_safe ?? false)} - triggers provider requests
        {' '}{String(detail.payload?.triggers_provider_requests ?? false)}
      </p>
      {counts && (
        <dl className="news-metric-grid">
          <Metric label="Report events">{counts.events}</Metric>
          <Metric label="Symbols matched">{counts.symbols_matched}</Metric>
          <Metric label="Positive">{counts.positive}</Metric>
          <Metric label="Negative">{counts.negative}</Metric>
          <Metric label="Neutral">{counts.neutral}</Metric>
          <Metric label="Mixed">{counts.mixed ?? 0}</Metric>
        </dl>
      )}
      {symbols.length > 0 && (
        <div className="news-table-scroll">
          <DataTable columns={[
            'Symbol', 'Events', 'Positive', 'Negative', 'Net signed', 'Gross impact',
            'Conflict', 'Heuristic confidence',
          ]}>
            {symbols.map(item => (
              <tr key={String(item.symbol)}>
                <td><strong>{String(item.symbol)}</strong></td>
                <td>{String(item.event_count ?? 0)}</td>
                <td>{String(item.positive_event_count ?? 0)}</td>
                <td>{String(item.negative_event_count ?? 0)}</td>
                <td>{formatSigned(Number(item.net_signed_score ?? 0))}</td>
                <td>{formatNumber(Number(item.gross_impact_score ?? 0))}</td>
                <td>{item.conflict_detected ? 'detected' : 'none'}</td>
                <td>{formatNumber(Number(item.heuristic_confidence ?? 0))}</td>
              </tr>
            ))}
          </DataTable>
        </div>
      )}
      {topEvents.length > 0 && (
        <>
          <h3>Top events in report</h3>
          <div className="news-table-scroll">
            <DataTable columns={[
              'Published', 'Source', 'Headline', 'Category', 'Sentiment', 'Materiality',
              'Impact', 'Signed', 'Symbols', 'Revisions reverted',
            ]}>
              {topEvents.map(item => (
                <tr key={String(item.event_id)}>
                  <td>{formatIst(item.published_at)}</td>
                  <td>{String(item.source_name ?? '-')}</td>
                  <td className="news-headline-cell">
                    {item.url
                      ? <a href={String(item.url)} target="_blank" rel="noopener noreferrer">{String(item.title ?? '')}</a>
                      : <strong>{String(item.title ?? '')}</strong>}
                  </td>
                  <td>{String(item.category ?? '-')}</td>
                  <td>{String(item.sentiment ?? '-')}</td>
                  <td>{formatNumber(Number(item.materiality ?? 0))}</td>
                  <td>{formatNumber(Number(item.impact_score ?? 0))}</td>
                  <td>{formatSigned(Number(item.signed_score ?? 0))}</td>
                  <td>{((item.symbols ?? item.matches ?? []) as Array<Record<string, unknown>>)
                    .map(match => String(match.symbol ?? ''))
                    .filter(Boolean)
                    .join(', ') || '-'}</td>
                  <td>{String(item.corrections_applied ?? 0)}</td>
                </tr>
              ))}
            </DataTable>
          </div>
        </>
      )}
      <details className="news-details">
        <summary>Markdown export</summary>
        <pre className="news-pre">{detail.markdown ?? ''}</pre>
      </details>
      <details className="news-details">
        <summary>HTML export preview</summary>
        <iframe
          title="HTML report preview"
          className="news-html-preview"
          sandbox=""
          srcDoc={detail.html ?? ''}
        />
      </details>
      <details className="news-details">
        <summary>Structured JSON payload</summary>
        <pre className="news-pre">{JSON.stringify(detail.payload ?? {}, null, 2)}</pre>
      </details>
      {detail.payload?.look_ahead_guard && (
        <p className="news-muted">{detail.payload.look_ahead_guard}</p>
      )}
    </div>
  );
}

function ReportsCard({
  latestReports,
  reloadToken,
  onReloadStatus,
}: {
  latestReports?: Record<string, NewsReportSummary | null>;
  reloadToken: number;
  onReloadStatus: () => void;
}) {
  const [data, setData] = useState<NewsReportsResponse | undefined>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [listKey, setListKey] = useState(0);
  const [reportType, setReportType] = useState('premarket');
  const [asOf, setAsOf] = useState('');
  const [windowHours, setWindowHours] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [actionError, setActionError] = useState('');
  const [detail, setDetail] = useState<NewsReportDetail | undefined>();
  const [detailError, setDetailError] = useState('');
  const [detailLoading, setDetailLoading] = useState(false);

  useEffect(() => {
    const lifetime = new AbortController();
    setLoading(true);
    void getJson<NewsReportsResponse>(
      '/api/news/reports?limit=20',
      AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    ).then(body => {
      if (!lifetime.signal.aborted) {
        setData(body);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(errorMessage(cause, 'Could not load stored news reports.'));
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setLoading(false);
    });
    return () => lifetime.abort();
  }, [reloadToken, listKey]);

  async function generateReport(event: FormEvent) {
    event.preventDefault();
    setBusy('generate');
    setMessage('');
    setActionError('');
    try {
      const payload: Record<string, unknown> = { report_type: reportType };
      if (asOf.trim()) {
        const parsed = new Date(asOf);
        if (Number.isNaN(parsed.getTime())) throw new Error('Report as-of timestamp is invalid.');
        payload.as_of = parsed.toISOString();
      }
      if (windowHours.trim()) {
        const value = Number(windowHours);
        if (!Number.isFinite(value) || value < 1 || value > 720) {
          throw new Error('Report window must be between 1 and 720 hours.');
        }
        payload.window_hours = value;
      }
      const result = await postJson<NewsReportDetail>('/api/news/reports/generate', payload);
      setDetail(result);
      setDetailError('');
      setMessage(`Generated ${result.report_type} report ${result.report_id}.`);
      setListKey(previous => previous + 1);
      onReloadStatus();
    } catch (cause) {
      setActionError(errorMessage(cause, 'Could not generate news report.'));
    } finally {
      setBusy('');
    }
  }

  async function viewReport(reportId: string) {
    setDetailLoading(true);
    setDetailError('');
    try {
      const result = await getJson<NewsReportDetail>(
        `/api/news/reports/${encodeURIComponent(reportId)}`,
        AbortSignal.timeout(8000),
      );
      setDetail(result);
    } catch (cause) {
      setDetailError(errorMessage(cause, 'Could not load news report.'));
    } finally {
      setDetailLoading(false);
    }
  }

  return (
    <Card title="Automated news reports">
      <p>
        Point-in-time-safe pre-market briefings, intraday summaries and end-of-day reports generated
        from stored events only. Reports never contact providers, revert corrections observed after
        as-of, and are stored with HTML, Markdown and structured JSON exports.
      </p>
      {latestReports && (
        <ul className="news-evidence-list" aria-label="Latest saved reports">
          {REPORT_TYPES.map(type => {
            const summary = latestReports[type];
            return (
              <li key={type}>
                Latest {type}: {summary
                  ? `${summary.title} (${summary.session_date}, generated ${formatIst(summary.generated_at)})`
                  : 'none stored'}
              </li>
            );
          })}
        </ul>
      )}
      <form className="news-filters" onSubmit={event => void generateReport(event)}>
        <label>Report type
          <Select value={reportType} onChange={event => setReportType(event.target.value)}>
            <option value="premarket">Pre-market briefing</option>
            <option value="intraday">Intraday summary</option>
            <option value="eod">End-of-day report</option>
          </Select>
        </label>
        <InputField
          label="Report as-of (local time, optional)"
          type="datetime-local"
          value={asOf}
          onChange={event => setAsOf(event.target.value)}
        />
        <InputField
          label="Report window (hours, optional)"
          type="number"
          min="1"
          max="720"
          value={windowHours}
          onChange={event => setWindowHours(event.target.value)}
        />
        <Button type="submit" disabled={Boolean(busy)}>
          {busy === 'generate' ? 'Generating report...' : 'Generate report'}
        </Button>
      </form>
      {actionError && <p role="alert" className="news-warning">{actionError}</p>}
      {message && <p role="status" className="news-muted">{message}</p>}
      {error && <p role="alert" className="news-warning">Reports unavailable: {error}</p>}
      {loading && !data && !error && <p role="status">Loading stored reports...</p>}
      {data && data.reports.length > 0 ? (
        <div className="news-table-scroll">
          <DataTable columns={[
            'Type', 'Title', 'Session date', 'Generated', 'As of', 'Trigger', 'Symbols', 'Actions',
          ]}>
            {data.reports.map(report => (
              <tr key={report.report_id}>
                <td>{report.report_type}</td>
                <td>{report.title}</td>
                <td>{report.session_date}</td>
                <td>{formatIst(report.generated_at)}</td>
                <td>{formatIst(report.as_of)}</td>
                <td>{report.trigger}</td>
                <td>{report.symbols.join(', ') || '-'}</td>
                <td>
                  <Button
                    type="button"
                    aria-label={`View report ${report.report_id}`}
                    onClick={() => void viewReport(report.report_id)}
                  >
                    View
                  </Button>
                </td>
              </tr>
            ))}
          </DataTable>
        </div>
      ) : (data && !loading ? (
        <p className="news-muted">No automated news reports have been stored yet.</p>
      ) : null)}
      {detailLoading && <p role="status">Loading report detail...</p>}
      {detailError && <p role="alert" className="news-warning">{detailError}</p>}
      {detail && <ReportDetailPanel detail={detail} />}
    </Card>
  );
}

function QualityMetricsBlock({ evaluation }: { evaluation: NewsQualityEvaluation }) {
  const metrics = evaluation.metrics;
  if (!metrics) {
    return <p className="news-muted">{evaluation.note ?? 'No independently confirmed human labels exist yet.'}</p>;
  }
  const classificationTable = (
    name: string,
    block: NewsQualityEvaluation['metrics'] extends null ? never : NonNullable<NewsQualityEvaluation['metrics']>['sentiment'],
  ) => (
    <>
      <h3>{name} quality metrics</h3>
      <p className="news-muted">
        Accuracy {formatNumber(block.accuracy, 4)} - Macro F1 {formatNumber(block.macro_f1, 4)} -
        Labels {block.label_count} - Correct {block.correct}
      </p>
      <div className="news-table-scroll">
        <DataTable columns={['Class', 'Precision', 'Recall', 'F1', 'Support', 'Predicted']}>
          {Object.entries(block.per_class).map(([label, values]) => (
            <tr key={label}>
              <td>{label}</td>
              <td>{formatNumber(values.precision, 4)}</td>
              <td>{formatNumber(values.recall, 4)}</td>
              <td>{formatNumber(values.f1, 4)}</td>
              <td>{values.support}</td>
              <td>{values.predicted}</td>
            </tr>
          ))}
        </DataTable>
      </div>
      <details className="news-details">
        <summary>{name} confusion matrix</summary>
        <pre className="news-pre">{JSON.stringify(block.confusion_matrix, null, 2)}</pre>
      </details>
    </>
  );
  return (
    <>
      {classificationTable('Sentiment', metrics.sentiment)}
      {classificationTable('Category', metrics.category)}
      <h3>Materiality error metrics</h3>
      <dl className="news-metric-grid">
        <Metric label="Materiality MAE">{formatNumber(metrics.materiality.mae, 4)}</Metric>
        <Metric label="Max absolute error">{formatNumber(metrics.materiality.max_absolute_error, 4)}</Metric>
        <Metric label="Within 0.2 rate">{formatNumber(metrics.materiality.within_0_2_rate, 4)}</Metric>
        <Metric label="Within 0.2 count">{metrics.materiality.within_0_2_count}</Metric>
      </dl>
    </>
  );
}

function QualityCard({
  categories,
  sentiments,
}: {
  categories: string[];
  sentiments: string[];
}) {
  const [evaluation, setEvaluation] = useState<NewsQualityEvaluation | undefined>();
  const [evalLoading, setEvalLoading] = useState(true);
  const [evalError, setEvalError] = useState('');
  const [labeler, setLabeler] = useState('operator');
  const [queue, setQueue] = useState<NewsQualityQueueResponse | undefined>();
  const [queueLoading, setQueueLoading] = useState(false);
  const [queueError, setQueueError] = useState('');
  const [selected, setSelected] = useState<NewsQualityQueueEvent | undefined>();
  const [humanSentiment, setHumanSentiment] = useState('');
  const [humanCategory, setHumanCategory] = useState('');
  const [humanMateriality, setHumanMateriality] = useState('0.5');
  const [notes, setNotes] = useState('');
  const [independentConfirmed, setIndependentConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [message, setMessage] = useState('');
  const [submitResult, setSubmitResult] = useState<NewsQualityLabelResult | undefined>();
  const [labels, setLabels] = useState<Array<Record<string, unknown>> | undefined>();
  const [labelsError, setLabelsError] = useState('');
  const [labelsLoading, setLabelsLoading] = useState(false);

  async function loadEvaluation(signal?: AbortSignal) {
    setEvalLoading(true);
    try {
      const result = await getJson<NewsQualityEvaluation>(
        '/api/news/quality/evaluation',
        signal ?? AbortSignal.timeout(8000),
      );
      setEvaluation(result);
      setEvalError('');
    } catch (cause) {
      if (!signal?.aborted) setEvalError(errorMessage(cause, 'Could not load quality evaluation.'));
    } finally {
      if (!signal?.aborted) setEvalLoading(false);
    }
  }

  useEffect(() => {
    const lifetime = new AbortController();
    void loadEvaluation(AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]));
    return () => lifetime.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function loadQueue(targetLabeler?: string) {
    const value = (targetLabeler ?? labeler).trim();
    if (!value) {
      setQueueError('Enter a labeler identifier before loading the labeling queue.');
      return;
    }
    setQueueLoading(true);
    setQueueError('');
    try {
      const result = await getJson<NewsQualityQueueResponse>(
        `/api/news/quality/queue?labeler=${encodeURIComponent(value)}&limit=20`,
        AbortSignal.timeout(8000),
      );
      setQueue(result);
    } catch (cause) {
      setQueueError(errorMessage(cause, 'Could not load the labeling queue.'));
    } finally {
      setQueueLoading(false);
    }
  }

  async function submitLabel(event: FormEvent) {
    event.preventDefault();
    if (!selected) {
      setSubmitError('Select an event from the labeling queue first.');
      return;
    }
    if (!humanSentiment || !humanCategory) {
      setSubmitError('Choose a human sentiment and category.');
      return;
    }
    const materiality = Number(humanMateriality);
    if (!Number.isFinite(materiality) || materiality < 0 || materiality > 1) {
      setSubmitError('Human materiality must be between 0 and 1.');
      return;
    }
    if (!independentConfirmed) {
      setSubmitError('Confirm the label was made independently without viewing algorithm predictions.');
      return;
    }
    setSubmitting(true);
    setSubmitError('');
    setMessage('');
    try {
      const result = await postJson<NewsQualityLabelResult>('/api/news/quality/labels', {
        event_id: selected.event_id,
        labeler: labeler.trim(),
        human_sentiment: humanSentiment,
        human_category: humanCategory,
        human_materiality: materiality,
        notes: notes.trim(),
        independent_confirmed: true,
      });
      setSubmitResult(result);
      setMessage(`Label ${result.label.label_id} submitted and stored for offline evaluation.`);
      setSelected(undefined);
      setHumanSentiment('');
      setHumanCategory('');
      setHumanMateriality('0.5');
      setNotes('');
      setIndependentConfirmed(false);
      await loadEvaluation();
      if (queue) await loadQueue(labeler);
    } catch (cause) {
      setSubmitError(errorMessage(cause, 'Could not submit quality label.'));
    } finally {
      setSubmitting(false);
    }
  }

  async function loadLabels() {
    setLabelsLoading(true);
    setLabelsError('');
    try {
      const result = await getJson<{ count: number; labels: Array<Record<string, unknown>> }>(
        '/api/news/quality/labels?limit=50',
        AbortSignal.timeout(8000),
      );
      setLabels(result.labels);
    } catch (cause) {
      setLabelsError(errorMessage(cause, 'Could not load stored quality labels.'));
    } finally {
      setLabelsLoading(false);
    }
  }

  return (
    <Card title="Human quality evaluation">
      <p>
        Blind human labeling workflow for evaluating deterministic classification. The queue hides
        every algorithm prediction field; metrics are computed only from labels explicitly
        confirmed as independent. Labeling is offline evaluation evidence only and never affects
        strategies, PAPER signals, risk limits or orders.
      </p>
      {evalError && (
        <p role="alert" className="news-warning">Quality evaluation unavailable: {evalError}</p>
      )}
      {evalLoading && !evaluation && !evalError && <p role="status">Loading quality evaluation...</p>}
      {evaluation && (
        <>
          <dl className="news-metric-grid">
            <Metric label="Metrics available">{String(evaluation.metrics_available)}</Metric>
            <Metric label="Eligible independent labels">{evaluation.eligible_label_count}</Metric>
            <Metric label="Stored labels">{evaluation.stored_label_count ?? 0}</Metric>
            <Metric label="Recommended labels">{evaluation.recommended_independent_labels ?? '-'}</Metric>
          </dl>
          {evaluation.small_sample_warning && (
            <p className="news-warning">
              Small sample warning: collect at least {evaluation.recommended_independent_labels ?? 30}
              {' '}independent labels before interpreting metrics.
            </p>
          )}
          <p className="news-muted">
            Distinct labelers: {(evaluation.distinct_labelers ?? []).join(', ') || 'none'}
          </p>
          <QualityMetricsBlock evaluation={evaluation} />
          {!!evaluation.disclosures?.length && (
            <ul className="news-disclosures">
              {evaluation.disclosures.map((line, index) => <li key={index}>{line}</li>)}
            </ul>
          )}
          {evaluation.metrics_available && (
            <p className="news-muted">
              Note: {evaluation.note ?? 'Metrics computed from independently confirmed human labels.'}
            </p>
          )}
        </>
      )}

      <h3>Blind labeling queue</h3>
      <div className="news-toolbar">
        <InputField
          label="Quality labeler"
          value={labeler}
          maxLength={80}
          onChange={event => setLabeler(event.target.value)}
        />
        <Button type="button" disabled={queueLoading} onClick={() => void loadQueue()}>
          {queueLoading ? 'Loading queue...' : 'Load labeling queue'}
        </Button>
        <Button type="button" disabled={labelsLoading} onClick={() => void loadLabels()}>
          {labelsLoading ? 'Loading labels...' : 'Load recent labels'}
        </Button>
        <span className="news-muted" role="status">{message}</span>
      </div>
      {queueError && <p role="alert" className="news-warning">{queueError}</p>}
      {queue && (
        <>
          <p className="news-status-line">
            Labeler {queue.labeler} - algorithm predictions hidden
            {' '}{String(queue.algorithm_predictions_hidden)} - pending {queue.pending_count} -
            {' '}shown {queue.count}
          </p>
          <p className="news-muted">{queue.labeling_instructions}</p>
          <p className="news-muted">
            Hidden fields: {(queue.hidden_prediction_fields ?? []).join(', ')}
          </p>
          {queue.events.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={['Published', 'Source', 'Headline and excerpt', 'First observed', 'Select']}>
                {queue.events.map(item => (
                  <tr key={item.event_id}>
                    <td>{formatIst(item.published_at)}</td>
                    <td>{item.source_name}</td>
                    <td className="news-headline-cell">
                      <strong>{item.title}</strong>
                      {item.summary && <p className="news-summary">{item.summary}</p>}
                    </td>
                    <td>{formatIst(item.first_observed_at)}</td>
                    <td>
                      <Button
                        type="button"
                        aria-label={`Select event ${item.event_id} for labeling`}
                        onClick={() => {
                          setSelected(item);
                          setSubmitError('');
                          setSubmitResult(undefined);
                        }}
                      >
                        Label event
                      </Button>
                    </td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p className="news-muted">No unlabeled primary events remain for this labeler.</p>}
        </>
      )}
      {selected && (
        <form className="news-label-form" onSubmit={event => void submitLabel(event)}>
          <h3>Label event {selected.event_id}</h3>
          <p className="news-muted">
            {selected.source_name} - {formatIst(selected.published_at)}
          </p>
          <p><strong>{selected.title}</strong></p>
          {selected.summary && <p className="news-summary">{selected.summary}</p>}
          <div className="news-filters">
            <label>Human sentiment
              <Select value={humanSentiment} onChange={event => setHumanSentiment(event.target.value)}>
                <option value="">Select sentiment</option>
                {sentiments.map(item => <option key={item} value={item}>{item}</option>)}
              </Select>
            </label>
            <label>Human category
              <Select value={humanCategory} onChange={event => setHumanCategory(event.target.value)}>
                <option value="">Select category</option>
                {categories.map(item => <option key={item} value={item}>{item}</option>)}
              </Select>
            </label>
            <InputField
              label="Human materiality (0 to 1)"
              type="number"
              min="0"
              max="1"
              step="0.05"
              value={humanMateriality}
              onChange={event => setHumanMateriality(event.target.value)}
            />
            <InputField
              label="Human label notes (optional)"
              value={notes}
              maxLength={500}
              onChange={event => setNotes(event.target.value)}
            />
            <label className="news-check">
              <input
                type="checkbox"
                checked={independentConfirmed}
                onChange={event => setIndependentConfirmed(event.target.checked)}
              />
              I confirm this label was made independently without viewing algorithm predictions
            </label>
            <Button type="submit" disabled={submitting || !independentConfirmed}>
              {submitting ? 'Submitting label...' : 'Submit independent label'}
            </Button>
          </div>
        </form>
      )}
      {submitError && <p role="alert" className="news-warning">{submitError}</p>}
      {submitResult && (
        <div className="news-explanation" aria-label="Submitted label evaluation">
          <h3>Submitted label comparison</h3>
          <p>
            Algorithm predictions revealed: {String(submitResult.algorithm_predictions_revealed)} -
            sentiment match {String(submitResult.agreement.sentiment_match)} - category match
            {' '}{String(submitResult.agreement.category_match)} - materiality absolute error
            {' '}{formatNumber(submitResult.agreement.materiality_absolute_error, 4)}
          </p>
          <p className="news-muted">
            Human sentiment {submitResult.label.human_sentiment} vs algorithm
            {' '}{submitResult.label.algorithm_sentiment}; human category
            {' '}{submitResult.label.human_category} vs algorithm
            {' '}{submitResult.label.algorithm_category}; human materiality
            {' '}{formatNumber(submitResult.label.human_materiality)} vs algorithm
            {' '}{formatNumber(submitResult.label.algorithm_materiality)}.
          </p>
          <p className="news-muted">{submitResult.trading_disclosure}</p>
        </div>
      )}
      {labelsError && <p role="alert" className="news-warning">{labelsError}</p>}
      {labels && (
        <>
          <h3>Recent stored quality labels ({labels.length})</h3>
          {labels.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Labeler', 'Event', 'Human sentiment', 'Algorithm sentiment', 'Human category',
                'Algorithm category', 'Human materiality', 'Algorithm materiality',
                'Independent confirmed', 'Labeled',
              ]}>
                {labels.map(label => (
                  <tr key={String(label.label_id)}>
                    <td>{String(label.labeler ?? '-')}</td>
                    <td>{String(label.event_id ?? '-')}</td>
                    <td>{String(label.human_sentiment ?? '-')}</td>
                    <td>{String(label.algorithm_sentiment ?? '-')}</td>
                    <td>{String(label.human_category ?? '-')}</td>
                    <td>{String(label.algorithm_category ?? '-')}</td>
                    <td>{formatNumber(Number(label.human_materiality ?? 0))}</td>
                    <td>{formatNumber(Number(label.algorithm_materiality ?? 0))}</td>
                    <td>{String(label.independent_confirmed ?? false)}</td>
                    <td>{formatIst(String(label.labeled_at ?? ''))}</td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p className="news-muted">No quality labels have been stored yet.</p>}
        </>
      )}
    </Card>
  );
}

function TradingResearchCard({ categories }: { categories: string[] }) {
  const [symbol, setSymbol] = useState('');
  const [decisionTime, setDecisionTime] = useState(() => toLocalInputValue(new Date()));
  const [phase, setPhase] = useState('pre_entry');
  const [windowHours, setWindowHours] = useState('');
  const [preEntryHours, setPreEntryHours] = useState('');
  const [duringPositionHours, setDuringPositionHours] = useState('');
  const [preExitHours, setPreExitHours] = useState('');
  const [result, setResult] = useState<NewsTradingResearchContext | undefined>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const categoriesList = categories;

  async function runContext(event: FormEvent) {
    event.preventDefault();
    setError('');
    setLoading(true);
    setResult(undefined);
    try {
      if (!symbol.trim()) throw new Error('Enter an NSE symbol.');
      if (!decisionTime.trim()) throw new Error('Enter a decision time.');
      const parsed = new Date(decisionTime);
      if (Number.isNaN(parsed.getTime())) throw new Error('Decision time is invalid.');
      const params = new URLSearchParams({
        symbol: symbol.trim().toUpperCase(),
        decision_time: parsed.toISOString(),
        phase,
      });
      const addOptionalHours = (key: string, raw: string, label: string) => {
        if (!raw.trim()) return;
        const value = Number(raw);
        if (!Number.isFinite(value) || value < 0.5 || value > 720) {
          throw new Error(`${label} must be between 0.5 and 720 hours.`);
        }
        params.set(key, String(value));
      };
      addOptionalHours('window_hours', windowHours, 'Window override');
      addOptionalHours('pre_entry_hours', preEntryHours, 'Pre-entry window');
      addOptionalHours('during_position_hours', duringPositionHours, 'During-position window');
      addOptionalHours('pre_exit_hours', preExitHours, 'Pre-exit window');
      const body = await getJson<NewsTradingResearchContext>(
        `/api/news/trading-research/context?${params.toString()}`,
        AbortSignal.timeout(10000),
      );
      setResult(body);
    } catch (cause) {
      setError(errorMessage(cause, 'Could not load trading research decision context.'));
    } finally {
      setLoading(false);
    }
  }

  return (
    <Card title="Trading research decision context">
      <p>
        Isolated read-only research interface for pre-entry, during-position and pre-exit news
        context. It is advisory context only: it is never connected to strategies or PAPER, never
        accesses paper/strategy state, never affects risk limits or orders, and never triggers
        provider requests. Events are visible only at or before the decision time with corrections
        observed later reverted.
      </p>
      <form className="news-filters" onSubmit={event => void runContext(event)}>
        <InputField
          label="Trading research symbol"
          placeholder="e.g. RELIANCE or TCS-EQ"
          value={symbol}
          onChange={event => setSymbol(event.target.value)}
        />
        <InputField
          label="Trading decision time (local time)"
          type="datetime-local"
          value={decisionTime}
          onChange={event => setDecisionTime(event.target.value)}
        />
        <label>Decision phase
          <Select value={phase} onChange={event => setPhase(event.target.value)}>
            {PHASES.map(item => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}
          </Select>
        </label>
        <InputField
          label="Window override (hours, optional)"
          type="number"
          min="0.5"
          max="720"
          step="0.5"
          value={windowHours}
          onChange={event => setWindowHours(event.target.value)}
        />
        <details className="news-details news-window-details">
          <summary>Phase window configuration (hours)</summary>
          <div className="news-filters">
            <InputField
              label="Pre-entry window hours"
              type="number"
              min="0.5"
              max="720"
              step="0.5"
              placeholder="default 24"
              value={preEntryHours}
              onChange={event => setPreEntryHours(event.target.value)}
            />
            <InputField
              label="During-position window hours"
              type="number"
              min="0.5"
              max="720"
              step="0.5"
              placeholder="default 24"
              value={duringPositionHours}
              onChange={event => setDuringPositionHours(event.target.value)}
            />
            <InputField
              label="Pre-exit window hours"
              type="number"
              min="0.5"
              max="720"
              step="0.5"
              placeholder="default 6"
              value={preExitHours}
              onChange={event => setPreExitHours(event.target.value)}
            />
          </div>
        </details>
        <Button type="submit" disabled={loading}>
          {loading ? 'Loading decision context...' : 'Load decision context'}
        </Button>
      </form>
      {error && <p role="alert" className="news-warning">{error}</p>}
      {result && (
        <>
          <p className="news-status-line">
            Interface {result.interface} - phase {result.phase} - symbol {result.symbol} - decision
            {' '}{formatIst(result.decision_time)} - window {formatNumber(result.window_hours)}h from
            {' '}{formatIst(result.window_start)}
          </p>
          <p className="news-muted">
            Look-ahead safe {String(result.look_ahead_safe)} - read-only {String(result.read_only)} -
            triggers provider requests {String(result.triggers_provider_requests)} - advisory context
            only {String(result.advisory_context_only)} - connected to strategy/PAPER
            {' '}{String(result.connected_to_strategy_or_paper)} - paper state accessed
            {' '}{String(result.paper_state_accessed)} - strategy state accessed
            {' '}{String(result.strategy_state_accessed)} - fixture validated
            {' '}{String(result.fixture_validated)}
          </p>
          <dl className="news-metric-grid">
            <Metric label="Decision events">{result.decision_context.event_count}</Metric>
            <Metric label="Net signed score">
              {formatSigned(result.decision_context.net_signed_score)}
            </Metric>
            <Metric label="Gross impact score">
              {formatNumber(result.decision_context.gross_impact_score)}
            </Metric>
            <Metric label="Heuristic confidence">
              {formatNumber(result.decision_context.heuristic_confidence)}
            </Metric>
            <Metric label="Conflict">
              {result.decision_context.conflict_detected ? 'detected' : 'none'}
            </Metric>
            <Metric label="Oldest event age (h)">
              {formatNumber(result.decision_context.oldest_event_age_hours)}
            </Metric>
            <Metric label="Newest event age (h)">
              {formatNumber(result.decision_context.newest_event_age_hours)}
            </Metric>
            <Metric label="Mean event age (h)">
              {formatNumber(result.decision_context.mean_event_age_hours)}
            </Metric>
          </dl>
          <p className="news-muted">
            Windows: pre-entry {result.windows.pre_entry_hours}h, during-position
            {' '}{result.windows.during_position_hours}h, pre-exit {result.windows.pre_exit_hours}h.
            {' '}Positive events {result.decision_context.positive_event_count} - negative events
            {' '}{result.decision_context.negative_event_count} - neutral events
            {' '}{result.decision_context.neutral_event_count}.
          </p>
          {result.guard && <p className="news-muted">{result.guard}</p>}
          {result.events.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Effective (IST)', 'Published', 'First observed', 'Event age (h)', 'Source',
                'Headline', 'Category', 'Sentiment', 'Materiality', 'Impact', 'Signed',
                'Symbol signed', 'Corrections reverted',
              ]}>
                {result.events.map(item => (
                  <tr key={item.event_id}>
                    <td>{formatIst(item.effective_time)}</td>
                    <td>{formatIst(item.published_at)}</td>
                    <td>{formatIst(item.first_observed_at)}</td>
                    <td>{formatNumber(item.event_age_hours)}</td>
                    <td>{item.source_name}</td>
                    <td className="news-headline-cell">
                      {item.url
                        ? <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
                        : <strong>{item.title}</strong>}
                      {item.summary && <p className="news-summary">{item.summary}</p>}
                    </td>
                    <td>{item.category}</td>
                    <td>{item.sentiment}</td>
                    <td>{formatNumber(item.materiality)}</td>
                    <td>{formatNumber(item.impact_score)}</td>
                    <td>{formatSigned(item.signed_score)}</td>
                    <td>{formatSigned(item.symbol_signed_score)}</td>
                    <td>{item.corrections_applied ?? 0}</td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p className="news-muted">No visible symbol-matched events in the decision window.</p>}
          {!!result.disclosures?.length && (
            <ul className="news-disclosures">
              {result.disclosures.map((line, index) => <li key={index}>{line}</li>)}
            </ul>
          )}
          <p className="news-muted">
            Research categories available for filtering in the main research view:
            {' '}{categoriesList.length > 0 ? categoriesList.join(', ') : 'none'}.
          </p>
        </>
      )}
    </Card>
  );
}

export function Phase63Workspace({
  status,
  statusError,
  statusLoading,
  reloadToken,
  onReloadStatus,
  categories,
  sentiments,
}: WorkspaceProps) {
  return (
    <>
      <MonitoringHealthCard
        status={status}
        statusError={statusError}
        statusLoading={statusLoading}
      />
      <SchedulerCard
        scheduler={status?.scheduler}
        statusError={statusError}
        statusLoading={statusLoading}
        onReloadStatus={onReloadStatus}
      />
      <PermissionsCard
        permissions={status?.permissions}
        statusError={statusError}
        statusLoading={statusLoading}
      />
      <AlertsCard reloadToken={reloadToken} onReloadStatus={onReloadStatus} />
      <ReportsCard
        latestReports={status?.latest_reports}
        reloadToken={reloadToken}
        onReloadStatus={onReloadStatus}
      />
      <QualityCard categories={categories} sentiments={sentiments} />
      <TradingResearchCard categories={categories} />
    </>
  );
}
