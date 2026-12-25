import { useEffect, useState } from 'react';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import type { MarketDataHealth } from './types';
import { text } from './format';

export function MarketDataHealthPanel({
  sessionId, refreshToken = 0,
}: { sessionId?: string; refreshToken?: number }) {
  const [health, setHealth] = useState<MarketDataHealth>();
  const [error, setError] = useState('');

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', sessionId);
    const query = params.toString();
    void fetch(`/api/strategy-research/market-data${query ? `?${query}` : ''}`, {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        setHealth(body as MarketDataHealth);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load market data health.');
      }
    });
    return () => lifetime.abort();
  }, [sessionId, refreshToken]);

  const counts = health?.counts ?? {};
  return (
    <Card title="Market data health">
      <p>
        Provenance and completeness of the market-data snapshot used for PAPER decisions. Completed
        candles only; stale, malformed, incomplete or missing inputs are rejected explicitly and never
        fabricated. The research holdout is never touched.
      </p>
      {error && <p role="alert">{error}</p>}
      {!health && !error && <p role="status">Loading market data health…</p>}
      {health && <>
        <p className="research-muted">
          Session: {health.session_id ?? 'latest / none'} ·
          Signal mode: {health.signal_mode ?? 'Unavailable'} ·
          Evaluation mode: {health.evaluation_mode ?? 'Unavailable'} ·
          Data source: {health.data_source ?? 'Unavailable'} ·
          Quote source: {health.quote_source ?? 'Unavailable'}
        </p>
        {health.scan_error && <p className="research-warning">Scan issue: {health.scan_error}</p>}
        <dl className="research-metric-grid">
          <Metric label="Symbols tracked">{counts.symbols ?? health.symbols?.length ?? 0}</Metric>
          <Metric label="Symbols with bars">{counts.with_bars ?? 0}</Metric>
          <Metric label="Symbols with errors">{counts.with_errors ?? 0}</Metric>
          <Metric label="Cache written">{counts.cache_written ? 'yes' : 'no'}</Metric>
          <Metric label="Holdout touched">{counts.holdout_touched ? 'yes' : 'no'}</Metric>
        </dl>
        {(health.symbols?.length ?? 0) > 0 ? (
          <div className="research-table-scroll">
            <DataTable columns={[
              'Symbol', 'Source', 'Observed at', 'Bars', 'First bar', 'Last bar',
              'Skipped / rejected', 'Cache written', 'Holdout touched', 'Issue / rejection',
            ]}>
              {health.symbols.map(item => (
                <tr key={item.symbol}>
                  <td><strong>{item.symbol}</strong></td>
                  <td>{item.source ?? 'Unavailable'}</td>
                  <td>{item.observed_at ?? 'Unavailable'}</td>
                  <td>{item.bar_count ?? 0}</td>
                  <td>{item.first_bar_at ?? 'Unavailable'}</td>
                  <td>{item.last_bar_at ?? 'Unavailable'}</td>
                  <td>{item.skipped_rows ?? 0} / {item.rejected_provider_bars ?? 0}</td>
                  <td>{item.cache_written ? 'yes' : 'no'}</td>
                  <td>{item.holdout_touched ? 'yes' : 'no'}</td>
                  <td className={item.error || item.rejection_reason ? 'research-warning' : undefined}>
                    {item.error ?? item.rejection_reason ?? 'Accepted'}
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
        ) : <p>No per-symbol market-data provenance rows have been recorded yet.</p>}
        {!!health.disclosures?.length && <ul className="research-disclosures">
          {health.disclosures.map((line, index) => <li key={index}>{text(line)}</li>)}
        </ul>}
      </>}
    </Card>
  );
}
