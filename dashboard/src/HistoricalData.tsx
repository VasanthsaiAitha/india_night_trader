import { useEffect, useState } from 'react';
import { dashboardHeaders } from './KotakSessionPanel';
import { Card } from './components/Card';

type Coverage = {
  symbol: string; interval: string; present: number; expected: number; reused: number;
  stored: number; latest: string | null; expected_latest: string | null; fresh: boolean; skipped: number;
  confirmed_absent?: number; unresolved_missing?: number;
};
type Score = { symbol: string; score: number; rank: number; rejection_reason: string | null };
type State = {
  status: string; completed?: number; total?: number; sample_size?: number; master_size?: number;
  through?: string; error?: string; coverage?: Coverage[]; shortlist?: Score[]; rejected?: Score[];
  failures?: { symbol: string; interval: string; reason: string }[];
  comparison?: Record<string, { trades?: number; total_pnl_inr?: number; total_fees_inr?: number;
    win_rate?: number; max_drawdown_inr?: number; error?: string }>;
  compared_symbols?: number;
  batch_size?: number; next_batch_size?: number; daily_only?: boolean;
  attempts?: { symbol: string; requested_interval: string; http_status: number | null;
    broker_codes: Record<string, string>; retry_after: string | null; retry_at?: string;
    deferred?: boolean }[];
};

type DiagnosticResult = {
  token: string; symbol: string; interval_requested: string;
  from_date: string; to_date: string;
  http_status: number | null; interval_echoed: string | null; status: string | null;
  candle_count: number; validation_result: string; validation_error: string | null;
  raw_response_keys: string[]; data_type: string | null;
  stored: number; rate_limited: boolean; retry_after: string | null;
  broker_codes: Record<string, string>;
  outside_session_dates?: string[]; expected?: number; missing?: number;
  previous_ohlcv?: { compared: number; matched: number };
  stored_ohlcv?: { compared: number; matched: number };
};

const endpoint = '/api/dashboard/historical-data';
const diagnosticEndpoint = '/api/dashboard/daily-history-diagnostic';
const ist = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' });
const stamp = (value: string | null) => value ? ist.format(new Date(value)) : 'Missing';
const dateOnly = (value: string | null) => value?.slice(0, 10) ?? 'Missing';

export function HistoricalData() {
  const [state, setState] = useState<State>({ status: 'idle' });
  const [permission, setPermission] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [diagnostic, setDiagnostic] = useState<DiagnosticResult | null>(null);
  const [diagnosticBusy, setDiagnosticBusy] = useState(false);
  const [diagnosticError, setDiagnosticError] = useState('');
  const coolingDown = state.attempts?.some(a => a.retry_at && Date.parse(a.retry_at) > Date.now());
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await fetch(endpoint, { headers: dashboardHeaders, signal: controller.signal });
        if (response.ok) setState(await response.json());
      } catch {
        // A transient poll failure is retried.
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 2000);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);

  async function start(dailyOnly = true) {
    setSending(true);
    setError('');
    try {
      const response = await fetch(endpoint, {
        method: 'POST', headers: { ...dashboardHeaders, 'Content-Type': 'application/json' },
        body: JSON.stringify({ permission_confirmed: permission, daily_only: dailyOnly }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Could not start the historical fetch.');
      setState(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start the historical fetch.');
    } finally {
      setSending(false);
    }
  }

  async function runDiagnostic(minute = false) {
    setDiagnosticBusy(true);
    setDiagnosticError('');
    setDiagnostic(null);
    try {
      const response = await fetch(minute ? '/api/dashboard/minute-history-diagnostic' : diagnosticEndpoint, {
        method: 'POST', headers: dashboardHeaders,
        signal: AbortSignal.timeout(120000),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Diagnostic request failed.');
      setDiagnostic(result);
    } catch (err) {
      setDiagnosticError(err instanceof Error ? err.message : 'Diagnostic request failed.');
    } finally {
      setDiagnosticBusy(false);
    }
  }

  const canStart = state.status === 'complete' || state.status === 'partial';
  const nextSize = state.next_batch_size;
  const actionLabel = state.status === 'partial'
    ? `Retry batch of ${state.batch_size} stocks (daily only)`
    : state.status === 'complete'
      ? `Expand to ${nextSize} stocks (daily only)`
      : 'Fetch Daily Data';

  return <Card title="Historical Data">
    <p>Download daily candles for stock ranking through your signed-in Kotak session. Daily-only mode never requests one-minute data, respecting rate limits. Daily + Intraday also requests one-minute trade bars; a minute with no trade is recorded as a confirmed no-trade minute only when the session reconciles with the cached daily bar (high, low and volume), and no candle is ever fabricated. After a complete batch, Fetch Data expands to {nextSize ?? 'more'} stocks. The December 4 holdout is excluded. Kotak daily API limit: 180 days per request.</p>
    <label><input type="checkbox" checked={permission} onChange={e => setPermission(e.target.checked)} />
      My Kotak data terms permit this historical collection, local storage and PAPER research.
    </label>
    <button type="button" disabled={!permission || sending || coolingDown || state.status === 'running'} onClick={() => void start(true)}>
      {canStart ? actionLabel : 'Fetch Daily Data'}
    </button>
    {' '}<button type="button" disabled={!permission || sending || coolingDown || state.status === 'running'} onClick={() => void start(false)}>
      Fetch Daily + Intraday
    </button>
    {' '}<button type="button" disabled={diagnosticBusy || coolingDown} onClick={() => void runDiagnostic()}>Daily Diagnostic</button>
    {diagnosticBusy && <p role="status">Running daily history diagnostic for 20MICRONS-EQ…</p>}
    {diagnosticError && <p role="alert">{diagnosticError}</p>}
    {diagnostic && <details open>
      <summary>{diagnostic.interval_requested === 'D' ? 'Daily' : 'One-minute'} History Diagnostic Result · {diagnostic.symbol}</summary>
      {diagnostic.expected !== undefined && <p>Expected {diagnostic.expected} timestamps · Missing {diagnostic.missing}</p>}
      {!!diagnostic.outside_session_dates?.length && <p>Dates outside the expected session grid: {diagnostic.outside_session_dates.join(', ')}</p>}
      {diagnostic.previous_ohlcv && <p>Previously cached OHLCV matches: {diagnostic.previous_ohlcv.matched}/{diagnostic.previous_ohlcv.compared}</p>}
      {diagnostic.stored_ohlcv && <p>Stored OHLCV matches: {diagnostic.stored_ohlcv.matched}/{diagnostic.stored_ohlcv.compared}</p>}
      <table className="diagnostic-table">
        <tbody>
          <tr><td>Interval requested</td><td>{diagnostic.interval_requested}</td></tr>
          <tr><td>Interval echoed by broker</td><td>{diagnostic.interval_echoed ?? 'not returned'}</td></tr>
          <tr><td>Date range</td><td>{diagnostic.from_date} to {diagnostic.to_date}</td></tr>
          <tr><td>HTTP status</td><td>{diagnostic.http_status ?? 'unavailable'}</td></tr>
          <tr><td>Top-level status</td><td>{diagnostic.status ?? 'not returned'}</td></tr>
          <tr><td>Candle count</td><td>{diagnostic.candle_count}</td></tr>
          <tr><td>Data field type</td><td>{diagnostic.data_type ?? 'N/A'}</td></tr>
          <tr><td>Response keys</td><td>{diagnostic.raw_response_keys.join(', ') || 'empty'}</td></tr>
          <tr><td>Broker codes</td><td>{Object.entries(diagnostic.broker_codes).map(([k, v]) => `${k}=${v}`).join(', ') || 'none'}</td></tr>
          <tr><td>Rate limited</td><td>{diagnostic.rate_limited ? 'Yes' : 'No'}</td></tr>
          <tr><td>Retry-After</td><td>{diagnostic.retry_after ?? 'not supplied'}</td></tr>
          <tr><td>Validation result</td><td className={diagnostic.validation_result === 'pass' ? 'diag-pass' : diagnostic.validation_result === 'fail' ? 'diag-fail' : ''}>{diagnostic.validation_result}</td></tr>
          <tr><td>Validation error</td><td>{diagnostic.validation_error ?? 'none'}</td></tr>
          <tr><td>Candles stored</td><td>{diagnostic.stored}</td></tr>
        </tbody>
      </table>
      {diagnostic.validation_result === 'fail' && <p role="alert">Exact failure: {diagnostic.validation_error}</p>}
      {diagnostic.validation_result === 'pass' && <p role="status">All validation checks passed. {diagnostic.stored} candles stored.</p>}
    </details>}
    {state.status !== 'idle' && <p role="status">{state.status} · {state.completed ?? 0}/{state.total ?? 0} series checked
      {state.daily_only !== undefined && <> · {state.daily_only ? 'Daily only' : 'Daily + intraday'}</>}
      {state.sample_size !== undefined && <> · {state.sample_size} sampled from {state.master_size} master stocks · Through {state.through}</>}
      {state.batch_size !== undefined && <> · Batch {state.batch_size}</>}
    </p>}
    {(error || state.error) && <p role="alert">{error || state.error}</p>}
    {!!state.attempts?.length && <details open={!!coolingDown}>
      <summary>Broker request diagnostics</summary>
      <ul>{state.attempts.map(a => <li key={a.symbol + a.requested_interval}>
        {a.symbol} ({a.requested_interval}) · {a.deferred ? 'Deferred locally' : 'Broker response'}
        {' · '}HTTP {a.http_status ?? 'unavailable'}
        {' · '}Code {Object.entries(a.broker_codes).map(([key, value]) => key + '=' + value).join(', ') || 'not supplied'}
        {' · '}Retry-After {a.retry_after ?? 'not supplied'}
        {a.retry_at && <> · Resume after {stamp(a.retry_at)} IST</>}
      </li>)}</ul>
    </details>}
    {!!state.failures?.length && <details>
      <summary>Failed or incomplete series ({state.failures.length})</summary>
      <ul>{state.failures.map(f => <li key={f.symbol + f.interval}>{f.symbol} ({f.interval}): {f.reason}</li>)}</ul>
    </details>}
    {!!state.coverage?.length && <details>
      <summary>Coverage and latest timestamps (IST)</summary>
      <ul>{state.coverage.map(c => {
        const format = c.interval === 'D' ? dateOnly : stamp;
        return <li key={c.symbol + c.interval}>{c.symbol} ({c.interval}): {c.present}/{c.expected} present,
          {' '}{c.stored} downloaded, {c.reused} reused, {c.skipped} skipped
          {!!c.confirmed_absent && <>, {c.confirmed_absent} {c.interval === '1min' ? 'broker-confirmed no-trade minutes' : 'broker-confirmed absent'}</>}
          {!!c.unresolved_missing && <>, {c.unresolved_missing} unresolved missing</>}.
          {' '}Latest {format(c.latest)} · expected {format(c.expected_latest)} · {(c.fresh && !c.unresolved_missing) ? 'Window current' : 'Window incomplete or stale'}.</li>;
      })}</ul>
    </details>}
    {state.shortlist && <details>
      <summary>Historical ranking ({state.shortlist.length} shortlisted)</summary>
      <ol>{state.shortlist.map(s => <li key={s.symbol}>{s.symbol} · score {s.score.toFixed(2)}</li>)}</ol>
      <ul>{state.rejected?.map(s => <li key={s.symbol}>{s.symbol}: {s.rejection_reason}</li>)}</ul>
    </details>}
    {state.compared_symbols !== undefined && <p>{state.compared_symbols} stocks with complete one-minute coverage (stored trade bars plus broker-confirmed no-trade minutes) qualified for comparison. The sample uses a current instrument master, so these are research results subject to survivorship bias.</p>}
    {state.comparison && <ul>{Object.entries(state.comparison).map(([name, result]) =>
      <li key={name}>{name}: {result.error ?? <>
        {result.trades} trades · net ₹{result.total_pnl_inr} · fees ₹{result.total_fees_inr}
        {' · '}win rate {((result.win_rate ?? 0) * 100).toFixed(1)}%
        {' · '}max drawdown ₹{result.max_drawdown_inr}
      </>}</li>
    )}</ul>}
  </Card>;
}
