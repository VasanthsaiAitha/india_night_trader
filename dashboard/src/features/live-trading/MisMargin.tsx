import { useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { InputField } from '../../components/InputField';

type Preview = {
  symbol: string;
  price_source: 'current_ask' | 'hypothetical_limit';
  limit: string;
  budget: string;
  bid: string | null;
  ask: string | null;
  quote_time: string | null;
  quote_error: string | null;
  avlCash: string | null;
  ordMrgn: string | null;
  insufFund: string | null;
  rmsVldtd: string | null;
  stat: string | null;
  stCode: string | number | null;
  rms_passed: boolean;
  estimated_purchase: string | null;
  estimated_buy_fees: string | null;
  estimated_exit_fees_same_price: string | null;
  required_cash: string | null;
  reserve: string | null;
  verified_cash: string | null;
  verified_cash_source: string | null;
  net: string | null;
  funded: boolean | null;
  funding_error: string | null;
  eligibility: string;
};

const money = (value?: string | null) => value == null ? 'Unavailable' : '₹' + value;

export function MisMargin() {
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [checkedAt, setCheckedAt] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const symbol = String(data.get('symbol')).toUpperCase().trim();
    const budget = String(data.get('budget'));
    const limit = String(data.get('limit')).trim();
    setBusy(true);
    setPreview(undefined);
    setError('');
    try {
      const response = await fetch('/api/dashboard/mis-margin', {
        method: 'POST', headers: { 'X-Night-Trader-Dashboard': '1', 'Content-Type': 'application/json' },
        body: JSON.stringify(limit ? {symbol, budget, limit} : {symbol, budget}),
        signal: AbortSignal.timeout(45000),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Margin check failed.');
      setPreview(body);
      setCheckedAt(new Date().toLocaleString());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Margin check failed.');
    } finally {
      setBusy(false);
    }
  }
  return <Card title="Read-only MIS margin preview">
    <form onSubmit={submit} onChange={() => { setPreview(undefined); setError(''); }}>
      <div className="setup-grid">
        <InputField label="NSE trading symbol" name="symbol" placeholder="SYMBOL-EQ" required disabled={busy} />
        <InputField label="Preview budget (₹)" name="budget" min="0.01" step="0.01" type="number" required disabled={busy} />
        <InputField label="Hypothetical limit (₹, optional)" name="limit" type="number" min="0.01" step="0.01" disabled={busy} />
      </div>
      <p>Leave the limit blank to use a fresh ask. Enter a price to request a broker estimate at that price.</p>
      <Button type="submit" disabled={busy}>Check one-share MIS margin</Button>
    </form>
    {error && <p role="alert">{error}</p>}
    {preview && <>
      <h3>{preview.symbol} · 1 share at {money(preview.limit)}</h3>
      <p>{preview.price_source === 'hypothetical_limit' ? 'Hypothetical price' : 'Observed ask'} · Checked {checkedAt}</p>
      {preview.quote_error && <p role="status">{preview.quote_error}</p>}
      <dl>
        <div><dt>Bid / ask</dt><dd>{money(preview.bid)} / {money(preview.ask)}</dd></div>
        {preview.quote_time && <div><dt>Quote time</dt><dd>{new Date(preview.quote_time).toLocaleString()}</dd></div>}
        <div><dt>Broker margin preview</dt><dd>{preview.rms_passed ? 'Passed' : 'Unverified or rejected'}</dd></div>
        <div><dt>Available margin (avlCash)</dt><dd>{money(preview.avlCash)}</dd></div>
        <div><dt>Required margin (ordMrgn)</dt><dd>{money(preview.ordMrgn)}</dd></div>
        <div><dt>Insufficient funds (insufFund)</dt><dd>{preview.insufFund ?? 'Unavailable'}</dd></div>
        <div><dt>Broker status (stat / stCode / rmsVldtd)</dt><dd>{[preview.stat, preview.stCode, preview.rmsVldtd].map(v => v ?? 'Unavailable').join(' / ')}</dd></div>
        <div><dt>Estimated purchase including buy fees</dt><dd>{money(preview.estimated_purchase)}</dd></div>
        <div><dt>Estimated buy / exit fees at this price</dt><dd>{money(preview.estimated_buy_fees)} / {money(preview.estimated_exit_fees_same_price)}</dd></div>
        <div><dt>Charge reserve</dt><dd>{money(preview.reserve)}</dd></div>
        <div><dt>Required cash including reserve</dt><dd>{money(preview.required_cash)}</dd></div>
        <div><dt>Buying power (Net)</dt><dd>{money(preview.net)}</dd></div>
        <div><dt>Cash supported by Limits for real buys</dt><dd>{money(preview.verified_cash)}
          {preview.verified_cash_source && <span> (source: {preview.verified_cash_source})</span>}</dd></div>
        <div><dt>Application funding check</dt><dd>{preview.funded === true ? 'Covered at the preview price' : preview.funded === false ? 'Insufficient or unverified' : 'Unavailable'}</dd></div>
      </dl>
      {preview.funding_error && <p>{preview.funding_error}</p>}
      <p>{preview.eligibility}</p>
    </>}
  </Card>;
}
