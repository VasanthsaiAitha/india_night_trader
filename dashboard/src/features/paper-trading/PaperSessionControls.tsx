import { useEffect, useRef, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import type { StrategyVerification } from '../reports/report';

type StrategyStatus = {
  signal_as_of?: string | null;
  session_date?: string;
  signal_mode?: string;
  data_source?: string;
  quote_source?: string;
  strategies?: string[];
  scan?: {
    as_of?: string | null;
    universe_size?: number;
    master_size?: number;
    screened_count?: number;
    shortlist_size?: number;
    sampled_count?: number;
    evaluated_count?: number;
    rejected_count?: number;
  } | null;
  scan_error?: string | null;
  performance?: {
    total_trades?: number;
    net_pnl_inr?: number;
    open_positions?: number;
  } | null;
  verification?: StrategyVerification | null;
  open_positions?: number;
  rejections_count?: number;
  outcome?: { status: string; detail: string } | null;
};

type Session = {
  enabled: boolean;
  state: 'idle' | 'running' | 'stopping' | 'stopped' | 'complete' | 'incomplete' | 'failed';
  paused: boolean;
  error: string | null;
  capital?: { allocated: number; reserved: number; deployed: number; remaining: number };
  strategy?: StrategyStatus;
};
type Action = 'start' | 'pause' | 'resume' | 'stop';

const stateLabels: Record<Session['state'], string> = {
  idle: 'Ready to start',
  running: 'Watching for paper quotes',
  stopping: 'Stopping and saving report',
  stopped: 'Stopped',
  complete: 'Session complete',
  incomplete: 'Session incomplete',
  failed: 'Watcher failed',
};
const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });

export function PaperSessionControls() {
  const [session, setSession] = useState<Session>();
  const [actionError, setActionError] = useState('');
  const [statusError, setStatusError] = useState('');
  const [busy, setBusy] = useState(false);
  const actionVersion = useRef(0);
  const actionPending = useRef(false);

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: number | undefined;

    async function refresh() {
      const version = actionVersion.current;
      try {
        if (actionPending.current) return;
        const response = await fetch('/api/session', {
          cache: 'no-store',
          signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5000)]),
        });
        if (!response.ok) throw new Error();
        const status: Session = await response.json();
        if (!lifetime.signal.aborted && actionVersion.current === version) {
          setSession(status);
          setStatusError('');
        }
      } catch {
        if (!lifetime.signal.aborted && actionVersion.current === version) setStatusError('Could not refresh session controls.');
      } finally {
        if (!lifetime.signal.aborted) timer = window.setTimeout(refresh, 2000);
      }
    }

    void refresh();
    return () => {
      lifetime.abort();
      window.clearTimeout(timer);
    };
  }, []);

  async function apply(action: Action) {
    if (actionPending.current) return;
    actionPending.current = true;
    actionVersion.current++;
    setBusy(true);
    setActionError('');
    try {
      const response = await fetch(`/api/session/${action}`, {
        method: 'POST',
        headers: { 'X-Paper-Control': '1' },
        signal: AbortSignal.timeout(5000),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Paper session action failed.');
      setSession(result);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : 'Paper session action failed.');
    } finally {
      actionPending.current = false;
      setBusy(false);
    }
  }

  if (!session?.enabled) {
    return statusError ? <p role="status">{statusError}</p> : null;
  }

  const running = session.state === 'running';
  const stopping = session.state === 'stopping';
  const strategy = session.strategy;
  const liveValidation = strategy?.signal_mode === 'live';
  const verification = strategy?.verification;
  const verifiedStrategies = Object.entries(verification?.strategies ?? {});
  return (
    <Card title="Paper session controls">
      <p role="status">{stateLabels[session.state]}{session.paused && ' · New entries paused'}</p>
      {(actionError || statusError || session.error) &&
        <p role="alert">{actionError || statusError || session.error}</p>}
      {session.capital && <p>Paper capital: {rupees.format(session.capital.allocated / 100)} allocated · {rupees.format(session.capital.reserved / 100)} reserved · {rupees.format(session.capital.deployed / 100)} deployed · {rupees.format(session.capital.remaining / 100)} remaining</p>}
      {strategy && <div className="strategy-session-status">
        <p>Automated strategy PAPER session · {liveValidation ? 'prospective live read-only validation' : 'historical cached signals'} · signals as of {strategy.signal_as_of ?? 'pending scan'}
          {strategy.strategies?.length ? ` · ${strategy.strategies.join(', ')}` : ''}</p>
        {(strategy.signal_mode || strategy.data_source || strategy.quote_source) && <p className="strategy-mode-status">
          Signal mode: {strategy.signal_mode ?? 'historical'} · data source: {strategy.data_source ?? 'historical_cache'}
          {strategy.quote_source ? ` · quote source: ${strategy.quote_source}` : ''}
        </p>}
        {strategy.scan && (liveValidation ? <p>
          Live scan: {strategy.scan.sampled_count ?? 0} watchlist sampled · {strategy.scan.evaluated_count ?? 0} evaluated · {strategy.scan.rejected_count ?? 0} rejected
        </p> : <p>Scan: {strategy.scan.universe_size ?? 0} ranked · {strategy.scan.screened_count ?? 0} screened · {strategy.scan.shortlist_size ?? 0} shortlisted · {strategy.scan.evaluated_count ?? 0} evaluated · {strategy.scan.rejected_count ?? 0} rejected</p>)}
        {strategy.scan_error && <p>{strategy.scan_error}</p>}
        {strategy.outcome && <p>Outcome: {strategy.outcome.status} · {strategy.outcome.detail}</p>}
        {strategy.performance && <p>Simulated trades: {strategy.performance.total_trades ?? 0} · net P&amp;L {rupees.format(strategy.performance.net_pnl_inr ?? 0)} · open positions {strategy.open_positions ?? strategy.performance.open_positions ?? 0} · rejections recorded {strategy.rejections_count ?? 0}</p>}
        {verification && <div className="strategy-verification">
          <h3>Live PAPER verification</h3>
          <p>
            {verification.paper_only ? 'Simulated PAPER only' : 'Simulated report'} ·
            {' '}real orders submitted {verification.real_orders_submitted ?? 0} ·
            {' '}LIVE_AUTO {verification.live_auto_enabled ? 'enabled' : 'disabled'} ·
            {' '}historical cache written {verification.historical_cache_written ? 'yes' : 'no'} ·
            {' '}holdout touched {verification.holdout_touched ? 'yes' : 'no'}
          </p>
          {verifiedStrategies.length > 0 && <ul>
            {verifiedStrategies.map(([name, item]) => (
              <li key={name}>
                <strong>{name}</strong>: signal {item.signal ?? 'unverified'} ·
                {' '}actionable signal {item.actionable_signal ?? 'unverified'} ·
                {' '}entry {item.entry ?? 'unverified'} · exit {item.exit ?? 'unverified'}
                {item.detail ? ` — ${item.detail}` : ''}
              </li>
            ))}
          </ul>}
          {verification.summary && <p>
            Verified entry strategies: {(verification.summary.entry_verified ?? []).join(', ') || 'none'} ·
            {' '}verified exit strategies: {(verification.summary.exit_verified ?? []).join(', ') || 'none'}
          </p>}
        </div>}
      </div>}
      <div className="session-actions">
        <Button disabled={busy || running || stopping} onClick={() => void apply('start')}>Start Paper Session</Button>
        <Button disabled={busy || !running} onClick={() => void apply(session.paused ? 'resume' : 'pause')}>
          {session.paused ? 'Resume New Entries' : 'Pause New Entries'}
        </Button>
        <Button disabled={busy || !running} onClick={() => void apply('stop')}>Stop Session</Button>
      </div>
      <p>Stopping saves the report and leaves any open paper positions visible.</p>
    </Card>
  );
}
