import { useEffect, useRef, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { InputField } from '../../components/InputField';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';

type Preview = {
  preview_id: string;
  challenge: string;
  expires_at: string;
  summary: string;
  details: Record<string, string>;
};

export type OpenOrder = {
  product: string;
  broker_id: string | null;
  symbol: string;
  side: string;
  state: string;
  limit_price: string;
};

async function request(action: 'preview' | 'confirm', body: Record<string, string>) {
  const response = await fetch('/api/dashboard/orders/' + action, {
    method: 'POST', headers: dashboardHeaders, body: JSON.stringify(body),
    signal: AbortSignal.timeout(90000), cache: 'no-store',
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || 'Kotak request failed.');
  return result;
}

export function SupervisedOrder({ enabled, halted, orders, symbol }: {
  enabled: boolean; halted: boolean; orders: OpenOrder[]; symbol?: string;
}) {
  const [selected,setSelected] = useState("");
  const [product, setProduct] = useState('CNC');
  const [action, setAction] = useState('buy');
  const [limit, setLimit] = useState('');
  const [orderId, setOrderId] = useState('');
  const [preview, setPreview] = useState<Preview>();
  const [confirmation, setConfirmation] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const pending = useRef(false);
  const amend = action === 'modify' || action === 'cancel';
  const eligible = orders.filter(order => order.product === product && order.broker_id &&
    (order.state === 'PENDING' || (action === 'cancel' && order.state === 'PARTIAL')));
  const blocked = !enabled || (halted && action !== 'cancel') ||
    (amend && !eligible.some(order => order.broker_id === orderId));

  useEffect(() => {
    if (!preview) return;
    const expire = () => {
      setPreview(undefined);
      setConfirmation('');
      setError('Preview expired or order changed. Review a fresh preview.');
    };
    if (blocked) { expire(); return; }
    const timer = window.setTimeout(expire, Math.max(0, Date.parse(preview.expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [preview, blocked]);

  async function submit() {
    if (blocked || pending.current || (preview && confirmation !== preview.challenge)) return;
    pending.current = true;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      if (preview) {
        setPreview(undefined);
        setConfirmation('');
        const result = await request('confirm', { preview_id: preview.preview_id, confirmation });
        setMessage(result.message);
        setOrderId('');
        setLimit('');
      } else {
        const body: Record<string, string> = { product, action };
        if (product === "MIS" && selected.trim()) body.symbol = selected.trim().toUpperCase();
        if (amend) body.order_id = orderId;
        if (action !== 'cancel') body.limit = limit;
        setPreview(await request('preview', body));
      }
    } catch (cause) {
      const reason = cause instanceof Error ? cause.message : 'Request failed.';
      setError(reason + (preview ? ' Sync the order and trade books before taking another action.' : ''));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <Card title="Supervised orders">
    <p>Real money · NSE cash · One share of {symbol ?? 'the configured stock'}. Each action needs your confirmation.</p>
    {!enabled && <p>Broker actions are locked. Check the dashboard session and local LIVE_TEST settings.</p>}
    {preview ? <>
      <h3>{preview.summary}</h3>
      <dl>{Object.entries(preview.details).map(([name, value]) =>
        <div key={name}><dt>{name.replaceAll('_', ' ')}</dt><dd>{String(value)}</dd></div>)}</dl>
      <p>Review by {new Date(preview.expires_at).toLocaleTimeString()} local time.</p>
      <InputField label={'Type ' + preview.challenge + ' to authorize'} autoComplete="off" spellCheck={false}
        value={confirmation} onChange={e => setConfirmation(e.target.value)} />
      <div className="session-actions">
        <Button disabled={busy || blocked || confirmation !== preview.challenge}
          onClick={() => void submit()}>Confirm real {action}</Button>
        <Button disabled={busy} onClick={() => { setPreview(undefined); setConfirmation(''); }}>Discard preview</Button>
      </div>
    </> : <form onSubmit={e => { e.preventDefault(); void submit(); }}>
      <div className="setup-grid setup-row">
        <label>Product<Select value={product} disabled={busy} onChange={e => {
          setProduct(e.target.value); setOrderId(''); setLimit('');
        }}>
          <option value="CNC">CNC delivery</option><option value="MIS">MIS intraday</option>
        </Select></label>
        {product === "MIS" && <InputField label="Reviewed MIS symbol (blank uses base policy)" value={selected} onChange={e=>setSelected(e.target.value)} />}
        <label>Action<Select value={action} disabled={busy} onChange={e => {
          setAction(e.target.value); setOrderId(''); setLimit('');
        }}>
          <option value="buy">Buy</option><option value="sell">{product === 'MIS' ? 'Sell to exit' : 'Sell'}</option>
          <option value="modify">Modify limit</option><option value="cancel">Cancel order</option>
        </Select></label>
        {amend && <label>Existing order<Select value={orderId} required disabled={busy}
          onChange={e => setOrderId(e.target.value)}>
          <option value="">Select an open order</option>
          {eligible.map(order => <option key={order.broker_id} value={order.broker_id!}>
            {order.broker_id} · {order.symbol} · {order.side} ₹{order.limit_price}
          </option>)}
        </Select></label>}
        {action !== 'cancel' && <InputField label="Limit price (₹)" type="number" min="0.01" step="0.01"
          value={limit} required disabled={busy} onChange={e => setLimit(e.target.value)} />}
      </div>
      {product === 'MIS' && <p>Stay available to confirm the exit. Verify fills and use Kotak Neo if the exit fails.</p>}
      <Button type="submit" disabled={busy || blocked}>Preview {action}</Button>
    </form>}
    {busy && <p role="status">Waiting for the backend…</p>}
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
  </Card>;
}
