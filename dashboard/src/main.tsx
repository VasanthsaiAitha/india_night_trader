import { useEffect, useRef, useState } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { DataTable } from './components/DataTable';
import { Metric } from './components/Metric';
import { NewYorkTime } from './components/NewYorkTime';
import { Select } from './components/Select';
import { createRoot } from 'react-dom/client';
import { isPaperReport, type Report } from './features/reports/report';
import { LiveExecutionTest } from './features/live-trading/LiveExecutionTest';
import { PaperSessionControls } from './features/paper-trading/PaperSessionControls';
import { PaperSessionSetup } from './features/paper-trading/PaperSessionSetup';
import { StrategyIntelligence } from './features/strategy-intelligence/StrategyIntelligence';
import { MarketIntelligence } from './features/market-sector-intelligence/MarketIntelligence';
import { StrategyResearch } from './features/strategy-research/StrategyResearch';
import { DynamicSelection } from './features/dynamic-selection/DynamicSelection';
import { NewsIntelligence } from './features/news-intelligence/NewsIntelligence';
import { HistoricalData } from './features/historical-data/HistoricalData';
import { MarketDataHealth } from './features/market-data-health/MarketDataHealth';
import './styles/style.css';

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const money = (paise: number) => currency.format(paise / 100);
const rupeeAmount = (inr: number) => currency.format(inr);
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
  const [view, setView] = useState<'report' | 'setup' | 'live' | 'intelligence' | 'dynamic-selection' | 'strategy-research' | 'news-intelligence' | 'market-data' | 'market-intelligence'>('report');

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
  const strategy = report?.strategy;
  const strategyEvents = (report?.events ?? []).slice(-50).reverse();
  const strategyRejections = strategy?.rejections ?? [];
  const scanRejected = Object.entries(strategy?.scan?.rejected_by_reason ?? {});
  const liveStrategy = strategy?.signal_mode === 'live';
  const verification = strategy?.verification;
  const verifiedStrategies = Object.entries(verification?.strategies ?? {});
  const verifiedSymbols = Object.entries(verification?.market_data?.symbols ?? {});

  return (
    <main>
      <header>
        <h1>India Night Trader</h1>
        <p>Paper trading{report?.data_label === 'synthetic' && ' · Synthetic demo'}</p>
      </header>
      <nav aria-label="Dashboard views">
        <a href="/standalone-paper">Standalone PAPER monitor</a>
        <Button type="button" aria-pressed={view === 'report'} onClick={() => setView('report')}>Session report</Button>
        <Button type="button" aria-pressed={view === 'setup'} onClick={() => setView('setup')}>Paper Session Setup</Button>
        <Button aria-pressed={view === 'live'} onClick={() => setView('live')}>Live Execution Test</Button>
        <Button aria-pressed={view === 'intelligence'} onClick={() => setView('intelligence')}>Strategy Intelligence</Button>
        <Button aria-pressed={view === 'market-intelligence'} onClick={() => setView('market-intelligence')}>Market Intelligence</Button>
        <Button aria-pressed={view === 'dynamic-selection'} onClick={() => setView('dynamic-selection')}>Dynamic Selection</Button>
        <Button aria-pressed={view === 'market-data'} onClick={() => setView('market-data')}>Market Data</Button>
        <Button type="button" aria-pressed={view === 'strategy-research'} onClick={() => setView('strategy-research')}>Strategy Research</Button>
        <Button type="button" aria-pressed={view === 'news-intelligence'} onClick={() => setView('news-intelligence')}>News Intelligence</Button>
      </nav>
      <div hidden={view !== 'setup'}><PaperSessionSetup showControls={view === 'setup'} /></div>
      {view === 'live' && <LiveExecutionTest />}
      {view === 'intelligence' && <><HistoricalData /><StrategyIntelligence /></>}
      {view === 'market-intelligence' && <MarketIntelligence />}
      {view === 'dynamic-selection' && <DynamicSelection />}
      {view === 'market-data' && <MarketDataHealth />}
      {view === 'strategy-research' && <StrategyResearch />}
      {view === 'news-intelligence' && <NewsIntelligence />}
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
        {strategy && <Card title="Strategy performance">
          <p>
            Signal date: {strategy.signal_date ?? strategy.as_of ?? '—'} · Execution date: {strategy.session_date ?? '—'}
            {strategy.strategies?.length ? ` · Strategies: ${strategy.strategies.join(', ')}` : ''}
          </p>
          <p>
            Signal mode: {strategy.signal_mode ?? 'historical'} · Data source: {strategy.data_source ?? 'historical_cache'}
            {strategy.quote_source ? ` · Quote source: ${strategy.quote_source}` : ''}
          </p>
          {strategy.scan_error && <p className="pnl-loss">Strategy scan unavailable: {strategy.scan_error}</p>}
          {strategy.scan && (liveStrategy ? <p>
            Live watchlist scan as of {strategy.scan.as_of ?? '—'} ·
            {' '}{strategy.scan.sampled_count ?? 0} sampled · {strategy.scan.master_size ?? strategy.scan.universe_size ?? 0} master instruments ·
            {' '}{strategy.scan.evaluated_count ?? 0} evaluated · {strategy.scan.rejected_count ?? 0} rejected
          </p> : <p>
            Point-in-time scan as of {strategy.scan.as_of ?? '—'} · {strategy.scan.universe_size ?? 0} universe ·
            {' '}{strategy.scan.screened_count ?? 0} screened · {strategy.scan.shortlist_size ?? 0} shortlisted ·
            {' '}{strategy.scan.evaluated_count ?? 0} evaluated · {strategy.scan.rejected_count ?? 0} rejected
          </p>)}
          {strategy.performance && <>
            <dl>
              <Metric label="Strategy trades">{strategy.performance.total_trades ?? 0}</Metric>
              <Metric label="Strategy win rate">{((strategy.performance.win_rate ?? 0) * 100).toFixed(1)}%</Metric>
              <Metric label="Strategy net P&L" className={(strategy.performance.net_pnl_inr ?? 0) < 0 ? 'pnl-loss' : (strategy.performance.net_pnl_inr ?? 0) > 0 ? 'pnl-profit' : undefined}>
                {rupeeAmount(strategy.performance.net_pnl_inr ?? 0)}
              </Metric>
              <Metric label="Estimated charges">{rupeeAmount(strategy.performance.fees_inr ?? 0)}</Metric>
            </dl>
            <p>
              Winning: {strategy.performance.winning_trades ?? 0} · Losing: {strategy.performance.losing_trades ?? 0}
              {' '}· Gross P&amp;L: {rupeeAmount(strategy.performance.gross_pnl_inr ?? 0)}
              {strategy.performance.profit_factor != null ? ` · Profit factor: ${strategy.performance.profit_factor}` : ''}
            </p>
            {Object.keys(strategy.performance.by_strategy ?? {}).length > 0 && <DataTable columns={['Strategy', 'Trades', 'Win rate', 'Net P&L', 'Charges']}>
              {Object.entries(strategy.performance.by_strategy ?? {}).map(([name, stats]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td>{stats.total_trades ?? 0}</td>
                  <td>{((stats.win_rate ?? 0) * 100).toFixed(1)}%</td>
                  <td>{rupeeAmount(stats.net_pnl_inr ?? 0)}</td>
                  <td>{rupeeAmount(stats.fees_inr ?? 0)}</td>
                </tr>
              ))}
            </DataTable>}
            {Object.keys(strategy.performance.exit_reasons ?? {}).length > 0 && <p>
              Exit reasons: {Object.entries(strategy.performance.exit_reasons ?? {}).map(([reason, count]) => `${reason} ${count}`).join(' · ')}
            </p>}
          </>}
          {verification && <div className="strategy-verification-report">
            <h3>Prospective live PAPER verification</h3>
            <p>
              Scope: {verification.scope ?? 'prospective_live_paper'} ·
              {' '}{verification.paper_only ? 'PAPER only' : 'Review status'} ·
              {' '}real orders submitted {verification.real_orders_submitted ?? 0} ·
              {' '}LIVE_AUTO {verification.live_auto_enabled ? 'enabled' : 'disabled'} ·
              {' '}historical cache written {verification.historical_cache_written ? 'yes' : 'no'} ·
              {' '}holdout touched {verification.holdout_touched ? 'yes' : 'no'}
            </p>
            {verification.summary && <p>
              Verified entry strategies: {(verification.summary.entry_verified ?? []).join(', ') || 'none'} ·
              {' '}verified exit strategies: {(verification.summary.exit_verified ?? []).join(', ') || 'none'} ·
              {' '}all strategies entry/exit verified: {verification.summary.all_strategies_entry_exit_verified ? 'yes' : 'no'}
            </p>}
            {verifiedStrategies.length > 0 && <DataTable columns={['Strategy', 'Signal', 'Actionable signal', 'Entry', 'Exit', 'Fills (entries / exits)', 'Detail']}>
              {verifiedStrategies.map(([name, item]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td>{item.signal ?? 'unverified'}</td>
                  <td>{item.actionable_signal ?? 'unverified'}</td>
                  <td>{item.entry ?? 'unverified'}</td>
                  <td>{item.exit ?? 'unverified'}</td>
                  <td>{item.entry_fills ?? 0} / {item.exit_fills ?? 0}</td>
                  <td>{item.detail ?? '—'}</td>
                </tr>
              ))}
            </DataTable>}
            {verification.market_data && <p>
              Live minute source: {(verification.market_data.minute_sources ?? []).join(', ') || 'none'} ·
              {' '}quote source: {verification.market_data.quote_source ?? 'unset'} ·
              {' '}last accepted quote: {verification.market_data.last_quote_accepted_at ?? 'none'}
            </p>}
            {verifiedSymbols.length > 0 && <DataTable columns={['Symbol', 'Source', 'Observed bars', 'First bar', 'Last bar', 'Last close (INR)', 'Volume', 'Skipped / rejected rows', 'Error or rejection']}>
              {verifiedSymbols.map(([symbol, item]) => (
                <tr key={symbol}>
                  <td>{symbol}</td>
                  <td>{item.source ?? '—'}</td>
                  <td>{item.bar_count ?? 0}</td>
                  <td>{item.first_bar_at ?? '—'}</td>
                  <td>{item.last_bar_at ?? '—'}</td>
                  <td>{item.last_close_inr != null ? rupeeAmount(item.last_close_inr) : '—'}</td>
                  <td>{item.volume ?? '—'}</td>
                  <td>{item.skipped_rows ?? 0} / {item.rejected_provider_bars ?? 0}</td>
                  <td>{item.error ?? item.rejection_reason ?? 'accepted'} (cache written {item.cache_written ? 'yes' : 'no'}, holdout touched {item.holdout_touched ? 'yes' : 'no'})</td>
                </tr>
              ))}
            </DataTable>}
            {(verification.disclosures ?? []).length > 0 && <ul>
              {(verification.disclosures ?? []).map((line, index) => <li key={index}>{line}</li>)}
            </ul>}
          </div>}
          {strategy.scan && <div>
            <h3>Selection and rejection reasons</h3>
            {scanRejected.length > 0 && <p>
              Rejected by reason: {scanRejected.map(([reason, count]) => `${reason} (${count})`).join(' · ')}
              {strategy.scan.rejected_truncated ? ` · plus ${strategy.scan.rejected_truncated} more in the full report` : ''}
            </p>}
            {(strategy.scan.candidates ?? []).length > 0 ? <DataTable columns={['Rank', 'Symbol', 'Score', 'Selection reason', 'Signals / rejection', 'Data source']}>
              {(strategy.scan.candidates ?? []).map(candidate => (
                <tr key={candidate.symbol}>
                  <td>{candidate.rank ?? '—'}</td>
                  <td>{candidate.symbol}</td>
                  <td>{candidate.score ?? '—'}</td>
                  <td>{candidate.selection_reason ?? '—'}</td>
                  <td>
                    {candidate.rejection_reason
                      ? <span className="pnl-loss">{candidate.rejection_reason}</span>
                      : (candidate.signals ?? []).map((signal, index) => (
                        <div key={index}>
                          <strong>{signal.strategy ?? 'strategy'} {signal.side ?? 'HOLD'}</strong>
                          {signal.reason ? `: ${signal.reason}` : ''}
                        </div>
                      ))}
                    {(candidate.failures ?? []).length > 0 && <div>Failures: {candidate.failures?.join('; ')}</div>}
                  </td>
                  <td>{candidate.data_source ?? '—'}</td>
                </tr>
              ))}
            </DataTable> : <p>No shortlisted candidates were evaluated.</p>}
          </div>}
          {(strategyRejections.length > 0 || (strategy.scan?.rejected_sample ?? []).length > 0) && <div>
            <h3>Recorded rejections</h3>
            {strategyRejections.length > 0 && <ul>
              {strategyRejections.slice(-20).reverse().map((reason, index) => <li key={index}>{reason}</li>)}
            </ul>}
            {(strategy.scan?.rejected_sample ?? []).length > 0 && <p>
              Screened-out sample: {(strategy.scan?.rejected_sample ?? []).slice(0, 10).map(item => `${item.symbol ?? '—'} (${item.reason ?? 'Screened out'})`).join(' · ')}
            </p>}
          </div>}
          {strategyEvents.length > 0 && <div>
            <h3>Strategy decisions and fills</h3>
            <DataTable columns={['Kind', 'Symbol', 'Details']}>
              {strategyEvents.map((event, index) => (
                <tr key={index}>
                  <td>{event.kind}</td>
                  <td>{event.symbol || '—'}</td>
                  <td>{event.detail}</td>
                </tr>
              ))}
            </DataTable>
          </div>}
        </Card>}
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

import { StandalonePaper } from './features/paper-trading/StandalonePaper';
createRoot(document.getElementById('root')!).render(location.pathname === '/standalone-paper'
  ? <StandalonePaper /> : <><NightSky /><App /></>);
