import { useEffect, useState } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { DataTable } from './components/DataTable';
import { KotakSessionPanel } from './KotakSessionPanel';

type Fill = { fill_id: string; quantity: number; price: string; timestamp: string; charges: string | null };
type Order = {
  tag: string; broker_id: string | null; symbol: string; side: 'B' | 'S'; state: string;
  broker_state: string | null; limit_price: string; submitted_at: string; broker_timestamp: string | null;
  cancel_requested: number; executed_quantity: number; fills: Fill[];
};
type Journal = {
  mode: 'PAPER' | 'LIVE_TEST'; halted: boolean; orders: Order[];
  positions: { token: string; symbol: string; net_quantity: number; timestamp: string }[];
  positions_as_of: string | null;
  session?: {
    state: 'ACTIVE' | 'AUTHENTICATING' | 'AUTH_FAILED' | 'EXPIRED' | 'CLOSED';
    last_successful_request_at?: string;
    reconciliation_required?: boolean;
    positions_require_attention?: boolean;
  };
  test_holding?: { symbol: string; quantity: number; sellable: number } | null;
  funds?: { cash: string; net: string } | null;
  funds_as_of?: string | null;
};

export function LiveExecutionTest() {
  const [journal, setJournal] = useState<Journal>();
  const [statusError, setStatusError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [cancelId, setCancelId] = useState<string>();

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      try {
        const response = await fetch('/api/live-test', { cache: 'no-store',
          signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5000)]) });
        if (!response.ok) throw new Error();
        const data: Journal = await response.json();
        if (!lifetime.signal.aborted) {
          setJournal(data);
          setStatusError('');
        }
      } catch {
        if (!lifetime.signal.aborted) setStatusError('Could not read the live-test journal.');
      } finally {
        if (!lifetime.signal.aborted) timer = window.setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      lifetime.abort();
      window.clearTimeout(timer);
    };
  }, []);

  async function action(path: string, orderId?: string) {
    setBusy(true);
    setActionError('');
    try {
      const response = await fetch(`/api/live-test/${path}`, {
        method: 'POST',
        headers: { 'X-Live-Test-Control': '1' },
        signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) {
        const result = await response.json();
        throw new Error(typeof result.detail === 'string' ? result.detail : 'Action failed.');
      }
      if (orderId) setCancelId(orderId);
      else setJournal(current => current && { ...current, halted: true });
    } catch (error) {
      setActionError(error instanceof Error ? error.message : 'Action failed.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <KotakSessionPanel />
    <Card title="Live Execution Test">
      <p>{journal?.mode ?? 'PAPER'} · LIVE_AUTO disabled</p>
      {journal?.session && <>
        <p>Kotak session: {journal.session.state.toLowerCase().replaceAll('_', ' ')}</p>
        {journal.session.last_successful_request_at &&
          <p>Last successful broker request: <time dateTime={journal.session.last_successful_request_at}>
            {new Date(journal.session.last_successful_request_at).toLocaleString()}
          </time></p>}
        {journal.session.positions_require_attention &&
          <p role="alert">Check Kotak for positions or unconfirmed orders. Reconnect and sync before submitting an order.</p>}
        {journal.session.reconciliation_required && !journal.session.positions_require_attention &&
          <p role="alert">Order submission is paused. Reconnect and sync the broker records.</p>}
      </>}
      <p>Use the local terminal to authorize every broker action. Sync the journal from the terminal to refresh broker data.</p>
      {statusError && <p role="alert">{statusError}</p>}
      {actionError && <p role="alert">{actionError}</p>}
      {journal?.halted ? <p role="status">Emergency stop active. Check Kotak for pending orders and positions.</p> :
        <Button disabled={!journal || busy} onClick={() => void action('halt')}>Emergency Stop</Button>}
      {journal?.funds && <p>Broker-reported cash ₹{journal.funds.cash} · Checked {journal.funds_as_of}</p>}
      {cancelId && <p role="status">Cancellation flagged. In the local terminal, confirm <code>cancel --order-id {cancelId}</code>.</p>}
    </Card>
    <Card title="Test orders">
      {journal?.orders.length ? <DataTable columns={['Order ID / tag', 'Symbol', 'Side', 'Status', 'Executed', 'Limit', 'Timestamp', 'Cancellation']}>
        {journal.orders.map(order => <tr key={order.tag}>
          <td>{order.broker_id ?? 'Unconfirmed'}<br /><small>{order.tag}</small></td>
          <td>{order.symbol}</td>
          <td>{order.side === 'B' ? 'Buy' : 'Sell'}</td>
          <td>{order.state}{order.broker_state && order.broker_state !== order.state && <small> · Broker: {order.broker_state}</small>}</td>
          <td>{order.executed_quantity} / 1</td>
          <td>₹{order.limit_price}</td>
          <td>{order.broker_timestamp || order.submitted_at}</td>
          <td>{order.broker_id && ['PENDING', 'PARTIAL'].includes(order.state) &&
            <Button disabled={busy || Boolean(order.cancel_requested)}
              onClick={() => void action(`orders/${order.broker_id}/request-cancel`, order.broker_id!)}>
              {order.cancel_requested ? 'Flagged for cancellation' : 'Flag for cancellation'}
            </Button>}</td>
        </tr>)}
      </DataTable> : <p>No test orders recorded.</p>}
    </Card>
    <Card title="Confirmed broker fills">
      {journal?.orders.some(order => order.fills.length) ? <DataTable columns={['Order ID', 'Fill ID', 'Shares', 'Price', 'Timestamp', 'Actual charges']}>
        {journal.orders.flatMap(order => order.fills.map(fill =>
          <tr key={`${order.tag}-${fill.fill_id}`}><td>{order.broker_id}</td><td>{fill.fill_id}</td><td>{fill.quantity}</td>
            <td>₹{fill.price}</td><td>{fill.timestamp}</td>
            <td>{fill.charges ?? 'See Kotak contract note'}</td></tr>
        ))}
      </DataTable> : <p>No executions confirmed by the trade book.</p>}
    </Card>
    <Card title="Broker NSE cash delivery positions">
      <p>{journal?.positions_as_of ? `Last broker refresh: ${journal.positions_as_of}` : 'Broker positions have not been synchronized.'}</p>
      {journal?.test_holding && <p>{journal.test_holding.symbol} holdings · {journal.test_holding.quantity} held · {journal.test_holding.sellable} sellable</p>}
      {journal?.positions.length ? <DataTable columns={['Symbol', 'Net shares', 'Broker timestamp']}>
        {journal.positions.map((position, index) => <tr key={`${position.token}-${index}`}>
          <td>{position.symbol}</td><td>{position.net_quantity}</td><td>{position.timestamp}</td>
        </tr>)}
      </DataTable> : journal?.positions_as_of && <p>No NSE CNC positions returned.</p>}
    </Card>
  </>;
}
