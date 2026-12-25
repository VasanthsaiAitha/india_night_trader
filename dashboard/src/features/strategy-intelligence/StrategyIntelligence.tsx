import { useEffect, useState } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { Button } from '../../components/Button';

type StrategySignal = {
  symbol: string;
  token: string;
  side: string;
  confidence: number;
  entry_inr: number | null;
  stop_inr: number | null;
  target_inr: number | null;
  reason: string;
  indicators: Record<string, unknown>;
  error?: string;
};

type Candidate = {
  symbol: string;
  token: string;
  name: string | null;
  rank: number;
  score: number;
  price_inr: number | null;
  indicators: {
    average_volume: number | null;
    atr_inr: number | null;
    atr_pct: number | null;
    rsi: number | null;
    vwap_inr: number | null;
    opening_range: {
      high_inr: number;
      low_inr: number;
      midpoint_inr: number;
      width_inr: number;
      minutes: number;
      bars: number;
    } | null;
  };
  coverage: Record<string, unknown>;
  signals: StrategySignal[];
  charges: {
    buy: Record<string, string>;
    sell: Record<string, string>;
    round_trip_total: string;
  } | null;
  why_this_stock: string[];
  data_source: string;
  data_as_of: string;
};

type StrategyMeta = {
  name: string;
  description: string;
  min_candles: number;
};

type IntelligenceData = {
  strategies: StrategyMeta[];
  coverage: {
    universe_size: number;
    screened_count: number;
    shortlist_size: number;
    as_of: string;
  };
  candidates: Candidate[];
  config: Record<string, unknown>;
  data_label: string;
};

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const money = (v: number | null) => v != null ? currency.format(v) : '—';
const pct = (v: number | null) => v != null ? `${(v * 100).toFixed(2)}%` : '—';
const num = (v: number | null | undefined, digits = 0) =>
  v != null ? v.toLocaleString('en-IN', { maximumFractionDigits: digits }) : '—';

export function StrategyIntelligence() {
  const [data, setData] = useState<IntelligenceData>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch('/api/dashboard/strategy-intelligence', {
          headers: dashboardHeaders,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(body.detail || `HTTP ${response.status}`);
        }
        const result: IntelligenceData = await response.json();
        if (!controller.signal.aborted) {
          setData(result);
          setError('');
          if (result.candidates.length > 0 && !selectedSymbol) {
            setSelectedSymbol(result.candidates[0].symbol);
          }
        }
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(e instanceof Error ? e.message : 'Failed to load strategy intelligence');
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, []);

  const selected = data?.candidates.find(c => c.symbol === selectedSymbol);

  if (loading) return <Card label="Strategy Intelligence"><p role="status">Loading strategy intelligence…</p></Card>;
  if (error) return <Card label="Strategy Intelligence"><p role="alert">{error}</p></Card>;
  if (!data) return null;

  return (
    <div className="strategy-intelligence">
      <Card label="Strategy Intelligence Overview">
        <h2>Strategy Intelligence · PAPER Research</h2>
        <p className="data-label">
          Data source: <strong>{data.data_label}</strong> · As of {data.coverage.as_of}
          {' · '}Universe: {num(data.coverage.universe_size)}
          {' · '}Screened: {num(data.coverage.screened_count)}
          {' · '}Shortlisted: {num(data.coverage.shortlist_size)}
        </p>
        <dl>
          <Metric label="Strategies">{data.strategies.length}</Metric>
          <Metric label="Candidates">{data.candidates.length}</Metric>
        </dl>
      </Card>

      <Card title="Strategy Descriptions">
        <DataTable columns={['Strategy', 'Description', 'Min Candles']}>
          {data.strategies.map(s => (
            <tr key={s.name}>
              <td><strong>{s.name}</strong></td>
              <td>{s.description}</td>
              <td>{s.min_candles}</td>
            </tr>
          ))}
        </DataTable>
      </Card>

      <Card title="Ranked Stock Candidates">
        {data.candidates.length === 0 ? (
          <p>No candidates available. Run market data discovery first.</p>
        ) : (
          <>
            <DataTable columns={['Rank', 'Symbol', 'Score', 'Price', 'Avg Volume', 'RSI', 'ATR%', 'Actions']}>
              {data.candidates.map(c => (
                <tr key={c.token} className={c.symbol === selectedSymbol ? 'selected' : ''}>
                  <td>{c.rank}</td>
                  <td><strong>{c.symbol}</strong></td>
                  <td>{c.score.toFixed(1)}</td>
                  <td>{money(c.price_inr)}</td>
                  <td>{num(c.indicators.average_volume)}</td>
                  <td>{c.indicators.rsi != null ? c.indicators.rsi.toFixed(1) : '—'}</td>
                  <td>{pct(c.indicators.atr_pct)}</td>
                  <td>
                    <Button type="button" onClick={() => setSelectedSymbol(c.symbol)}>
                      {c.symbol === selectedSymbol ? 'Selected' : 'View'}
                    </Button>
                  </td>
                </tr>
              ))}
            </DataTable>

            {selected && (
              <Card title={`${selected.symbol} — Why This Stock?`}>
                <ul>
                  {selected.why_this_stock.map((reason, i) => (
                    <li key={i}>{reason}</li>
                  ))}
                </ul>

                <h3>Indicators</h3>
                <dl>
                  <Metric label="Price">{money(selected.price_inr)}</Metric>
                  <Metric label="Avg Volume">{num(selected.indicators.average_volume)}</Metric>
                  <Metric label="ATR">{money(selected.indicators.atr_inr)}</Metric>
                  <Metric label="ATR %">{pct(selected.indicators.atr_pct)}</Metric>
                  <Metric label="RSI">{selected.indicators.rsi?.toFixed(1) ?? '—'}</Metric>
                  <Metric label="VWAP">{money(selected.indicators.vwap_inr)}</Metric>
                </dl>

                {selected.indicators.opening_range && (
                  <p>
                    Opening Range: {money(selected.indicators.opening_range.low_inr)} – {money(selected.indicators.opening_range.high_inr)}
                    {' (width: '}{money(selected.indicators.opening_range.width_inr)}{')'}
                  </p>
                )}

                <h3>Strategy Signals</h3>
                {selected.signals.map((sig, i) => (
                  <Card key={i} label={`Signal ${sig.symbol || i}`}>
                    {sig.error ? (
                      <p className="signal-error">{sig.error}</p>
                    ) : (
                      <>
                        <p>
                          <strong>{sig.side}</strong>
                          {' · '}Confidence: {(sig.confidence * 100).toFixed(0)}%
                        </p>
                        <p>{sig.reason}</p>
                        {sig.entry_inr != null && (
                          <dl>
                            <Metric label="Entry">{money(sig.entry_inr)}</Metric>
                            <Metric label="Stop">{money(sig.stop_inr)}</Metric>
                            <Metric label="Target">{money(sig.target_inr)}</Metric>
                          </dl>
                        )}
                      </>
                    )}
                  </Card>
                ))}

                {selected.charges && (
                  <Card title="Estimated Transaction Charges (MIS)">
                    <dl>
                      <Metric label="Buy Charge">{selected.charges.buy.total}</Metric>
                      <Metric label="Sell Charge">{selected.charges.sell.total}</Metric>
                      <Metric label="Round Trip">{selected.charges.round_trip_total}</Metric>
                    </dl>
                    <p className="charges-note">
                      Modeled estimates. Actual charges depend on broker tariff and exchange fees.
                    </p>
                  </Card>
                )}

                <Card title="Data Coverage">
                  <p>
                    Window: {String(selected.coverage.from_date)} to {String(selected.coverage.to_date)}
                    {' · '}Fetched: {String(selected.coverage.fetched_window)}
                    {' / '}Expected: {String(selected.coverage.expected_window)}
                    {' · '}Completeness: {pct(Number(selected.coverage.completeness_window))}
                  </p>
                  <p className="data-source-note">
                    Source: {selected.data_source} · As of: {selected.data_as_of}
                  </p>
                </Card>
              </Card>
            )}
          </>
        )}
      </Card>
    </div>
  );
}