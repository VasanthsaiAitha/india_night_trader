import { useEffect, useState } from 'react';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import type { Comparison, ComparisonRow } from './types';
import { STRATEGY_LABELS } from './types';
import { inr, pct, pnlClass, ratePct, signedInr } from './format';

function EvidenceCell({ row }: { row: ComparisonRow }) {
  if (!row.insufficient_evidence && row.eligible !== false) {
    return <>Available</>;
  }
  return <span className="research-warning">Insufficient evidence{row.evidence_reasons?.length ? `: ${row.evidence_reasons.join('; ')}` : ''}</span>;
}

export function ResearchComparison({
  sessionId, refreshToken = 0,
}: { sessionId?: string; refreshToken?: number }) {
  const [comparison, setComparison] = useState<Comparison>();
  const [error, setError] = useState('');

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', sessionId);
    const query = params.toString();
    void fetch(`/api/strategy-research/comparison${query ? `?${query}` : ''}`, {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        setComparison(body as Comparison);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load strategy comparison.');
      }
    });
    return () => lifetime.abort();
  }, [sessionId, refreshToken]);

  return (
    <Card title="Side-by-side comparison">
      <p>
        Closed round-trip comparison across independent PAPER portfolios. Fees and modeled slippage are
        counted once per simulated trade; strategies are never automatically promoted.
      </p>
      {error && <p role="alert">{error}</p>}
      {!comparison && !error && <p role="status">Loading strategy comparison…</p>}
      {comparison && <>
        <p className="research-status-line">
          Comparison status: <strong>{comparison.comparison_status}</strong> ·
          {' '}Minimum trades for evidence: {comparison.min_trades_for_evidence} ·
          {' '}Promotion: {comparison.promotion} · Auto-promoted: {comparison.auto_promoted ? 'yes' : 'no'}
        </p>
        <p>{comparison.comparison_note}</p>
        {comparison.ranking_withheld
          ? <p className="research-muted">Ranking withheld until every portfolio has sufficient closed-trade evidence.</p>
          : <p>Research ranking: {comparison.ranking.join(' → ') || 'none'} (research only; not promoted).</p>}
        {comparison.insufficient_portfolios?.length > 0 && <p className="research-warning">
          Insufficient evidence portfolios: {comparison.insufficient_portfolios.join(', ')}
        </p>}
        {comparison.portfolios?.length ? (
          <DataTable columns={[
            'Strategy', 'Evidence', 'Closed trades', 'Win rate', 'Gross P&L', 'Charges',
            'Net P&L', 'Profit factor', 'Expectancy', 'Return %', 'Max drawdown', 'Open',
          ]}>
            {comparison.portfolios.map(row => (
              <tr key={row.strategy} className={row.insufficient_evidence ? 'research-insufficient' : undefined}>
                <td><strong>{STRATEGY_LABELS[row.strategy] ?? row.strategy}</strong></td>
                <td><EvidenceCell row={row} /></td>
                <td>{row.total_trades ?? 0}</td>
                <td>{ratePct(row.win_rate)}</td>
                <td className={pnlClass(row.gross_pnl_inr)}>{signedInr(row.gross_pnl_inr)}</td>
                <td>{inr(row.fees_inr)}</td>
                <td className={pnlClass(row.net_pnl_inr)}>{signedInr(row.net_pnl_inr)}</td>
                <td>{row.profit_factor == null ? 'Unavailable' : row.profit_factor.toFixed(2)}</td>
                <td className={pnlClass(row.expectancy_inr)}>{signedInr(row.expectancy_inr)}</td>
                <td>{pct(row.return_pct)}</td>
                <td>{inr(row.max_drawdown_inr)}</td>
                <td>{row.open_positions ?? 0}</td>
              </tr>
            ))}
          </DataTable>
        ) : <p>No portfolio comparison records are available for this session.</p>}
        {!!comparison.disclosures?.length && <ul className="research-disclosures">
          {comparison.disclosures.map((line, index) => <li key={index}>{line}</li>)}
        </ul>}
      </>}
    </Card>
  );
}
