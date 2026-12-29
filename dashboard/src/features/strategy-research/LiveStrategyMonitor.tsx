import { useEffect, useState } from 'react';
import { Card } from '../../components/Card';
import { Metric } from '../../components/Metric';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { STRATEGY_LABELS } from './types';
import type { PortfolioMonitorRecord, ResearchStatus } from './types';
import { inr, paiseInr, pnlClass, ratePct, signedInr, text } from './format';

function PortfolioMonitorCard({ portfolio }: { portfolio: PortfolioMonitorRecord }) {
  const metrics = portfolio.metrics ?? {};
  const closed = metrics.total_trades ?? portfolio.closed_trades ?? 'Unavailable';
  const netPnl = metrics.net_pnl_inr ?? portfolio.realized_pnl_inr;
  return (
    <section className="research-portfolio-card" aria-label={`${portfolio.strategy} portfolio monitor`}>
      <header>
        <h3>{STRATEGY_LABELS[portfolio.strategy] ?? portfolio.strategy}</h3>
        <p className="research-muted">
          {portfolio.portfolio} · {portfolio.live ? 'live PAPER controller' : text(portfolio.source, 'journal')}
          {portfolio.updated_at ? ` · updated ${portfolio.updated_at}` : ''}
        </p>
      </header>
      <dl className="research-metric-grid">
        <Metric label="Starting capital">{inr(portfolio.starting_capital_inr)}</Metric>
        <Metric label="Simulated cash">{inr(portfolio.cash_inr)}</Metric>
        <Metric label="Simulated equity">{inr(portfolio.equity_inr)}</Metric>
        <Metric label="Realized P&L" className={pnlClass(portfolio.realized_pnl_inr)}>
          {signedInr(portfolio.realized_pnl_inr)}
        </Metric>
        <Metric label="Unrealized P&L" className={pnlClass(portfolio.unrealized_pnl_inr)}>
          {signedInr(portfolio.unrealized_pnl_inr)}
        </Metric>
        <Metric label="Estimated charges">{inr(portfolio.fees_paid_inr)}</Metric>
        <Metric label="Closed trades">{closed}</Metric>
        <Metric label="Open positions">{portfolio.open_positions ?? metrics.open_positions ?? 'Unavailable'}</Metric>
        <Metric label="Win rate">{ratePct(metrics.win_rate)}</Metric>
        <Metric label="Net P&L" className={pnlClass(netPnl)}>{signedInr(netPnl)}</Metric>
        <Metric label="Profit factor">
          {metrics.profit_factor == null ? 'Unavailable' : metrics.profit_factor.toFixed(2)}
        </Metric>
        <Metric label="Max drawdown">{paiseInr(portfolio.max_drawdown_paise)}</Metric>
      </dl>
      {portfolio.metrics_available === false && <p className="research-warning">Portfolio analytics are unavailable.</p>}
      {metrics.insufficient_evidence && <p className="research-warning">
        Insufficient closed-trade evidence for comparative metrics
        {metrics.evidence_level ? ` (${metrics.evidence_level})` : ''}.
      </p>}
    </section>
  );
}

export function LiveStrategyMonitor({ refreshToken = 0 }: { refreshToken?: number }) {
  const [status, setStatus] = useState<ResearchStatus>();
  const [error, setError] = useState('');

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    const lifetime = new AbortController();

    async function load() {
      try {
        const response = await fetch('/api/strategy-research/status', {
          headers: dashboardHeaders,
          cache: 'no-store',
          signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5000)]),
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
        if (!stopped) {
          setStatus(body as ResearchStatus);
          setError('');
        }
      } catch (cause) {
        if (!stopped) {
          setError(cause instanceof Error ? cause.message : 'Could not refresh live strategy monitor.');
        }
      } finally {
        if (!stopped) timer = window.setTimeout(load, 4000);
      }
    }

    void load();
    return () => {
      stopped = true;
      lifetime.abort();
      window.clearTimeout(timer);
    };
  }, [refreshToken]);

  const outcome = status?.outcome as { status?: string; detail?: string } | undefined;
  const portfolios = status?.portfolios ?? [];
  return (
    <Card title="Live strategy monitor">
      <p>
        Simulated PAPER monitor across isolated strategy portfolios. One shared market-data snapshot is
        scanned once per update; each portfolio keeps its own simulated book and limits.
      </p>
      {error && <p role="alert">{error}</p>}
      {!status && !error && <p role="status">Loading live strategy monitor…</p>}
      {status && <>
        <section aria-label="System Health">
          <h3>System Health</h3>
          {error || !status.system_health ? <p>Current PAPER health is unavailable.</p> : (
            <SystemHealth health={status.system_health} />
          )}
        </section>
        <p className="research-status-line">
          State: <strong>{status.state}</strong>
          {status.paused ? ' · New entries paused' : ''} ·
          {' '}Live controller: {status.live ? 'running' : 'not running'} ·
          {' '}Evaluation mode: <strong>{status.evaluation_mode}</strong> ·
          {' '}Signal mode: <strong>{status.signal_mode}</strong>
        </p>
        <p className="research-muted">
          Session: {status.session_id ?? 'pending'} · Latest recorded session: {status.latest_session_id ?? 'none'} ·
          {' '}Journal sessions: {status.journal_session_count ?? 0} ·
          {' '}Data source: {status.data_source ?? 'unavailable'} ·
          {' '}Quote source: {status.quote_source ?? 'unavailable'} ·
          {' '}Rejections recorded: {status.rejections_count ?? 0}
        </p>
        {status.error && <p role="alert">{status.error}</p>}
        {status.scan_error && <p className="research-warning">Scan issue: {status.scan_error}</p>}
        {outcome?.status && <p>Outcome: {outcome.status} — {outcome.detail ?? ''}</p>}
        {status.accounting_note && <p className="research-muted">{status.accounting_note}</p>}
        {portfolios.length ? (
          <div className="research-portfolio-grid">
            {portfolios.map(portfolio => (
              <PortfolioMonitorCard key={portfolio.strategy} portfolio={portfolio} />
            ))}
          </div>
        ) : (
          <p>No strategy portfolios have been recorded or configured yet.</p>
        )}
        {!!status.disclosures?.length && <ul className="research-disclosures">
          {status.disclosures.map((line, index) => <li key={index}>{line}</li>)}
        </ul>}
      </>}
    </Card>
  );
}

function SystemHealth({ health }: { health: NonNullable<ResearchStatus['system_health']> }) {
  const color = ['HEALTHY', 'COMPLETED'].includes(health.status) ? '#78edac'
    : ['CRITICAL', 'INCOMPLETE', 'DISCONNECTED'].includes(health.status) ? '#ff9b9b' : '#f3c879';
  const time = (value?: string | null) => value
    ? new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST'
    : 'Unavailable';
  const seconds = (value?: number | null) => value == null ? 'Unavailable' : `${value.toFixed(3)} s`;
  return <>
    <p><strong style={{ color }}>{health.status}</strong> · {health.message}</p>
    <dl className="research-metrics">
      <Metric label="PAPER session">{health.session_id ?? 'Unavailable'}</Metric>
      <Metric label="Portfolios">{health.portfolios.join(', ') || 'Unavailable'}</Metric>
      <Metric label="Outstanding positions">{health.open_positions ?? 'Unavailable'}</Metric>
      <Metric label="Positions awaiting quotes">{health.positions_awaiting_quotes?.join(', ') || 'None reported'}</Metric>
      <Metric label="Strategy worker">{health.worker_active ? 'Active' : 'Idle'}</Metric>
      <Metric label="SQLite">{health.sqlite_status}</Metric>
      <Metric label="Process CPU">{health.process?.cpu_percent == null
        ? 'Unavailable' : `${health.process.cpu_percent}%`}</Metric>
      <Metric label="Process memory">{health.process?.memory_bytes == null
        ? 'Unavailable' : `${(health.process.memory_bytes / 1024 ** 2).toFixed(1)} MiB`}</Metric>
      <Metric label="Last accepted quote">{time(health.last_accepted_quote_at)}</Metric>
      <Metric label="Last completed candle bar">{time(health.last_completed_candle_bar_at)}</Metric>
      <Metric label="Last strategy evaluation">{time(health.last_strategy_evaluation_at)}</Metric>
      <Metric label="Last database write">{time(health.last_database_write_at)}</Metric>
      <Metric label="Last checkpoint">{time(health.last_checkpoint_at)}</Metric>
      <Metric label="Last report">{time(health.last_report_at)}</Metric>
      <Metric label="Exit cutoff">{time(health.cutoff_at)}</Metric>
      <Metric label="Time until cutoff">{seconds(health.seconds_until_cutoff)}</Metric>
      <Metric label="Market-data source">{health.market_data_source ?? 'Unavailable'}</Metric>
      <Metric label="WebSocket">{health.stream?.state ?? 'Disabled'}</Metric>
      <Metric label="REST fallback">{health.rest_fallback_active ? 'Active' : 'Idle'}</Metric>
      <Metric label="Maximum accepted quote gap">{seconds(health.maximum_quote_gap_seconds)}</Metric>
      <Metric label="Latest quote processing">{health.quote_processing_ms == null
        ? 'Unavailable' : `${health.quote_processing_ms.toFixed(2)} ms`}</Metric>
      <Metric label="Maximum poll wake delay">{health.max_poll_wake_delay_ms == null
        ? 'Unavailable' : `${health.max_poll_wake_delay_ms.toFixed(2)} ms`}</Metric>
      <Metric label="REST requests started">{health.rate_limit?.requests_started ?? 'Unavailable'}</Metric>
      <Metric label="REST intervals measured">{health.rest_spacing?.request_intervals_measured ?? 'Unavailable'}</Metric>
      <Metric label="Minimum REST spacing">{seconds(health.rest_spacing?.minimum_request_interval_seconds)}</Metric>
      <Metric label="Rate-limit events">{health.rate_limit?.rate_limit_occurrences ?? 'Unavailable'}</Metric>
      {health.stream && <>
        <Metric label="Acknowledged symbols">{health.stream.subscribed.join(', ') || 'None'}</Metric>
        <Metric label="Reconnect attempts">{health.stream.reconnects}</Metric>
        <Metric label="Maximum streaming quote gap">{seconds(health.stream.maximum_quote_gap_seconds)}</Metric>
        {Object.entries(health.stream.quote_interval_percentiles).map(([percentile, value]) => (
          <Metric key={percentile} label={`Quote interval ${percentile.toUpperCase()}`}>{seconds(value)}</Metric>
        ))}
      </>}
      <Metric label="Feed recoveries">{health.feed_recoveries ?? 'Unavailable'}</Metric>
      <Metric label="Rate-limit cooldown">
        {health.rate_limit?.cooldown_seconds_remaining == null ? 'Unavailable'
          : `${Math.ceil(health.rate_limit.cooldown_seconds_remaining)} s remaining`}
      </Metric>
    </dl>
    {!!Object.keys(health.stream?.quote_age_by_symbol ?? {}).length && <details>
      <summary>Streaming quote ages by symbol</summary>
      <dl className="research-metrics">
        {Object.entries(health.stream?.quote_age_by_symbol ?? {}).map(([symbol, age]) => (
          <Metric key={symbol} label={symbol}>{seconds(age)}</Metric>
        ))}
      </dl>
    </details>}
    {!!health.recent_feed_events?.length && <>
      <h4>Recent feed events</h4>
      <ul>{health.recent_feed_events.slice(-4).reverse().map(event => (
        <li key={`${event.at}-${event.level}`}>{time(event.at)} · {event.level} · {event.message}</li>
      ))}</ul>
    </>}
  </>;
}
