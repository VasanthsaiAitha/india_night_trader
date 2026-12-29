import { useEffect, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { STRATEGY_LABELS } from './types';
import type { TradeExplanation, TradesResponse } from './types';
import { inr, paiseInr, pnlClass, priceInr, signedInr, text } from './format';

const exitReasons = [
  '', 'stop', 'target', 'mis_cutoff', 'session_exit', 'session_close', 'strategy_exit',
];

export function TradeExplorer({
  sessionId, refreshToken = 0, selectedTradeKey, onSelectTrade,
}: {
  sessionId?: string;
  refreshToken?: number;
  selectedTradeKey?: string;
  onSelectTrade: (tradeKey: string) => void;
}) {
  const [strategy, setStrategy] = useState('');
  const [symbol, setSymbol] = useState('');
  const [exitReason, setExitReason] = useState('');
  const [data, setData] = useState<TradesResponse>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', sessionId);
    if (strategy) params.set('strategy', strategy);
    if (symbol.trim()) params.set('symbol', symbol.trim().toUpperCase());
    if (exitReason) params.set('exit_reason', exitReason);
    params.set('limit', '200');
    setLoading(true);
    void fetch(`/api/strategy-research/trades?${params.toString()}`, {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        setData(body as TradesResponse);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load simulated trades.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setLoading(false);
    });
    return () => lifetime.abort();
  }, [sessionId, refreshToken, strategy, symbol, exitReason]);

  const trades = data?.trades ?? [];
  return (
    <Card title="Trade explorer">
      <p>
        Completed simulated PAPER round trips from the research journal. Select a trade to inspect
        its recorded signal, fills, accounting and provenance.
      </p>
      <div className="research-filters">
        <label>Strategy filter
          <Select value={strategy} onChange={event => setStrategy(event.target.value)}>
            <option value="">All strategies</option>
            {Object.entries(STRATEGY_LABELS).map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </Select>
        </label>
        <label>Symbol filter
          <input className="ui-input" value={symbol} maxLength={40}
            onChange={event => setSymbol(event.target.value)} placeholder="e.g. TEST-EQ" />
        </label>
        <label>Exit reason filter
          <Select value={exitReason} onChange={event => setExitReason(event.target.value)}>
            {exitReasons.map(reason => (
              <option key={reason || 'all'} value={reason}>
                {reason ? reason.replace(/_/g, ' ') : 'All exit reasons'}
              </option>
            ))}
          </Select>
        </label>
        <Button type="button" onClick={() => { setStrategy(''); setSymbol(''); setExitReason(''); }}>
          Reset filters
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
      {loading && !data && <p role="status">Loading simulated trades…</p>}
      {data && <p className="research-muted">Showing {trades.length} of {data.count ?? trades.length} persisted simulated trade(s).</p>}
      {data && (trades.length ? (
        <div className="research-table-scroll">
          <DataTable columns={[
            'Strategy', 'Symbol', 'Qty', 'Entry date', 'Exit date', 'Entry', 'Exit',
            'Gross P&L', 'Charges', 'Net P&L', 'Exit reason', 'Decision',
          ]}>
            {trades.map(trade => (
              <tr key={trade.trade_key}
                className={selectedTradeKey === trade.trade_key ? 'research-selected-row' : undefined}>
                <td><strong>{STRATEGY_LABELS[trade.strategy] ?? trade.strategy}</strong></td>
                <td>{trade.symbol}</td>
                <td>{trade.quantity}</td>
                <td>{trade.entry_date ?? 'Unavailable'}</td>
                <td>{trade.exit_date ?? 'Unavailable'}</td>
                <td>{trade.entry_price_inr != null ? inr(trade.entry_price_inr) : priceInr(trade.entry_price_paise)}</td>
                <td>{trade.exit_price_inr != null ? inr(trade.exit_price_inr) : priceInr(trade.exit_price_paise)}</td>
                <td className={pnlClass(trade.gross_pnl_inr)}>{signedInr(trade.gross_pnl_inr)}</td>
                <td>{inr(trade.fees_inr)}</td>
                <td className={pnlClass(trade.net_pnl_inr)}>{signedInr(trade.net_pnl_inr)}</td>
                <td>{trade.exit_reason ?? 'Unavailable'}</td>
                <td>
                  <Button type="button" aria-pressed={selectedTradeKey === trade.trade_key}
                    onClick={() => onSelectTrade(trade.trade_key)}>
                    Explain trade
                  </Button>
                </td>
              </tr>
            ))}
          </DataTable>
        </div>
      ) : <p>No simulated closed trades recorded for this session and filter.</p>)}
    </Card>
  );
}

export function TradeExplanation({
  sessionId, tradeKey, refreshToken = 0,
}: { sessionId?: string; tradeKey?: string; refreshToken?: number }) {
  const [data, setData] = useState<TradeExplanation>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!tradeKey) {
      setData(undefined);
      setError('');
      return;
    }
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', sessionId);
    const query = params.toString();
    setLoading(true);
    void fetch(`/api/strategy-research/trades/${encodeURIComponent(tradeKey)}/explain${query ? `?${query}` : ''}`, {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        setData(body as TradeExplanation);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load trade explanation.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setLoading(false);
    });
    return () => lifetime.abort();
  }, [tradeKey, sessionId, refreshToken]);

  return (
    <Card title="Why this trade?">
      <p>
        Decision transparency restates simulated PAPER evidence: recorded strategy signal, simulated
        fills, risk limits, modeled charges and provenance. This is not investment advice.
      </p>
      {!tradeKey && <p>Select a trade in the Trade explorer to inspect why the PAPER engine acted.</p>}
      {error && <p role="alert">{error}</p>}
      {loading && !data && <p role="status">Loading trade explanation…</p>}
      {tradeKey && data && <>
        <p className="research-status-line">
          <strong>{STRATEGY_LABELS[data.trade.strategy] ?? data.trade.strategy}</strong> ·
          {' '}{data.trade.symbol} · {data.trade.quantity} share(s) ·
          {' '}Trade key: <code>{data.trade_key}</code>
        </p>
        <p><strong>Entry:</strong> {data.entry_explanation}</p>
        <p><strong>Exit:</strong> {data.exit_explanation}</p>
        <h3>Recorded signal</h3>
        {data.signal ? (
          <>
            <p>
              {data.signal.strategy} {data.signal.side} · Confidence: {data.signal.confidence ?? 'Unavailable'} ·
              As of: {data.signal.as_of ?? 'Unavailable'} · Source: {data.signal.data_source ?? 'Unavailable'}
            </p>
            <p>{data.signal.reason ?? 'No signal reason text was stored.'}</p>
            <dl className="research-metric-grid">
              <Metric label="Signal entry">{paiseInr(data.signal.entry_paise)}</Metric>
              <Metric label="Signal stop">{paiseInr(data.signal.stop_paise)}</Metric>
              <Metric label="Signal target">{paiseInr(data.signal.target_paise)}</Metric>
            </dl>
          </>
        ) : <p>No matching observed strategy signal row was persisted for this trade.</p>}
        <h3>Accounting (Decimal paise)</h3>
        <dl className="research-metric-grid">
          <Metric label="Gross P&L" className={pnlClass(data.trade.gross_pnl_inr ?? data.accounting?.gross_pnl_paise as number | undefined)}>
            {signedInr(data.trade.gross_pnl_inr)}
          </Metric>
          <Metric label="Entry fee">{paiseInr(data.accounting?.entry_fee_paise as number | undefined)}</Metric>
          <Metric label="Exit fee">{paiseInr(data.accounting?.exit_fee_paise as number | undefined)}</Metric>
          <Metric label="Total modeled fees">{paiseInr(data.accounting?.total_fees_paise as number | undefined)}</Metric>
          <Metric label="Net P&L" className={pnlClass(data.trade.net_pnl_inr)}>
            {signedInr(data.trade.net_pnl_inr)}
          </Metric>
        </dl>
        {data.accounting?.formula != null && <p className="research-muted">{text(data.accounting.formula)}</p>}
        <p className="research-muted">
          Modeled slippage embedded in fill prices: yes · Charges estimated (not reconciled): yes ·
          Slippage double counted: no
        </p>
        <h3>Simulated fills</h3>
        {(data.fills?.length ?? 0) > 0 ? (
          <DataTable columns={['At', 'Side', 'Qty', 'Price', 'Fee', 'P&L', 'Reason']}>
            {data.fills?.map(fill => (
              <tr key={fill.fill_key}>
                <td>{fill.at}</td>
                <td>{fill.side}</td>
                <td>{fill.quantity}</td>
                <td>{priceInr(fill.price_paise)}</td>
                <td>{paiseInr(fill.fee_paise)}</td>
                <td className={pnlClass(fill.pnl_paise)}>{paiseInr(fill.pnl_paise)}</td>
                <td>{fill.reason ?? fill.exit_reason ?? 'Unavailable'}</td>
              </tr>
            ))}
          </DataTable>
        ) : <p>No simulated fills were joined to this trade.</p>}
        {(data.related_rejections?.length ?? 0) > 0 && <>
          <h3>Related recorded rejections</h3>
          <ul>
            {data.related_rejections?.map(item => (
              <li key={item.rejection_key}>{item.category}: {item.reason}</li>
            ))}
          </ul>
        </>}
        <h3>Provenance and evidence</h3>
        <p className="research-muted">
          Classification: {text(data.provenance?.classification)} ·
          Data label: {text(data.provenance?.data_label)} ·
          Evaluation mode: {text(data.provenance?.evaluation_mode)} ·
          Signal mode: {text(data.provenance?.signal_mode)} ·
          Session date: {text(data.provenance?.session_date)} ·
          Completion: {text(data.provenance?.completion_status)} ·
          Outcome: {text(data.provenance?.outcome_status)} ·
          Paper only: {text(data.provenance?.paper_only)} ·
          LIVE_AUTO enabled: no · Real orders submitted: {text(data.provenance?.real_orders_submitted, '0')}
        </p>
        <p className="research-muted">
          Portfolio evidence snapshot — trades: {text(data.metrics_snapshot?.total_trades, '0')} ·
          win rate: {text(data.metrics_snapshot?.win_rate)} ·
          net P&L: {text(data.metrics_snapshot?.net_pnl_inr)} ·
          evidence: {text(data.metrics_snapshot?.evidence_level)}
        </p>
        {!!data.disclosures?.length && <ul className="research-disclosures">
          {data.disclosures.map((line, index) => <li key={index}>{line}</li>)}
        </ul>}
      </>}
    </Card>
  );
}
