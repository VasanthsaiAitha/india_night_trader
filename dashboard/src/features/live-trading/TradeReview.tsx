import { useState, type FormEvent } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { InputField } from '../../components/InputField';
import { Select } from '../../components/Select';

async function request(path: string, body?: object) {
  const response = await fetch('/api/dashboard/' + path, {
    method: 'POST', headers: dashboardHeaders, body: body && JSON.stringify(body),
    signal: AbortSignal.timeout(30000), cache: 'no-store',
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || 'Request failed.');
  return data;
}

export function QuoteLookup() {
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  async function lookup() {
    setBusy(true);
    setMessage('Checking Kotak…');
    try {
      const quote = await request('kotak/quote');
      setMessage(quote.symbol + ' · Bid ₹' + quote.bid + ' · Ask ₹' + quote.ask + ' · Snapshot ' + quote.quote_time);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Quote unavailable.');
    } finally {
      setBusy(false);
    }
  }
  return <><Button disabled={busy} onClick={() => void lookup()}>Get fresh quote</Button>
    <p role="status">{message}</p></>;
}

export type IntradayResult = {
  trade_date: string; symbol?: string; gross_pnl: string;
  estimated_charges?: string | null; estimated_net_pnl?: string | null;
  actual_charges: string | null; net_pnl: string | null;
};

export function Statements({ results }: { results: IntradayResult[] }) {
  const [product, setProduct] = useState('CNC');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    setBusy(true);
    try {
      const result = await request('statements', { trade_date: '', ...fields, product });
      setMessage(result.message);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Statement reconciliation failed.');
    } finally {
      setBusy(false);
    }
  }
  return <Card title="Statement reconciliation">
    {results.map((row, index) => <p key={`${row.trade_date}-${index}`}>MIS {row.trade_date} {row.symbol} · Gross ₹{row.gross_pnl} ·
      Estimated charges {row.estimated_charges == null ? 'pending' : '₹' + row.estimated_charges} ·
      Estimated net {row.estimated_net_pnl == null ? 'pending' : '₹' + row.estimated_net_pnl} ·
      Actual charges {row.actual_charges === null ? 'pending' : '₹' + row.actual_charges} ·
      Actual net {row.net_pnl === null ? 'pending' : '₹' + row.net_pnl}</p>)}
    <details><summary>Record actual charges from contract notes and cash ledger</summary>
      <p>Use only the matched trade amounts. Count additional ledger debits such as DP fees once.
        Enter the combined net cash change, including its sign. Saving updates the local journal.</p>
      <form onSubmit={save}>
        <div className="setup-grid setup-row">
          <label>Statement product<Select value={product} onChange={event => setProduct(event.target.value)}>
            <option>CNC</option><option>MIS</option>
          </Select></label>
          {product === 'MIS' && <InputField label="India trade date" name="trade_date" type="date" required />}
          <InputField label="Buy fill ID" name="buy_fill" required />
          <InputField label="Sell fill ID" name="sell_fill" required />
          <InputField label="Buy note charges (₹)" name="buy_note" type="number" min="0" step="0.01" required />
          <InputField label="Sell note charges (₹)" name="sell_note" type="number" min="0" step="0.01" required />
          <InputField label="Additional ledger charges (₹)" name="ledger_extra" type="number" min="0" step="0.01" required />
          <InputField label="Combined ledger net (₹)" name="ledger_net" type="number" step="0.01" required />
        </div>
        <Button type="submit" disabled={busy}>Save matched charges</Button>
        <p role="status">{message}</p>
      </form>
    </details>
  </Card>;
}
