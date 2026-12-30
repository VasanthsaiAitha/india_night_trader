import { useEffect, useState } from 'react';

type Book = Record<'starting_capital_paise' | 'equity_paise' | 'realized_pnl_paise' |
  'unrealized_pnl_paise' | 'fees_paid_paise' | 'open' | 'completed', number>;
type Snapshot = {
  state: string; at: string; stale: boolean; branch?: string; commit?: string;
  clock?: {at: string; last_offset_ms: number; service: string};
  positions?: {strategy:string; symbol:string; quantity:number}[];
  trades?: {strategy:string; symbol:string; quantity:number; exit_at:string; net_pnl_paise:number}[];
  portfolios: Record<string, Book>; manifest_available: boolean; quote_age_max?: number;
  health: {market_data_source?: string; maximum_quote_gap_seconds?: number;
    seconds_since_accepted_quote?: number; rest_spacing?: {minimum_request_interval_seconds?: number};
    consecutive_feed_failures?: number; feed_recoveries?: number;
    process?: {cpu_percent?: number; memory_bytes?: number}};
};
const money = (p: number) => (p / 100).toLocaleString('en-IN', {minimumFractionDigits: 2});

export function StandalonePaper() {
  const [data, setData] = useState<Snapshot>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const response = await fetch('/api/standalone-paper', {signal: controller.signal});
        if (!response.ok) throw Error();
        setData(await response.json());
        setError(false);
      } catch { if (!controller.signal.aborted) setError(true); }
      finally { if (!controller.signal.aborted) timer = window.setTimeout(refresh, 15000); }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);
  const h = data?.health;
  return <main><h1>Standalone PAPER session</h1>
    {error && <p role="alert">Snapshot unavailable. Any displayed values are stale.</p>}
    {data && <><p>{data.state} · Heartbeat {data.at} {data.stale && data.state === 'running' && '· Stale heartbeat'}</p>
      <p>{data.branch ?? 'Branch unavailable'} · {data.commit ?? 'Commit unavailable'}</p>
      <table><caption>Independent portfolios (INR)</caption><thead><tr>{['Strategy','Starting capital','Equity','Realized','Unrealized','Charges','Open positions','Closed trades'].map(k => <th key={k}>{k}</th>)}</tr></thead>
      <tbody>{Object.entries(data.portfolios).map(([name,b]) => <tr key={name}><th>{name}</th>
        {[b.starting_capital_paise,b.equity_paise,b.realized_pnl_paise,b.unrealized_pnl_paise,b.fees_paid_paise].map((v,i) => <td key={i}>{money(v)}</td>)}<td>{b.open}</td><td>{b.completed}</td></tr>)}</tbody></table>
      <p>{h?.market_data_source} · Maximum quote gap {h?.maximum_quote_gap_seconds ?? '—'} s · Maximum accepted age {data.quote_age_max ?? '—'} s · Last accepted quote {h?.seconds_since_accepted_quote ?? '—'} s before heartbeat</p>
      <p>Minimum REST spacing {h?.rest_spacing?.minimum_request_interval_seconds ?? '—'} s · Consecutive failures {h?.consecutive_feed_failures ?? '—'} · Recoveries {h?.feed_recoveries ?? '—'}</p>
      <p>CPU {h?.process?.cpu_percent ?? '—'}% · Working set {h?.process?.memory_bytes ? (h.process.memory_bytes / 1048576).toFixed(1) : '—'} MiB</p>
      <p>{data.clock ? `Clock offset ${data.clock.last_offset_ms} ms at ${data.clock.at} · Windows Time ${data.clock.service}` : 'Clock offset unmeasured'}</p>
      <details><summary>Open positions</summary><ul>{data.positions?.map(p =>
        <li key={p.strategy+p.symbol}>{p.strategy} · {p.symbol} · {p.quantity} shares</li>)}</ul></details>
      <details><summary>Completed trades</summary><ul>{data.trades?.map(t =>
        <li key={t.strategy+t.symbol+t.exit_at}>{t.exit_at} · {t.strategy} · {t.symbol} · {t.quantity} shares · INR {money(t.net_pnl_paise)}</li>)}</ul></details>
      <p>Report available · Evidence manifest {data.manifest_available ? 'available' : 'unavailable'}</p></>}
  </main>;
}
