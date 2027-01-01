import { useEffect, useState } from 'react';
import { Card } from '../../components/Card';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';

type Metrics = {
  net_pnl_paise: number;
  sample_size: number;
  profit_factor: number | null;
  expectancy_paise: number | null;
  win_rate: number | null;
};
type Comparison = Metrics & {
  rules: string[];
  trades_flagged: number;
  losing_trades_avoided: number;
  profitable_trades_missed: number;
  missing_rule_evidence: number;
};
type Summary = {
  baseline: Metrics;
  observed_entries: number;
  open_observed_entries: number;
  uncaptured_closed_trades: number;
  missing_evidence: Record<string, number>;
  overlaps: { rules: string[]; count: number }[];
  independent: Comparison[];
  combinations: Comparison[];
};
type Entry = {
  entry_id: string;
  symbol: string;
  strategy: string;
  book: string;
  entry_evaluated_at: string;
  scan_observed_at: string | null;
  source_candle_closed_at: string | null;
  quote_at: string | null;
  scan_age_seconds: number | null;
  candle_age_seconds: number | null;
  quote_age_seconds: number | null;
  quote_source: string;
  bid_paise: number | null;
  ask_paise: number | null;
  modeled_fill_paise: number;
  stop_paise: number | null;
  target_paise: number | null;
  quantity: number;
  net_pnl_paise: number | null;
  rules: Record<string, boolean | null>;
  missing_evidence: string[];
  prior_exit_ages_seconds: Record<string, number | null>;
  costs: Record<string, number | null>;
};
type ShadowResponse = {
  cohort: { classification: string; evaluation_mode: string; signal_mode: string } | null;
  capture_available: boolean;
  primary_scan_age_seconds: number;
  entries: Entry[];
  daily: Record<string, Summary>;
  cumulative: Summary;
};

const money = (paise: number | null) => paise === null ? '—' : currency.format(paise / 100);
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const decimal = (value: number | null) => value === null ? '—' : value.toFixed(2);
const seconds = (value: number | null) => value === null ? '—' : `${value.toFixed(3)} s`;
const label = (key: string) => key.replaceAll('_', ' ');
const timestamp = (value: string | null) => value
  ? new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'short', timeStyle: 'medium' }) + ' IST'
  : '—';

function MetricsCells({ value }: { value: Metrics }) {
  return <>
    <td>{money(value.net_pnl_paise)}</td><td>{value.sample_size}</td>
    <td>{decimal(value.profit_factor)}</td><td>{money(value.expectancy_paise)}</td>
    <td>{value.win_rate === null ? '—' : `${(value.win_rate * 100).toFixed(1)}%`}</td>
  </>;
}

function EntryExplanation({ entry }: { entry: Entry }) {
  const flags = Object.entries(entry.rules).filter(([, flag]) => flag === true);
  const unknown = Object.entries(entry.rules).filter(([, flag]) => flag === null);
  return <details>
    <summary>{entry.symbol} · {entry.strategy} · {timestamp(entry.entry_evaluated_at)} · {
      entry.net_pnl_paise === null ? 'Open' : money(entry.net_pnl_paise)} · {flags.length} flags</summary>
    <dl>
      <dt>PAPER book and size</dt><dd>{entry.book} · {entry.quantity} shares</dd>
      <dt>Scan observed</dt><dd>{timestamp(entry.scan_observed_at)} · {seconds(entry.scan_age_seconds)}</dd>
      <dt>Source candle closed</dt><dd>{timestamp(entry.source_candle_closed_at)} · {seconds(entry.candle_age_seconds)}</dd>
      <dt>Quote</dt><dd>{entry.quote_source} · {timestamp(entry.quote_at)} · {seconds(entry.quote_age_seconds)}</dd>
      <dt>Bid / ask / modeled fill</dt><dd>{money(entry.bid_paise)} / {money(entry.ask_paise)} / {money(entry.modeled_fill_paise)}</dd>
      <dt>Stop / target</dt><dd>{money(entry.stop_paise)} / {money(entry.target_paise)}</dd>
      <dt>Flagged rules</dt><dd>{flags.map(([rule]) => label(rule)).join(', ') || 'None'}</dd>
      {unknown.length > 0 && <><dt>Rules with missing evidence</dt><dd>{unknown.map(([rule]) => label(rule)).join(', ')}</dd></>}
      {entry.missing_evidence.length > 0 && <><dt>Missing evidence</dt><dd>{entry.missing_evidence.map(label).join(', ')}</dd></>}
      {Object.entries(entry.prior_exit_ages_seconds).map(([key, value]) => (
        <div key={key}><dt>Time since {label(key)}</dt><dd>{seconds(value)}</dd></div>
      ))}
      {Object.entries(entry.costs).map(([key, value]) => (
        <div key={key}><dt>{label(key.replace('_paise', ''))}</dt>
          <dd>{key.includes('_paise') ? money(value) : decimal(value)}</dd></div>
      ))}
    </dl>
  </details>;
}

export function EntryValidationShadow({ sessionId, refreshToken }: { sessionId?: string; refreshToken: number }) {
  const [data, setData] = useState<ShadowResponse>();
  const [day, setDay] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    const lifetime = new AbortController();
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
    setData(undefined);
    setDay('');
    setError('');
    void fetch(`/api/strategy-research/entry-validation-shadow${query}`, {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      if (!response.ok) throw new Error(`Could not load entry validation (HTTP ${response.status}).`);
      const payload: ShadowResponse = await response.json();
      if (!lifetime.signal.aborted) setData(payload);
    }).catch(cause => {
      if (!lifetime.signal.aborted) setError(String(cause instanceof Error ? cause.message : cause));
    });
    return () => lifetime.abort();
  }, [sessionId, refreshToken]);

  const summary = data && (day ? data.daily[day] : data.cumulative);
  return <Card label="Entry Validation Shadow">
    <h3>Entry Validation Shadow</h3>
    <p>Trade-removal analysis of baseline PAPER entries. A chronological replay would recalculate later sizing, risk limits and entries.</p>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p>Loading entry evidence…</p>}
    {data && !data.capture_available && <p>No prospective shadow capture for the selected session.</p>}
    {data && summary && Object.keys(data.daily).length > 0 && <>
      <p>{data.cohort?.classification} · {data.cohort?.evaluation_mode} · {data.cohort?.signal_mode}.
        {' '}Primary scan-age threshold {data.primary_scan_age_seconds} seconds.</p>
      <label>Comparison period <Select value={day} onChange={event => setDay(event.target.value)}>
        <option value="">Cumulative cohort</option>
        {Object.keys(data.daily).map(date => <option key={date} value={date}>{date}</option>)}
      </Select></label>
      <p>{summary.observed_entries} captured entries · {summary.open_observed_entries} open · {summary.uncaptured_closed_trades} closed without capture.
        {' '}P&amp;L and trade outcome metrics use closed trades.</p>
      <div className="research-table-scroll">
        <table>
          <caption>Baseline and hypothetical closed-trade results</caption>
          <thead><tr>
            <th scope="col">Rule</th><th scope="col">Net P&amp;L</th><th scope="col">Closed trades</th>
            <th scope="col">Profit factor</th><th scope="col">Expectancy</th><th scope="col">Win rate</th>
            <th scope="col">Flagged</th><th scope="col">Losses avoided</th>
            <th scope="col">Wins missed</th><th scope="col">Missing evidence</th>
          </tr></thead>
          <tbody>
            <tr><th scope="row">Baseline</th><MetricsCells value={summary.baseline} /><td colSpan={4}>—</td></tr>
            {[...summary.independent, ...summary.combinations].map(row => (
              <tr key={row.rules.join('|')}>
                <th scope="row">{row.rules.length === 1 ? label(row.rules[0]) : 'Primary scan age or any price rule'}</th>
                <MetricsCells value={row} />
                <td>{row.trades_flagged}</td><td>{row.losing_trades_avoided}</td>
                <td>{row.profitable_trades_missed}</td><td>{row.missing_rule_evidence}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>Missing evidence by field: {Object.entries(summary.missing_evidence)
        .map(([field, count]) => `${label(field)} (${count})`).join(', ') || 'None'}</p>
      {summary.overlaps.length > 0 && <details><summary>Overlapping flags</summary>
        <ul>{summary.overlaps.map(pair => <li key={pair.rules.join('|')}>{pair.rules.map(label).join(' + ')} · {pair.count}</li>)}</ul>
      </details>}
      {data.entries.length > 0 && <h4>Entries in the selected session</h4>}
      {data.entries.map(entry => <EntryExplanation key={entry.entry_id} entry={entry} />)}
    </>}
  </Card>;
}
