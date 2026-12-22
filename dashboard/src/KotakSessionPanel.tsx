import { useEffect, useState, type FormEvent } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { CashEvidence, type Reconciliation } from './CashEvidence';
import { MisMargin } from './MisMargin';
import { InputField } from './components/InputField';

type Status = {
  health?: Record<string, string>; stale?: boolean;
  available_cash: string | null;
  available_cash_source: string | null;
  net_funds: string | null;
  cash_reconciliation?: Reconciliation;
  reported_notional_cash?: string;
  reported_collateral?: string | null;
  funds_as_of: string | null;
  session_date?: string;
  current_trading_date?: string;
  session_matches_trading_date?: boolean;
  mis_broker_cutoff_ist?: string;
  rms_preflight_required?: boolean;
  mis_eligibility_confirmed?: boolean;
  mis_cutoff_confirmed?: boolean;
  capital: {
    allocated: string; reserved: string; deployed: string; remaining: string;
    deployed_mis?: string; reusable_capital?: string; realized_pnl?: string;
    gross_realized_pnl?: string; estimated_charges?: string; estimated_net_pnl?: string;
    actual_charges?: string | null; net_pnl?: string | null;
    cumulative_daily_spending?: string; mis_entries_today?: number | string; mis_daily_limit?: number | string;
  } | null;
  connected_here: boolean;
  session: { state: string; last_successful_request_at?: string; expires_at?: string | null;
    successful_requests?: number } | null;
};

export const dashboardHeaders = { 'X-Night-Trader-Dashboard': '1', 'Content-Type': 'application/json' };

function localTime(value: string) {
  return new Date(value).toLocaleString();
}

export function KotakSessionPanel() {
  const [status, setStatus] = useState<Status>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const active = status?.connected_here && status.session?.state === 'ACTIVE';

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      try {
        const response = await fetch('/api/dashboard/kotak', { headers: dashboardHeaders, cache: 'no-store',
          signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5000)]) });
        if (!response.ok) throw new Error();
        const value: Status = await response.json();
        if (!lifetime.signal.aborted) setStatus(value);
      } catch {
        if (!lifetime.signal.aborted) { setStatus(undefined); setError('Could not read Kotak session status.'); }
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

  async function apply(action: string, body?: Record<string, string>) {
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const response = await fetch('/api/dashboard/kotak/' + action, {
        method: 'POST', headers: dashboardHeaders, body: body && JSON.stringify(body),
        signal: AbortSignal.timeout(120000),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Kotak request failed.');
      setStatus(result);
      setMessage(action === 'cash-evidence' ? 'Cash observation recorded.' : action === 'budget' ? 'Live-test budget saved.' : action === 'disconnect'
        ? 'Disconnected. The terminal can now sign in for a supervised order.' : 'Kotak broker data refreshed.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Kotak request failed.');
    } finally {
      setBusy(false);
    }
  }

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const code = String(new FormData(form).get('totp') ?? '');
    form.reset();
    void apply('signin', { totp: code });
  }

  return <><Card title="Kotak connection and live-test budget">
    <p>Connection: {status?.session?.state.toLowerCase().replaceAll('_', ' ') ?? 'closed'}</p>
    {status?.session?.last_successful_request_at &&
      <p>Last successful API request: {localTime(status.session.last_successful_request_at)}</p>}
    {active && <p>Session expires: {status?.session?.expires_at
      ? localTime(status.session.expires_at) : 'Kotak has not reported an expiry time.'}</p>}
    {active && status?.session?.successful_requests != null &&
      <p>Successful requests on this session: {status.session.successful_requests}</p>}
    {!active && <form onSubmit={signIn}>
      <InputField name="totp" label="Current Kotak TOTP" type="password" autoComplete="off"
        inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required />
      <Button type="submit" disabled={busy}>Sign in to Kotak</Button>
    </form>}
    <div className="session-actions">
      <Button type="button" disabled={busy || !active} onClick={() => void apply('refresh')}>Refresh broker data</Button>
      <Button type="button" disabled={busy || !status?.connected_here}
        onClick={() => void apply('disconnect')}>Disconnect Kotak</Button>
    </div>
    {Object.entries(status?.health ?? {}).map(([api, state]) => <div key={api}>{api} · {state}</div>)}
    {status?.stale && <p role="status">Funds stale or unavailable. Last successful refresh {status.funds_as_of ? localTime(status.funds_as_of) : 'never'}. Fresh verification required for entries.</p>}
    {status?.available_cash != null && <p>Effective available balance ₹{status.available_cash}
      {status.available_cash_source && <span> (source: {status.available_cash_source})</span>}
      · Broker buying power (Net) ₹{status.net_funds}
      {status.funds_as_of && ' · Checked ' + localTime(status.funds_as_of)}</p>}
    {status?.reported_notional_cash != null && <p>Broker-reported NotionalCash ₹{status.reported_notional_cash}
      {' · CollateralValue '}{status.reported_collateral == null ? 'unavailable' : '₹' + status.reported_collateral}</p>}
    {status && <CashEvidence comparison={status.cash_reconciliation} disabled={busy || !active}
      onSave={body => void apply('cash-evidence', body)} />}
    {status?.capital && <>
      <p>Budget allocation uses buying power. Real buys separately require verified cash for the full cost.</p>
      <dl>
        <dt>Allocated</dt><dd>₹{status.capital.allocated}</dd>
        <dt>Reserved</dt><dd>₹{status.capital.reserved}</dd>
        <dt>Deployed</dt><dd>₹{status.capital.deployed}
          {status.capital.deployed_mis != null && ` (MIS ₹${status.capital.deployed_mis})`}</dd>
        <dt>Reusable capital</dt><dd>₹{status.capital.reusable_capital ?? status.capital.remaining}</dd>
        {status.capital.realized_pnl != null && <>
          <dt>Realized P&amp;L in capital</dt><dd>₹{status.capital.realized_pnl}</dd>
          <dt>Gross realized P&amp;L today</dt><dd>₹{status.capital.gross_realized_pnl ?? '0.00'}</dd>
          <dt>Estimated charges</dt><dd>₹{status.capital.estimated_charges ?? '0.00'}</dd>
          <dt>Estimated net P&amp;L</dt><dd>₹{status.capital.estimated_net_pnl ?? '0.00'}</dd>
          <dt>Actual charges</dt><dd>{status.capital.actual_charges == null ? 'Pending contract notes' : '₹' + status.capital.actual_charges}</dd>
        </>}
        {status.capital.cumulative_daily_spending != null &&
          <div><dt>Cumulative daily spending</dt><dd>₹{status.capital.cumulative_daily_spending}</dd></div>}
        {status.capital.mis_entries_today != null &&
          <div><dt>MIS entries today</dt><dd>{status.capital.mis_entries_today}{status.capital.mis_daily_limit != null && ` / ${status.capital.mis_daily_limit}`}</dd></div>}
      </dl>
      <form key={status.capital.allocated} onSubmit={event => {
        event.preventDefault();
        const budget = String(new FormData(event.currentTarget).get('budget') ?? '');
        void apply('budget', { budget });
      }}>
        <InputField name="budget" label="Daily live-test budget (₹)" type="number" min="0.01" step="0.01"
          list="live-budget-presets" defaultValue={status.capital.allocated} required disabled={!active} />
        <datalist id="live-budget-presets">{[100, 200, 500, 1000, 5000, 10000].map(value =>
          <option key={value} value={value} />)}</datalist>
        <Button type="submit" disabled={busy || !active}>Save live-test budget</Button>
      </form>
    </>}
    {status && <>
      <h4>Trading date (NSE calendar)</h4>
      <p>Current IST: {new Date(status.current_trading_date || '').toLocaleString(undefined, { timeZone: 'Asia/Kolkata' })}</p>
      <p>NSE trading date: <strong>{status.current_trading_date ?? '—'}</strong>
        {status.session_date && <span> · Policy session: {status.session_date}</span>}
        {status.session_matches_trading_date === false && <span role="alert"> · Session date does not match today's trading date</span>}
      </p>
      {active && <>
        <form onSubmit={event => {
          event.preventDefault();
          const form = event.currentTarget;
          const date = String(new FormData(form).get('date') ?? '');
          void apply('trading-date', { date });
        }}>
          <InputField name="date" type="date" label="Set policy session date" required disabled={busy} />
          <Button type="submit" disabled={busy || !active}>Set session date</Button>
        </form>
      </>}
    </>}
    {status && <>
      <h4>MIS policy (order-specific RMS preflight)</h4>
      <p>MIS eligibility is validated order-specifically through an authenticated
        RMS margin check before each order. It is not a daily manual confirmation.</p>
      <dl>
        <div><dt>Broker cutoff (IST)</dt>
          <dd>{status.mis_broker_cutoff_ist ?? '—'}</dd></div>
        <div><dt>RMS preflight required</dt>
          <dd>{status.rms_preflight_required === true ? 'Yes' : 'No'}</dd></div>
      </dl>
      {active && <>
        <form onSubmit={event => {
          event.preventDefault();
          const form = event.currentTarget;
          void apply('mis-policy', {
            ...(new FormData(form).get('mis_broker_cutoff_ist') ? { mis_broker_cutoff_ist: String(new FormData(form).get('mis_broker_cutoff_ist')) } : {}),
          });
        }}>
          <InputField name="mis_broker_cutoff_ist" type="time" label="Broker cutoff (IST)" defaultValue="15:05" disabled={busy} />
          <p>Set broker cutoff only after verifying with Kotak. Internal safety cutoffs (14:30 entry, 14:45 exit) still apply.</p>
          <Button type="submit" disabled={busy || !active}>Save MIS policy</Button>
        </form>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
  </Card>
    {active && <MisMargin />}
  </>;
}
