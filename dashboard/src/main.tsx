import { useEffect, useRef, useState } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { DataTable } from './components/DataTable';
import { Metric } from './components/Metric';
import { NewYorkTime } from './components/NewYorkTime';
import { Select } from './components/Select';
import { createRoot } from 'react-dom/client';
import { isPaperReport, type Report } from './report';
import { LiveExecutionTest } from './LiveExecutionTest';
import { PaperSessionControls } from './PaperSessionControls';
import { PaperSessionSetup } from './PaperSessionSetup';
import { StrategyIntelligence } from './StrategyIntelligence';
import { HistoricalData } from './HistoricalData';
import './style.css';

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const money = (paise: number) => currency.format(paise / 100);
const signedCurrency = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', signDisplay: 'exceptZero',
});

function NightSky() {
  const sky = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const layer = sky.current;
    if (!layer) return;
    let frame = 0;

    function move(event: PointerEvent) {
      if (event.pointerType !== 'mouse') return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const x = event.clientX / window.innerWidth;
        const y = event.clientY / window.innerHeight;
        layer?.style.setProperty('--pointer-x', `${x * 100}%`);
        layer?.style.setProperty('--pointer-y', `${y * 100}%`);
        layer?.style.setProperty('--star-x', `${(x - 0.5) * 28}px`);
        layer?.style.setProperty('--star-y', `${(y - 0.5) * 28}px`);
        layer?.classList.add('night-sky-active');
      });
    }

    function reset() {
      cancelAnimationFrame(frame);
      layer?.classList.remove('night-sky-active');
      layer?.style.removeProperty('--star-x');
      layer?.style.removeProperty('--star-y');
    }

    window.addEventListener('pointermove', move, { passive: true });
    document.documentElement.addEventListener('pointerleave', reset);
    window.addEventListener('blur', reset);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('pointermove', move);
      document.documentElement.removeEventListener('pointerleave', reset);
      window.removeEventListener('blur', reset);
    };
  }, []);

  return <div ref={sky} className="night-sky" aria-hidden="true">
    <div className="pointer-glow" />
  </div>;
}

function App() {
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  const [side, setSide] = useState('all');
  const [view, setView] = useState<'report' | 'setup' | 'live' | 'intelligence'>('report');

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: number | undefined;

    async function loadReport() {
      try {
        const response = await fetch('/api/report', {
          signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5000)]),
        });
        if (response.status === 503) {
          setError('No paper report available. Waiting for the next refresh.');
          return;
        }
        if (!response.ok) throw new Error('Report request failed');
        const nextReport: unknown = await response.json();
        if (!isPaperReport(nextReport)) {
          if (!lifetime.signal.aborted) setError('The API returned an invalid paper report.');
          return;
        }
        if (!lifetime.signal.aborted) {
          setReport(nextReport);
          setError('');
        }
      } catch {
        if (!lifetime.signal.aborted) setError('Could not refresh the paper report.');
      } finally {
        if (!lifetime.signal.aborted) timer = window.setTimeout(loadReport, 5000);
      }
    }

    void loadReport();
    return () => {
      lifetime.abort();
      window.clearTimeout(timer);
    };
  }, []);

  const positions = Object.entries(report?.state.positions ?? {});
  const pnl = report ? report.equity - report.starting_cash : 0;
  const feedEvents = (report?.events ?? [])
    .filter(event => event.kind === 'BLOCK' || event.kind === 'FEED')
    .slice(-10)
    .reverse();
  const fills = report?.fills.filter(fill => side === 'all' || fill.side === side) ?? [];

  return (
    <main>
      <header>
        <h1>India Night Trader</h1>
        <p>Paper trading{report?.data_label === 'synthetic' && ' · Synthetic demo'}</p>
      </header>
      <nav aria-label="Dashboard views">
        <Button type="button" aria-pressed={view === 'report'} onClick={() => setView('report')}>Session report</Button>
        <Button type="button" aria-pressed={view === 'setup'} onClick={() => setView('setup')}>Paper Session Setup</Button>
        <Button aria-pressed={view === 'live'} onClick={() => setView('live')}>Live Execution Test</Button>
        <Button aria-pressed={view === 'intelligence'} onClick={() => setView('intelligence')}>Strategy Intelligence</Button>
      </nav>
      <div hidden={view !== 'setup'}><PaperSessionSetup showControls={view === 'setup'} /></div>
      {view === 'live' && <LiveExecutionTest />}
      {view === 'intelligence' && <><HistoricalData /><StrategyIntelligence /></>}
      <div hidden={view !== 'report'}>
      {view === 'report' && <PaperSessionControls />}
      {error && <p role="alert">{error}{report && ' Showing the last loaded report.'}</p>}
      {!report && !error && <p role="status">Loading paper report…</p>}
      {report && <>
        <Card label="Feed status">
          <p>Last accepted snapshot in New York: {report.state.last_at
            ? <NewYorkTime value={report.state.last_at} />
            : 'None'}</p>
          <p>Feed status: {report.state.last_health}</p>
          {report.state.session_outcome && <p className={report.state.session_outcome.status === 'incomplete'
            ? 'pnl-loss' : undefined}>
            Session {report.state.session_outcome.status} · {report.state.session_outcome.detail}
          </p>}
        </Card>
        <dl>
          <Metric label="Paper equity">{money(report.equity)}</Metric>
          <Metric label="Paper P&L" className={pnl > 0 ? 'pnl-profit' : pnl < 0 ? 'pnl-loss' : undefined}>{signedCurrency.format(pnl / 100)}</Metric>
          <Metric label="Simulated fills">{report.fills.length}</Metric>
          <Metric label="Open positions">{positions.length}</Metric>
        </dl>
        <Card title="Open positions">
          {positions.length ? <ul>{positions.map(([symbol, position]) => (
            <li key={symbol}>{symbol} · {position.qty} shares · {money(position.cost)} cost basis</li>
          ))}</ul> : <p>No open paper positions.</p>}
        </Card>
        <Card title="Simulated fills">
          <label className="fill-filter">
            Side
            <Select value={side} onChange={event => setSide(event.target.value)}>
              <option value="all">All</option>
              <option value="BUY">Buy</option>
              <option value="SELL">Sell</option>
            </Select>
          </label>
          {fills.length ? <DataTable columns={['Symbol', 'Side', 'Shares', 'Price']}>{fills.map((fill, index) => (
              <tr key={index}>
                <td>{fill.symbol}</td><td>{fill.side}</td><td>{fill.qty}</td><td>{money(fill.price)}</td>
              </tr>
            ))}
          </DataTable> : <p>No matching simulated fills.</p>}
        </Card>
        <Card title="Feed history">
          {feedEvents.length ? <DataTable columns={['New York time', 'Symbol', 'Details']}>{feedEvents.map((event, index) => (
              <tr key={index}>
                <td><NewYorkTime value={event.at} /></td>
                <td>{event.symbol || '—'}</td>
                <td>{event.detail}</td>
              </tr>
            ))}
          </DataTable> : <p>No feed interruptions or blocked quotes recorded.</p>}
        </Card>
      </>}
      </div>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<><NightSky /><App /></>);
