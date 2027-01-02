import { useEffect, useState } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import './MarketDataHealth.css';

type Provider = {
  provider_id: string;
  name: string;
  status: string;
  next_action: string;
  terms_url: string;
};

type TokenCoverage = {
  sessions_present: number;
  sessions_expected: number;
  missing_count: number;
  last_session: string | null;
};

type Coverage = {
  status: string;
  start_date?: string;
  end_date?: string;
  input_kind?: 'synthetic' | 'authorized_local';
  holdout_from?: string;
  watchlist_size?: number;
  coverage: {
    cells_present: number;
    cells_expected: number;
    cells_missing: number;
    coverage_percentage: number | null;
    sampled_instruments: number;
  } | null;
  per_token?: Record<string, TokenCoverage>;
};

type HealthData = {
  coverage: Coverage;
  providers: Provider[];
  provider: { status: string; total_requests: number; failed_requests: number };
  budget: { active: boolean; requests_today: number; daily_limit: number };
  circuit: { active: boolean; state: string };
};

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`/api/market-data/${path}`, {
    headers: dashboardHeaders, cache: 'no-store', signal,
  });
  if (!response.ok) throw new Error('Market data could not be loaded.');
  return response.json() as Promise<T>;
}

export function MarketDataHealth() {
  const [data, setData] = useState<HealthData>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void Promise.all([
      get<Coverage>('coverage', signal),
      get<{ providers: Provider[] }>('providers', signal),
      get<HealthData['provider']>('providers/tejhq/health', signal),
      get<{ budgets: { tejhq: HealthData['budget'] } }>('budgets', signal),
      get<{ circuit_breakers: { tejhq: HealthData['circuit'] } }>('circuit-breakers', signal),
    ]).then(([coverage, providers, provider, budgets, circuits]) => {
      if (!signal.aborted) setData({
        coverage, providers: providers.providers, provider,
        budget: budgets.budgets.tejhq, circuit: circuits.circuit_breakers.tejhq,
      });
    }).catch(() => {
      if (!signal.aborted) setError('Market data could not be loaded. Refresh to try again.');
    });
    return () => controller.abort();
  }, [refresh]);

  const report = data?.coverage;
  const counts = report?.coverage;
  return <section className="market-data-health">
    <div className="market-data-health-heading">
      <h2>Market Data Health</h2>
      <button type="button" onClick={() => {
        setError('');
        setData(undefined);
        setRefresh(value => value + 1);
      }}>Refresh</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading market data…</p>}
    {data && report && <>
      <h3>Historical watchlist coverage</h3>
      <p>Research only. Current-market evidence is unavailable.</p>
      {!counts && <p>No historical pilot database configured.</p>}
      {counts && <>
        <p>{report.input_kind === 'synthetic' ? 'Synthetic fixture' : 'Authorized local capture'} · {report.start_date} to {report.end_date}</p>
        <dl className="market-data-metrics">
          <div><dt>Coverage</dt><dd>{counts.coverage_percentage === null ? 'Unavailable' : `${counts.coverage_percentage.toFixed(1)}%`}</dd></div>
          <div><dt>Symbol-sessions present</dt><dd>{counts.cells_present} / {counts.cells_expected}</dd></div>
          <div><dt>Missing symbol-sessions</dt><dd>{counts.cells_missing}</dd></div>
          <div><dt>Watchlist symbols sampled</dt><dd>{counts.sampled_instruments} / {report.watchlist_size}</dd></div>
        </dl>
        <p>Holdout starts {report.holdout_from}.</p>
        <div className="market-data-table">
          <table aria-label="Historical watchlist coverage">
            <thead><tr><th scope="col">Symbol</th><th scope="col">Sessions present</th><th scope="col">Missing</th><th scope="col">Latest stored session</th></tr></thead>
            <tbody>{Object.entries(report.per_token ?? {}).map(([symbol, item]) => <tr key={symbol}>
              <th scope="row">{symbol}</th><td>{item.sessions_present} / {item.sessions_expected}</td>
              <td>{item.missing_count}</td><td>{item.last_session ?? 'Unavailable'}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </>}
      <h3>Provider activity</h3>
      <p>TejHQ collection is {data.provider.status.replaceAll('_', ' ')}. {data.provider.total_requests} requests and {data.provider.failed_requests} failures in this API process.</p>
      {data.budget.active && <p>{data.budget.requests_today} / {data.budget.daily_limit} daily requests.</p>}
      {data.circuit.active && <p>Circuit breaker is {data.circuit.state.replaceAll('_', ' ')}.</p>}
      <ul className="market-data-providers">{data.providers.map(provider => <li key={provider.provider_id}>
        <strong>{provider.name}</strong> · {provider.status.replaceAll('_', ' ')}
        <p>{provider.next_action} {provider.terms_url && <a href={provider.terms_url} target="_blank" rel="noreferrer">Provider terms</a>}</p>
      </li>)}</ul>
    </>}
  </section>;
}
