import { useEffect, useState } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { Button } from '../../components/Button';
import { Select } from '../../components/Select';
import { InputField } from '../../components/InputField';

const endpoint = '/api/dashboard/market-sector-intelligence';
const runEndpoint = `${endpoint}/run`;
const scanEndpoint = `${endpoint}/scan`;

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const rupee = (v: number | null | undefined) => v != null ? currency.format(v) : '—';
const pct = (v: number | null | undefined, digits = 2) =>
  v != null ? `${(v * 100).toFixed(digits)}%` : '—';
const signed = (v: number | null | undefined) =>
  v != null ? (v > 0 ? `+${v.toFixed(2)}` : v.toFixed(2)) : '—';
const signPlus = (v: number | null | undefined) => v != null && v > 0 ? '+' : '';
const num = (v: number | null | undefined, digits = 2) =>
  v != null ? v.toLocaleString('en-IN', { maximumFractionDigits: digits }) : '—';
const ist = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' });
const stamp = (v: string | null | undefined) => v ? ist.format(new Date(v)) : '—';

type MarketIndex = {
  available: boolean; close_inr: number | null; trend: string | null;
  trend_score: number | null; momentum_pct: number | null; gap_pct: number | null;
  volatility: number | null; candle_count: number; last_date: string | null;
  session_age: number | null; fresh: boolean; source: string;
};
type Breadth = {
  available: boolean; ratio: number | null; ratio_score: number | null;
  advances: number; declines: number; unchanged: number; symbol_count: number;
};
type MarketBlock = {
  condition: string; condition_score: number | null; volatility_class: string;
  nifty: MarketIndex; banknifty: MarketIndex; vix: { available: boolean; close_inr: number | null; volatility: number | null; source: string | null } | { available: false; source?: string | null };
  breadth: Breadth; components: Record<string, number>; missing_evidence: string[];
  data_freshness: Record<string, unknown>;
};
type SectorRow = {
  sector: string; available: boolean; source: string; index_symbol: string | null;
  is_proxy: boolean; close_inr: number | null; momentum_pct: number | null;
  momentum_score: number | null; volatility: number | null;
  volatility_class: string; candle_count: number; last_date: string | null;
  session_age: number | null; fresh: boolean; member_count: number;
  members_with_evidence: number; note: string; rank: number | null;
};
type SectorBreadthRow = {
  advances: number; declines: number; unchanged: number;
  ratio: number | null; ratio_score: number | null; symbol_count: number;
  available: boolean; note: string;
};
type RelativeRow = {
  sector: string; available: boolean; source: string; is_proxy: boolean;
  sector_momentum_pct: number | null; nifty_momentum_pct: number | null;
  relative_pct: number | null; relative_score: number | null; note: string;
};
type StockStrength = {
  symbol: string; sector: string | null; available: boolean; source: string;
  vs_nifty_pct: number | null; vs_nifty_score: number | null;
  vs_sector_pct: number | null; vs_sector_score: number | null;
  relative_volume: number | null; relative_volume_score: number | null;
  trend_consistency: number | null; trend_consistency_score: number | null;
  volatility_adjusted_strength: number | null; volatility_adjusted_score: number | null;
  liquidity_score: number | null; transaction_cost_bps: number | null;
  composite_score: number | null; composite_rank: number | null;
  candle_count: number; last_date: string | null; session_age: number | null;
  fresh: boolean; missing: string[];
};
type StrategyCompat = {
  strategy: string; suitable: boolean | null; reason: string;
  market_condition: string; volatility_class: string; volatility_blocked: boolean;
  missing_evidence: string[];
};
type StrategyBlock = {
  market_condition: string; condition_score: number | null; volatility_class: string;
  strategies: Record<string, StrategyCompat>;
  recommended: string[]; unsuitable: string[]; unknown: string[]; outcome: string;
};
type ScanMode = {
  mode: string; available: boolean; selected_count: number;
  selected_symbols: string[]; rejected_count: number;
  no_suitable_stocks: boolean; error: string | null;
  market_direction: Record<string, unknown> | null;
  sector_strength: Record<string, unknown> | null;
  coverage: Record<string, unknown>;
};
type ScanComparison = {
  available: boolean; selected_count: number; baseline_selected_count: number;
  added: string[]; removed: string[]; retained: string[];
  no_suitable_stocks: boolean; baseline_no_suitable: boolean;
  rank_changes: Array<{ symbol: string; baseline_rank: number | null; mode_rank: number | null; change: number | null }>;
};
type ScanResult = {
  as_of: string; generated_at: string; budget_inr: string;
  modes: Record<string, ScanMode>;
  comparisons: Record<string, ScanComparison>;
  promotions: Array<{ symbol: string; mode: string; rank: number | null; reason: string }>;
  displacements: Array<{ symbol: string; mode: string; baseline_rank: number | null; reason: string }>;
  ranking_changes: Array<{ symbol: string; baseline_rank: number | null; mode_rank: number | null; change: number | null }>;
  missing_evidence_summary: Record<string, unknown>;
  disclosures: string[];
};

function conditionClass(condition: string) {
  switch (condition) {
    case 'Strong bullish': return 'cond-strong-bullish';
    case 'Bullish': return 'cond-bullish';
    case 'Sideways': return 'cond-sideways';
    case 'Bearish': return 'cond-bearish';
    case 'Strong bearish': return 'cond-strong-bearish';
    default: return 'cond-insufficient';
  }
}

function volClass(v: string) {
  switch (v) {
    case 'Low': return 'vol-low';
    case 'Normal': return 'vol-normal';
    case 'Elevated': return 'vol-elevated';
    case 'High': return 'vol-high';
    case 'Extreme': return 'vol-extreme';
    default: return 'vol-insufficient';
  }
}

function boolText(v: boolean | null | undefined) {
  return v ? 'Yes' : (v === false ? 'No' : '—');
}

export function MarketIntelligence() {
  const [intel, setIntel] = useState<{
    market: MarketBlock; sectors: Record<string, SectorRow>;
    sector_rankings: SectorRow[]; sector_relative_to_nifty: Record<string, RelativeRow>;
    sector_breadth: Record<string, SectorBreadthRow>; sector_nifty: any;
    stocks: Record<string, StockStrength>; stock_ranking: Array<{ symbol: string; rank: number | null; composite_score: number | null }>;
    strategies: StrategyBlock; missing_evidence: string[];
    data_freshness: Record<string, unknown>; as_of: string; generated_at: string;
  } | null>(null);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [budget, setBudget] = useState('200');
  const [membership, setMembership] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [scanBusy, setScanBusy] = useState(false);
  const [error, setError] = useState('');
  const [scanError, setScanError] = useState('');
  const [view, setView] = useState<'overview' | 'stocks' | 'scan'>('overview');

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(endpoint, {
          headers: dashboardHeaders,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(body.detail || `HTTP ${response.status}`);
        }
        const result = await response.json();
        if (!controller.signal.aborted) {
          setIntel({
            market: result.market,
            sectors: result.sectors,
            sector_rankings: result.sector_rankings,
            sector_relative_to_nifty: result.sector_relative_to_nifty,
            sector_breadth: result.sector_breadth,
            sector_nifty: result.sector_nifty,
            stocks: result.stocks,
            stock_ranking: result.stock_ranking,
            strategies: result.strategies,
            missing_evidence: result.missing_evidence ?? [],
            data_freshness: result.data_freshness,
            as_of: result.as_of,
            generated_at: result.generated_at,
          });
          setError('');
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Failed to load market intelligence');
      }
    }
    void load();
    return () => controller.abort();
  }, []);

  async function runIntelligence() {
    setBusy(true);
    setError('');
    try {
      const response = await fetch(runEndpoint, {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify({
          as_of: intel?.as_of,
          research_only_confirmed: confirmed,
          sector_membership: membership.trim() ? JSON.parse(membership) : undefined,
        }),
        signal: AbortSignal.timeout(180_000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      setIntel({
        market: body.market,
        sectors: body.sectors,
        sector_rankings: body.sector_rankings,
        sector_relative_to_nifty: body.sector_relative_to_nifty,
        sector_breadth: body.sector_breadth,
        sector_nifty: body.sector_nifty,
        stocks: body.stocks,
        stock_ranking: body.stock_ranking,
        strategies: body.strategies,
        missing_evidence: body.missing_evidence ?? [],
        data_freshness: body.data_freshness,
        as_of: body.as_of,
        generated_at: body.generated_at,
      });
      setView('overview');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Run failed');
    } finally {
      setBusy(false);
    }
  }

  async function runScan() {
    setScanBusy(true);
    setScanError('');
    try {
      const response = await fetch(scanEndpoint, {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify({
          budget_inr: Number(budget),
          as_of: intel?.as_of,
          research_only_confirmed: confirmed,
          sector_membership: membership.trim() ? JSON.parse(membership) : undefined,
        }),
        signal: AbortSignal.timeout(180_000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      setScan(body);
      setView('scan');
    } catch (e) {
      setScanError(e instanceof Error ? e.message : 'Scan failed');
    } finally {
      setScanBusy(false);
    }
  }

  const market = intel?.market;
  const sectors = intel?.sectors ?? {};
  const rankings = intel?.sector_rankings ?? [];
  const strengths = intel?.stocks ?? {};
  const stockRanking = intel?.stock_ranking ?? [];
  const strategies = intel?.strategies;

  const sectorEntries = Object.entries(sectors);
  const availableSectors = sectorEntries.filter(([, s]) => s.available);
  const strongest = availableSectors
    .filter(([, s]) => s.momentum_score != null)
    .sort(([, a], [, b]) => (b.momentum_score ?? 0) - (a.momentum_score ?? 0))
    .slice(0, 3);
  const weakest = availableSectors
    .filter(([, s]) => s.momentum_score != null)
    .sort(([, a], [, b]) => (a.momentum_score ?? 0) - (b.momentum_score ?? 0))
    .slice(0, 3);

  const stockEntries = Object.entries(strengths);
  const scoredStocks = stockEntries.filter(([, s]) => s.composite_score != null)
    .sort(([, a], [, b]) => (b.composite_score ?? 0) - (a.composite_score ?? 0));

  const hasPromotions = !!scan?.promotions?.length;
  const hasDisplacements = !!scan?.displacements?.length;
  const hasRankingChanges = !!scan?.ranking_changes?.length;

  if (!intel) {
    return (
      <Card label="Market Intelligence · PAPER Research">
        {error ? <p role="alert">{error}</p> : <p role="status">Loading market intelligence…</p>}
      </Card>
    );
  }

  return (
    <div className="market-intelligence">
      <Card label="Market Intelligence · PAPER Research">
        <h2>Market and Sector Intelligence</h2>
        <p>
          Research-only shadow engine. Evaluates overall market conditions, sector
          performance and individual stock strength from cached candles only. PAPER
          only; no orders; no broker contact; no external downloads. All scores are
          deterministic heuristics, not probabilities of profit. Disabled by default —
          run explicitly from the controls below.
        </p>
        <p className="data-label">
          As of {intel.as_of} · PAPER research only
        </p>
        <div className="market-controls">
          <label>
            Virtual budget (INR) for shadow scan
            <select value={budget} onChange={event => setBudget(event.target.value)}>
              {['100', '200', '1000', '10000', '100000'].map(value => (
                <option key={value} value={value}>{rupee(Number(value))}</option>
              ))}
            </select>
          </label>
          <label>
            <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
            I confirm this is a PAPER research run (offline, no broker contact)
          </label>
          <label>Dated sector membership JSON (optional)
            <textarea value={membership} onChange={event => setMembership(event.target.value)} />
          </label>
          <Button type="button" onClick={() => void runIntelligence()} disabled={busy || !confirmed}>
            {busy ? 'Running…' : 'Run market & sector intelligence'}
          </Button>
          <Button type="button" onClick={() => void runScan()} disabled={scanBusy || !confirmed}>
            {scanBusy ? 'Comparing modes…' : 'Compare four scan modes'}
          </Button>
          {error && <p role="alert">{error}</p>}
          {scanError && <p role="alert">{scanError}</p>}
        </div>
      </Card>

      {/* MARKET DIRECTION */}
      <Card title="Market Direction">
        {market ? (
          <>
            <dl className="market-grid">
              <Metric label="Market condition">
                <span className={conditionClass(market.condition)}>{market.condition}</span>
                {market.condition_score != null && ` (${num(market.condition_score, 2)})`}
              </Metric>
              <Metric label="Volatility class">
                <span className={volClass(market.volatility_class)}>{market.volatility_class}</span>
              </Metric>
              <Metric label="NIFTY 50">
                {market.nifty.available ? `${rupee(market.nifty.close_inr)} · ${market.nifty.trend}` : 'Unavailable'}
              </Metric>
              <Metric label="BANK NIFTY">
                {market.banknifty.available ? `${rupee(market.banknifty.close_inr)} · ${market.banknifty.trend}` : 'Unavailable'}
              </Metric>
              <Metric label="INDIA VIX">
                {market.vix && 'available' in market.vix && market.vix.available
                  ? `${num(market.vix.close_inr)}`
                  : 'Unavailable'}
              </Metric>
              <Metric label="Advance/decline">
                {market.breadth.available
                  ? `${market.breadth.advances} / ${market.breadth.declines} / ${market.breadth.unchanged} (ratio ${num(market.breadth.ratio, 2)})`
                  : 'Insufficient evidence'}
              </Metric>
            </dl>
            <h3>NIFTY 50</h3>
            <dl>
              <Metric label="Close">{rupee(market.nifty.close_inr)}</Metric>
              <Metric label="Trend">{market.nifty.trend ?? '—'} ({num(market.nifty.trend_score, 0)}/100)</Metric>
              <Metric label="Momentum">{pct(market.nifty.momentum_pct)}</Metric>
              <Metric label="Opening gap">{pct(market.nifty.gap_pct)}</Metric>
              <Metric label="Volatility">{pct(market.nifty.volatility)}</Metric>
              <Metric label="Candles">{market.nifty.candle_count}</Metric>
              <Metric label="Session age">{market.nifty.session_age ?? '—'}</Metric>
              <Metric label="Fresh">{boolText(market.nifty.fresh)}</Metric>
              <Metric label="Source">{market.nifty.source}</Metric>
            </dl>
            <h3>BANK NIFTY</h3>
            <dl>
              <Metric label="Close">{rupee(market.banknifty.close_inr)}</Metric>
              <Metric label="Trend">{market.banknifty.trend ?? '—'} ({num(market.banknifty.trend_score, 0)}/100)</Metric>
              <Metric label="Momentum">{pct(market.banknifty.momentum_pct)}</Metric>
              <Metric label="Opening gap">{pct(market.banknifty.gap_pct)}</Metric>
              <Metric label="Candles">{market.banknifty.candle_count}</Metric>
              <Metric label="Session age">{market.banknifty.session_age ?? '—'}</Metric>
              <Metric label="Fresh">{boolText(market.banknifty.fresh)}</Metric>
              <Metric label="Source">{market.banknifty.source}</Metric>
            </dl>
            <h3>INDIA VIX</h3>
            <dl>
              <Metric label="Level">{market.vix && 'available' in market.vix && market.vix.available ? num(market.vix.close_inr) : 'Unavailable'}</Metric>
              <Metric label="Volatility">{market.vix && 'available' in market.vix && market.vix.available ? pct(market.vix.volatility) : '—'}</Metric>
              <Metric label="Source">{market.vix && 'available' in market.vix ? market.vix.source : '—'}</Metric>
            </dl>
            {market.missing_evidence.length && (
              <>
                <h3>Missing market evidence</h3>
                <ul>{market.missing_evidence.map((m, i) => <li key={i}>{m}</li>)}</ul>
              </>
            )}
            <h3>Condition components</h3>
            <DataTable columns={['Component', 'Contribution']}>
              {Object.entries(market.components).map(([key, value]) => (
                <tr key={key}>
                  <td>{key}</td>
                  <td>{num(value, 4)}</td>
                </tr>
              ))}
            </DataTable>
          </>
        ) : (
          <p role="status">No market data loaded.</p>
        )}
      </Card>

      {/* SECTOR HEATMAP */}
      <Card title="Sector Strength Heatmap">
        <p>
          Sector momentum scores relative to each sector's own history. Official NSE
          sector indices are used when cached; otherwise an equal-weighted calculated
          proxy over member stocks is shown and labelled.
        </p>
        {sectorEntries.length ? (
          <div className="sector-heatmap">
            {sectorEntries.map(([sector, s]) => {
              const score = s.momentum_score ?? 0;
              const intensity = Math.min(100, Math.max(0, 50 + score / 2));
              return (
                <div key={sector} className={`sector-cell ${s.is_proxy ? 'proxy' : ''} ${s.available ? 'available' : 'unavailable'}`}>
                  <div className="sector-name">{sector}</div>
                  {s.available && <div className="sector-bar" style={{ width: `${intensity}%`, backgroundColor: score >= 0 ? '#4ade80' : '#f87171' }} />}
                  <div className="sector-score">
                    {s.available ? `${num(score, 1)}/100` : '—'}
                    {s.is_proxy && ' · proxy'}
                  </div>
                  <div className="sector-note">{s.note}</div>
                </div>
              );
            })}
          </div>
        ) : <p role="status">No sector data loaded.</p>}
      </Card>

      {/* MARKET BREADTH */}
      <Card title="Market Breadth">
        {market ? (
          <>
            {market.breadth.available ? (
              <dl>
                <Metric label="Advances">{market.breadth.advances}</Metric>
                <Metric label="Declines">{market.breadth.declines}</Metric>
                <Metric label="Unchanged">{market.breadth.unchanged}</Metric>
                <Metric label="Advance/decline ratio">{num(market.breadth.ratio, 2)}</Metric>
                <Metric label="Ratio score">{num(market.breadth.ratio_score, 0)}/100</Metric>
                <Metric label="Symbols">{market.breadth.symbol_count}</Metric>
              </dl>
            ) : (
              <p>Insufficient symbols for breadth.</p>
            )}
          </>
        ) : <p role="status">No breadth data loaded.</p>}
      </Card>

      {/* STRONGEST / WEAKEST */}
      <Card title="Strongest and Weakest Sectors">
        <div className="two-col">
          <div>
            <h3>Strongest</h3>
            {!!strongest.length ? (
              <ul>
                {strongest.map(([sector, s]) => (
                  <li key={sector}>{sector} · {num(s.momentum_score, 1)}/100 · {s.source}{s.is_proxy ? ' (proxy)' : ''}</li>
                ))}
              </ul>
            ) : <p role="status">No sector with momentum evidence.</p>}
          </div>
          <div>
            <h3>Weakest</h3>
            {!!weakest.length ? (
              <ul>
                {weakest.map(([sector, s]) => (
                  <li key={sector}>{sector} · {num(s.momentum_score, 1)}/100 · {s.source}{s.is_proxy ? ' (proxy)' : ''}</li>
                ))}
              </ul>
            ) : <p role="status">No sector with momentum evidence.</p>}
          </div>
        </div>
      </Card>

      {/* SECTOR TABLE */}
      <Card title="Sector Detail">
        <DataTable columns={['Sector', 'Source', 'Close', 'Momentum', 'Score', 'Volatility', 'Class', 'Members', 'Fresh', 'Rank', 'Note']}>
          {sectorEntries.map(([sector, s]) => (
            <tr key={sector}>
              <td><strong>{sector}</strong></td>
              <td>{s.source}{s.is_proxy ? ' · proxy' : ''}</td>
              <td>{rupee(s.close_inr)}</td>
              <td>{pct(s.momentum_pct)}</td>
              <td>{s.momentum_score != null ? num(s.momentum_score, 1) : '—'}</td>
              <td>{pct(s.volatility)}</td>
              <td><span className={volClass(s.volatility_class)}>{s.volatility_class}</span></td>
              <td>{s.members_with_evidence} / {s.member_count}</td>
              <td>{boolText(s.fresh)}</td>
              <td>{s.rank != null ? s.rank : '—'}</td>
              <td className="small">{s.note}</td>
            </tr>
          ))}
        </DataTable>
      </Card>

      {/* STOCK RELATIVE STRENGTH */}
      {view === 'stocks' && (
        <Card title="Stock Relative Strength">
          <p>
            Stock versus NIFTY and sector performance, relative volume, trend
            consistency, volatility-adjusted strength, liquidity and modeled
            transaction costs. Composites are computed only where evidence exists.
          </p>
          <DataTable columns={['Symbol', 'Sector', 'vs NIFTY', 'vs Sector', 'Rel Volume', 'Trend Consistency', 'Vol-Adj Strength', 'Liquidity', 'Composite', 'Rank', 'Fresh']}>
            {scoredStocks.map(([symbol, s]) => (
              <tr key={symbol}>
                <td><strong>{symbol}</strong></td>
                <td>{s.sector ?? '—'}</td>
                <td>{pct(s.vs_nifty_pct)}</td>
                <td>{pct(s.vs_sector_pct)}</td>
                <td>{num(s.relative_volume, 2)}</td>
                <td>{num(s.trend_consistency, 2)}</td>
                <td>{num(s.volatility_adjusted_strength, 2)}</td>
                <td>{num(s.liquidity_score, 0)}/100</td>
                <td>{num(s.composite_score, 1)}</td>
                <td>{s.composite_rank != null ? s.composite_rank : '—'}</td>
                <td>{boolText(s.fresh)}</td>
              </tr>
            ))}
            {stockEntries.filter(([, s]) => !s.available).map(([symbol, s]) => (
              <tr key={symbol} className="unavailable-row">
                <td><strong>{symbol}</strong></td>
                <td>{s.sector ?? '—'}</td>
                <td colSpan={9} className="small">Unavailable — {s.missing.join('; ') || 'insufficient evidence'}</td>
              </tr>
            ))}
          </DataTable>
        </Card>
      )}

      {/* STRATEGY COMPATIBILITY */}
      {strategies && (
        <Card title="Strategy Compatibility">
          <p>
            Market-condition compatibility for ORB, Momentum and VWAP. All rules are
            research hypotheses. {strategies.outcome}
          </p>
          <dl>
            <Metric label="Market condition">{strategies.market_condition}</Metric>
            <Metric label="Volatility class">{strategies.volatility_class}</Metric>
            <Metric label="Outcome">{strategies.outcome}</Metric>
          </dl>
          <DataTable columns={['Strategy', 'Suitable', 'Reason', 'Volatility Blocked', 'Missing Evidence']}>
            {Object.entries(strategies.strategies).map(([name, c]) => (
              <tr key={name}>
                <td><strong>{name}</strong></td>
                <td>{c.suitable === true ? 'Yes' : c.suitable === false ? 'No' : 'Unknown'}</td>
                <td className="small">{c.reason}</td>
                <td>{boolText(c.volatility_blocked)}</td>
                <td className="small">{c.missing_evidence.join('; ') || '—'}</td>
              </tr>
            ))}
          </DataTable>
          <p>
            Recommended: {strategies.recommended.join(', ') || 'none'} ·
            Unsuitable: {strategies.unsuitable.join(', ') || 'none'} ·
            Unknown: {strategies.unknown.join(', ') || 'none'}
          </p>
        </Card>
      )}

      {/* DATA FRESHNESS */}
      <Card title="Data Freshness and Coverage">
        {intel.data_freshness && (
          <DataTable columns={['Source', 'Available', 'Last Date', 'Session Age', 'Fresh']}>
            {Object.entries(intel.data_freshness as Record<string, { available: boolean; last_date: string | null; session_age: number | null; fresh: boolean }>).map(([key, v]) => (
              <tr key={key}>
                <td>{key}</td>
                <td>{boolText(v.available)}</td>
                <td>{v.last_date ?? '—'}</td>
                <td>{v.session_age != null ? v.session_age : '—'}</td>
                <td>{boolText(v.fresh)}</td>
              </tr>
            ))}
          </DataTable>
        )}
        {intel.missing_evidence.length && (
          <>
            <h3>Missing evidence</h3>
            <ul>{intel.missing_evidence.map((m, i) => <li key={i}>{m}</li>)}</ul>
          </>
        )}
      </Card>

      {/* SHADOW COMPARISON */}
      {view === 'scan' && scan && (
        <Card title="Shadow Scanner Comparison (Four Modes)">
          <p>
            Compares four independent research modes over the same universe and budget:
            A baseline (no intelligence), B market intelligence only, C sector
            intelligence only, D combined market and sector intelligence. Shows
            promotions, displacements, ranking changes and missing evidence. Original
            trading decisions are preserved.
          </p>
          <dl>
            <Metric label="Budget">{rupee(Number(scan.budget_inr))}</Metric>
            <Metric label="As of">{scan.as_of}</Metric>
          </dl>
          <DataTable columns={['Mode', 'Available', 'Selected', 'Rejected', 'No Suitable Stocks', 'Error']}>
            {Object.entries(scan.modes).map(([mode, m]) => (
              <tr key={mode}>
                <td><strong>{mode}</strong></td>
                <td>{boolText(m.available)}</td>
                <td>{m.selected_count}</td>
                <td>{m.rejected_count}</td>
                <td>{boolText(m.no_suitable_stocks)}</td>
                <td className="small">{m.error ?? '—'}</td>
              </tr>
            ))}
          </DataTable>
          <h3>Promotions (selected with intelligence, not in baseline)</h3>
          {hasPromotions ? (
            <ul>{scan.promotions.map(p => <li key={`${p.mode}-${p.symbol}`}>{p.symbol} ({p.mode}) · rank {p.rank}</li>)}</ul>
          ) : <p role="status">None.</p>}
          <h3>Displacements (in baseline, dropped with intelligence)</h3>
          {hasDisplacements ? (
            <ul>{scan.displacements.map(d => <li key={`${d.mode}-${d.symbol}`}>{d.symbol} ({d.mode}) · was rank {d.baseline_rank}</li>)}</ul>
          ) : <p role="status">None.</p>}
          <h3>Ranking changes</h3>
          {hasRankingChanges ? (
            <DataTable columns={['Symbol', 'Baseline Rank', 'Mode Rank', 'Change']}>
              {scan.ranking_changes.map(r => (
                <tr key={r.symbol}>
                  <td>{r.symbol}</td>
                  <td>{r.baseline_rank != null ? r.baseline_rank : '—'}</td>
                  <td>{r.mode_rank != null ? r.mode_rank : '—'}</td>
                  <td>{r.change != null ? `${signPlus(r.change)}${num(r.change, 0)}` : '—'}</td>
                </tr>
              ))}
            </DataTable>
          ) : <p role="status">None.</p>}
          <h3>Missing evidence summary</h3>
          <DataTable columns={['Mode', 'Symbols with missing information', 'No suitable stocks']}>
            {Object.entries(scan.missing_evidence_summary as Record<string, { symbols_with_missing_information: number; symbols: string[]; no_suitable_stocks: boolean }>).map(([mode, v]) => (
              <tr key={mode}>
                <td>{mode}</td>
                <td>{v.symbols_with_missing_information}</td>
                <td>{boolText(v.no_suitable_stocks)}</td>
              </tr>
            ))}
          </DataTable>
        </Card>
      )}

      <div className="nav-hints">
        <Button type="button" onClick={() => setView('overview')} disabled={view === 'overview'}>Overview</Button>
        <Button type="button" onClick={() => setView('stocks')} disabled={view === 'stocks'}>Stock Relative Strength</Button>
        <Button type="button" onClick={() => setView('scan')} disabled={view === 'scan'}>Shadow Comparison</Button>
      </div>
    </div>
  );
}
