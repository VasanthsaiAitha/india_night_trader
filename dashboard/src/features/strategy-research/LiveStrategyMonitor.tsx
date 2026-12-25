import { useEffect, useState } from 'react';
import { Card } from '../../components/Card';
import { Metric } from '../../components/Metric';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { STRATEGY_LABELS } from './types';
import type { PortfolioMonitorRecord, ResearchStatus } from './types';
import { inr, paiseInr, pnlClass, ratePct, signedInr, text } from './format';

function PortfolioMonitorCard({ portfolio }: { portfolio: PortfolioMonitorRecord }) {
  const metrics = portfolio.metrics ?? {};
  const closed = metrics.total_trades ?? portfolio.closed_trades ?? 0;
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
        <Metric label="Open positions">{portfolio.open_positions ?? metrics.open_positions ?? 0}</Metric>
        <Metric label="Win rate">{ratePct(metrics.win_rate)}</Metric>
        <Metric label="Net P&L" className={pnlClass(netPnl)}>{signedInr(netPnl)}</Metric>
        <Metric label="Profit factor">
          {metrics.profit_factor == null ? 'Unavailable' : metrics.profit_factor.toFixed(2)}
        </Metric>
        <Metric label="Max drawdown">{paiseInr(portfolio.max_drawdown_paise)}</Metric>
      </dl>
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
