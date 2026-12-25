import { useEffect, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { KotakSessionPanel } from './KotakSessionPanel';
import { QuoteLookup, Statements, type IntradayResult } from './TradeReview';
import { SupervisedOrder } from './SupervisedOrder';

type Fill = { fill_id: string; quantity: number; price: string; timestamp: string; charges: string | null };
type OrderEvent = {
  kind: string; source: string; original_price: string | null; current_price: string | null;
  broker_state: string | null; broker_timestamp: string | null;
  reported_qty: number | null; executed_qty: number | null; recorded_at: string;
};
type Order = {
  tag: string; broker_id: string | null; symbol: string; side: 'B' | 'S'; state: string;
  broker_state: string | null; limit_price: string; original_limit_price?: string | null;
  submitted_at: string; broker_timestamp: string | null;
  actions?: { action: string; status: string; requested_price: string | null }[];
  events?: OrderEvent[]; externally_modified?: boolean;
  cancel_requested: number; executed_quantity: number; fills: Fill[];
};
type Journal = {
  writes_enabled?: boolean;
  sync_failed?: boolean;
  mis_orders?: Order[];
  mis_results?: IntradayResult[];
  mis_positions?: Journal['positions'];
  mis_positions_as_of?: string | null;
  mis_risk?: { level: 'clear' | 'watch' | 'exit' | 'urgent'; message: string; quantity: number };
  inventory?: {
    state: string; message: string; matched_quantity: number; gross_pnl: string | null;
    actual_charges: string | null; net_pnl: string | null; estimated_charges: string | null;
    estimated_net_pnl: string | null;
  };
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

  const orders = [
    ...(journal?.orders ?? []).map(order => ({ ...order, product: 'CNC' })),
    ...(journal?.mis_orders ?? []).map(order => ({ ...order, product: 'MIS' })),
  ];
  const inventory = journal?.inventory;
  const risk = journal?.mis_risk;
  const money = (value: string | null) => value == null ? 'Pending' : '₹' + value;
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
      <p>Refresh broker data to sync orders, fills and inventory. Check the trade book for execution.</p>
      {journal?.sync_failed && <p role="alert">Broker sync failed. Displayed records may be stale. Check Kotak and refresh.</p>}
      <QuoteLookup />
      {risk && <p role={risk.level === 'clear' ? 'status' : 'alert'}>
        <strong>MIS · {risk.level.toUpperCase()}</strong> · {risk.message}
      </p>}
      {statusError && <p role="alert">{statusError}</p>}
      {actionError && <p role="alert">{actionError}</p>}
      {journal?.halted ? <p role="status">Emergency stop active. Check Kotak for pending orders and positions.</p> :
        <Button disabled={!journal || busy} onClick={() => void action('halt')}>Emergency Stop</Button>}
      {journal?.funds && <p>Historical funds snapshot · See session panel for availability · Checked {journal.funds_as_of}</p>}
      {cancelId && <p role="status">Cancellation flagged. Preview and confirm cancellation for {cancelId} under Supervised orders.</p>}
    </Card>
    <SupervisedOrder enabled={Boolean(journal?.writes_enabled && !statusError)}
      halted={Boolean(journal?.halted)} orders={orders} symbol={journal?.test_holding?.symbol} />
    {inventory && <Card title="CNC reconciliation">
      <p>{inventory.message}</p>
      <dl>
        <div><dt>Matched shares</dt><dd>{inventory.matched_quantity}</dd></div>
        <div><dt>Gross P&amp;L</dt><dd>{money(inventory.gross_pnl)}</dd></div>
        <div><dt>Estimated charges</dt><dd>{money(inventory.estimated_charges)}</dd></div>
        <div><dt>Estimated net P&amp;L</dt><dd>{money(inventory.estimated_net_pnl)}</dd></div>
        <div><dt>Actual charges</dt><dd>{money(inventory.actual_charges)}</dd></div>
        <div><dt>Actual net P&amp;L</dt><dd>{money(inventory.net_pnl)}</dd></div>
      </dl>
    </Card>}
    <Card title="Test orders">
      {orders.length ? <DataTable columns={['Order ID / tag', 'Product', 'Symbol', 'Side', 'Status', 'Executed', 'Limit', 'Timestamp', 'Cancellation']}>
        {orders.map(order => <tr key={order.tag}>
          <td>{order.broker_id ?? 'Unconfirmed'}<br /><small>{order.tag}</small></td>
          <td>{order.product}</td>
          <td>{order.symbol}</td>
          <td>{order.side === 'B' ? 'Buy' : 'Sell'}</td>
          <td>{order.state}{order.broker_state && order.broker_state !== order.state && <small> · Broker: {order.broker_state}</small>}
            {order.externally_modified && <div role="status">External broker change recorded</div>}
            {order.events?.map((item, index) => <div key={`${item.kind}-${item.recorded_at}-${index}`}>
              {item.kind.replaceAll('_', ' ').toLowerCase()}
              {item.original_price != null && item.current_price != null &&
                ` · ₹${item.original_price} → ₹${item.current_price}`}
              {item.broker_state && ` · ${item.broker_state}`}
              {item.broker_timestamp && ` · ${item.broker_timestamp}`}
            </div>)}
            {order.actions?.map(item => <div key={item.action}>{item.action} · {item.status}
              {item.requested_price && ' ₹' + item.requested_price}</div>)}</td>
          <td>{order.executed_quantity} / 1</td>
          <td>₹{order.limit_price}
            {order.original_limit_price && order.original_limit_price !== order.limit_price &&
              <small> · Original ₹{order.original_limit_price}</small>}</td>
          <td>{order.broker_timestamp || order.submitted_at}</td>
          <td>{order.product === 'CNC' && order.broker_id && ['PENDING', 'PARTIAL'].includes(order.state) &&
            <Button disabled={busy || Boolean(order.cancel_requested)}
              onClick={() => void action(`orders/${order.broker_id}/request-cancel`, order.broker_id!)}>
              {order.cancel_requested ? 'Flagged for cancellation' : 'Flag for cancellation'}
            </Button>}</td>
        </tr>)}
      </DataTable> : <p>No test orders recorded.</p>}
    </Card>
    <Card title="Confirmed broker fills">
      {orders.some(order => order.fills.length) ? <DataTable columns={['Order ID', 'Fill ID', 'Shares', 'Price', 'Timestamp', 'Actual charges']}>
        {orders.flatMap(order => order.fills.map(fill =>
          <tr key={`${order.tag}-${fill.fill_id}`}><td>{order.broker_id}</td><td>{fill.fill_id}</td><td>{fill.quantity}</td>
            <td>₹{fill.price}</td><td>{fill.timestamp}</td>
            <td>{fill.charges ?? 'See Kotak contract note'}</td></tr>
        ))}
      </DataTable> : <p>No executions confirmed by the trade book.</p>}
    </Card>
    <Statements results={journal?.mis_results ?? []} />
    <Card title="Intraday positions">
      <p>{journal?.mis_positions_as_of ? 'Last broker refresh: ' + journal.mis_positions_as_of : 'Awaiting MIS sync.'}</p>
      {journal?.mis_positions?.length ? <DataTable columns={['Symbol', 'Net shares', 'Broker timestamp']}>
        {journal.mis_positions.map((position, index) => <tr key={position.token + index}>
          <td>{position.symbol}</td><td>{position.net_quantity}</td><td>{position.timestamp}</td>
        </tr>)}
      </DataTable> : journal?.mis_positions_as_of && <p>No MIS positions returned.</p>}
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
