import { useEffect, useRef, useState } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';

type Session = {
  enabled: boolean;
  state: 'idle' | 'running' | 'stopping' | 'stopped' | 'complete' | 'incomplete' | 'failed';
  paused: boolean;
  error: string | null;
  capital?: { allocated: number; reserved: number; deployed: number; remaining: number };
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
  return (
    <Card title="Paper session controls">
      <p role="status">{stateLabels[session.state]}{session.paused && ' · New entries paused'}</p>
      {(actionError || statusError || session.error) &&
        <p role="alert">{actionError || statusError || session.error}</p>}
      {session.capital && <p>Paper capital: {rupees.format(session.capital.allocated / 100)} allocated · {rupees.format(session.capital.reserved / 100)} reserved · {rupees.format(session.capital.deployed / 100)} deployed · {rupees.format(session.capital.remaining / 100)} remaining</p>}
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
