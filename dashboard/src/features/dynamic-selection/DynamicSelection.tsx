import { useEffect, useState } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { Button } from '../../components/Button';

type Factor = {
  name: string; available: boolean; value: number | null; score: number | null;
  weight: number; note: string;
};
type StrategyFit = {
  strategy: string; suitable: boolean | null; reason: string; missing: string[];
};
type Candidate = {
  symbol: string; token: string; name: string | null;
  eligible: boolean; eligible_reason: string | null;
  selected: boolean; rank: number; score: number | null;
  factors: Record<string, Factor>;
  rejection_reason: string | null;
  data_freshness: Record<string, unknown>;
  estimated_costs: {
    reference_price_inr?: number; quantity_available?: number;
    round_trip_fees_inr?: number; spread_paise?: number | null;
    budget_utilization?: number | null;
  };
  risk_indicators: {
    atr_pct?: number | null; volatility?: number | null; rsi?: number | null;
    spread_bps?: number | null;
  };
  missing_information: string[];
  strategy_fit: Record<string, StrategyFit>;
  quantity_available: number | null;
};
type BaselineComparison = {
  baseline_symbols: string[]; baseline_size: number;
  selected_symbols: string[]; selected_size: number;
  overlap: string[]; dynamic_only: string[]; baseline_only: string[]; note: string;
};
type CoverageReport = {
  total_master_instruments: number;
  eligible_instruments: number;
  instruments_with_historical_evidence: number;
  instruments_with_fresh_historical_evidence: number;
  instruments_actually_scored: number;
  instruments_missing_data: number;
  instruments_excluded_stale_evidence: number;
  instruments_excluded_future_evidence: number;
  quote_budget_state: string;
  quote_budget_exhausted: boolean;
  intraday_budget_state: string;
  intraday_budget_exhausted: boolean;
  selected_instruments: number;
  rejected_instruments: number;
  coverage_percentage: number;
  historical_coverage_percentage: number;
  scored_coverage_percentage: number;
  missing_data_breakdown: Record<string, number>;
};
type Snapshot = {
  as_of: string; generated_at: string; budget_inr: string;
  master_total: number; eligible_total: number; evaluated: number;
  selected_count: number; rejected_count: number;
  selected: Candidate[]; rejected: Candidate[];
  missing_data_counts: Record<string, number>;
  provider_stats: Record<string, unknown>;
  market_direction: { direction: string | null; source: string | null; evidence: string | null } | null;
  sector_strength: { sectors: Record<string, Record<string, unknown>>; source: string | null } | null;
  no_suitable_stocks: boolean; outcome: string; disclosures: string[];
  baseline_comparison: BaselineComparison;
  coverage_report?: CoverageReport;
  admission_order?: string[];
  is_shadow: boolean; paper_only: boolean; baseline_untouched: boolean;
};
type AdmissionDecision = {
  symbol: string; strategy: string; admitted: boolean;
  reason: string; score: number | null; quantity: number; rank: number | null;
};
type AdmissionChange = { symbol: string; strategy: string; cycle_at?: string };
type RankedAdmission = {
  as_of: string; cycle_count: number;
  max_concurrent_positions: number; max_daily_entries: number;
  policies: Record<string, { cycle_at: string; policy: string; candidate_count: number;
    admitted_count: number; decisions: AdmissionDecision[] }[]>;
  comparison: {
    admitted_first_eligible: number; admitted_ranked: number; cycle_count: number;
    cycles_with_divergence: number;
    would_have_displaced: AdmissionChange[];
    would_have_promoted: AdmissionChange[];
    interpretation: string;
  };
  profitability_claimed: boolean; disclaimer: string;
};
type StatusResponse = {
  latest: Snapshot | null;
  history: {
    as_of: string; generated_at: string; budget_inr: string;
    eligible_total: number; evaluated: number; selected_count: number;
    no_suitable_stocks: boolean; outcome: string;
    coverage_report?: Partial<CoverageReport>;
  }[];
  ranked_admission: RankedAdmission | null;
  paper_only: boolean; baseline_untouched: boolean;
};

const endpoint = '/api/dashboard/dynamic-selection';
const runEndpoint = `${endpoint}/run`;
const rankedEndpoint = `${endpoint}/ranked-admission`;
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const rupee = (value: number | null | undefined) => value != null ? currency.format(value) : '—';
const ist = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' });
const stamp = (value: string | null | undefined) => value ? ist.format(new Date(value)) : '—';

// Baseline fixed watchlist documented in config.paper-full-day.json (strategy.live_symbols).
const BASELINE_PRESET = [
  'RELIANCE-EQ', 'HDFCBANK-EQ', 'ICICIBANK-EQ', 'INFY-EQ', 'TCS-EQ', 'SBIN-EQ',
  'BHARTIARTL-EQ', 'ITC-EQ', 'LT-EQ', 'AXISBANK-EQ', 'KOTAKBANK-EQ',
  'HINDUNILVR-EQ', 'SUNPHARMA-EQ', 'MARUTI-EQ',
];
const BUDGET_SCENARIOS = [100, 200, 1000, 10000, 100000];

function factorLine(factor: Factor): string {
  if (!factor.available) return `${factor.name}: unavailable — ${factor.note}`;
  return `${factor.name}: ${factor.score?.toFixed(1)}/100 — ${factor.note}`;
}

export function DynamicSelection() {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [budget, setBudget] = useState('200');
  const [baseline, setBaseline] = useState(BASELINE_PRESET.join(', '));
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null);
  const [ranked, setRanked] = useState<RankedAdmission | null>(null);
  const [concurrency, setConcurrency] = useState('2');
  const [dailyEntries, setDailyEntries] = useState('5');

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(endpoint, { headers: dashboardHeaders, signal: controller.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const result: StatusResponse = await response.json();
        setStatus(result);
        setSnapshot(result.latest);
        if (result.ranked_admission) setRanked(result.ranked_admission);
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Failed to load');
      }
    }
    void load();
    return () => controller.abort();
  }, []);

  async function runRankedAdmission() {
    setBusy(true);
    setError('');
    try {
      if (!snapshot) throw new Error('Run a scan first so a candidate set exists.');
      if (!snapshot.admission_order) {
        throw new Error('Run a new research scan to capture candidate arrival order.');
      }
      const eligible = new Map(
        [...snapshot.selected, ...snapshot.rejected].filter(c => c.eligible).map(c => [c.symbol, c]),
      );
      const candidates = snapshot.admission_order.map(symbol => {
        const candidate = eligible.get(symbol);
        if (!candidate) throw new Error('Run a new research scan to refresh candidate arrival order.');
        return {
          symbol,
          score: candidate.score,
          price_paise: Math.round((candidate.estimated_costs?.reference_price_inr ?? 0) * 100),
          quantity: candidate.quantity_available ?? 0,
          strategy: 'dynamic-scan',
          observed_at: snapshot.generated_at,
          evidence_status: candidate.data_freshness.daily_freshness_status ?? 'missing',
        };
      });
      if (candidates.length === 0) throw new Error('Run a scan first so a candidate set exists.');
      const response = await fetch(rankedEndpoint, {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify({
          cycles: [candidates],
          max_concurrent_positions: Number(concurrency),
          max_daily_entries: Number(dailyEntries),
          research_only_confirmed: confirmed,
        }),
        signal: AbortSignal.timeout(60_000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      setRanked(body);
      const refreshed = await fetch(endpoint, { headers: dashboardHeaders });
      if (refreshed.ok) setStatus(await refreshed.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ranked admission run failed');
    } finally {
      setBusy(false);
    }
  }

  async function run() {
    setBusy(true);
    setError('');
    try {
      const response = await fetch(runEndpoint, {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify({
          budget_inr: Number(budget),
          baseline_symbols: baseline.split(',').map(s => s.trim()).filter(Boolean),
          research_only_confirmed: confirmed,
        }),
        // A full-universe cached scan can take a while on modest hardware.
        signal: AbortSignal.timeout(180_000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      setSnapshot(body);
      setSelectedSymbol(body.selected?.[0]?.symbol ?? null);
      const refreshed = await fetch(endpoint, { headers: dashboardHeaders });
      if (refreshed.ok) setStatus(await refreshed.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Run failed');
    } finally {
      setBusy(false);
    }
  }

  const selected = snapshot?.selected.find(c => c.symbol === selectedSymbol) ?? snapshot?.selected[0];

  return (
    <div className="dynamic-selection">
      <Card label="Dynamic Selection Shadow">
        <h2>Dynamic Stock Selection · Shadow Evaluation</h2>
        <p>
          Research-only scanner for the eligible dated NSE equity universe. PAPER only;
          no orders; no broker contact; the fixed baseline watchlist, trades, positions and
          risk limits are never changed. Ranking scores are 0–100 indices, not probabilities
          of profit. NO SUITABLE STOCKS is a valid outcome.
        </p>
        <div className="dynamic-selection-controls">
          <label>
            Virtual budget (INR)
            <select value={budget} onChange={event => setBudget(event.target.value)}>
              {BUDGET_SCENARIOS.map(value => (
                <option key={value} value={value}>{rupee(value)}</option>
              ))}
            </select>
          </label>
          <label>
            Baseline symbols for comparison (comma-separated)
            <input value={baseline} onChange={event => setBaseline(event.target.value)} size={60} />
          </label>
          <label>
            <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
            I confirm this is a PAPER research run (offline, no broker contact)
          </label>
          <Button type="button" onClick={() => void run()} disabled={busy || !confirmed}>
            {busy ? 'Running…' : 'Run research scan'}
          </Button>
          <label>
            Concurrent slots
            <select value={concurrency} onChange={event => setConcurrency(event.target.value)}>
              <option value="1">1</option><option value="2">2</option>
              <option value="3">3</option><option value="5">5</option>
            </select>
          </label>
          <label>
            Daily entries
            <select value={dailyEntries} onChange={event => setDailyEntries(event.target.value)}>
              <option value="2">2</option><option value="5">5</option>
              <option value="10">10</option>
            </select>
          </label>
          <Button type="button" onClick={() => void runRankedAdmission()} disabled={busy || !confirmed}>
            Compare admission policies
          </Button>
        </div>
        {error && <p role="alert">{error}</p>}
      </Card>

      {snapshot ? (
        <>
          <Card title={`Scan ${snapshot.as_of} · budget ${rupee(Number(snapshot.budget_inr))}`}>
            <p className="data-label">
              Generated {stamp(snapshot.generated_at)} · outcome <strong>{snapshot.outcome}</strong>
              {snapshot.is_shadow && ' · shadow'} · {snapshot.paper_only ? 'PAPER only' : ''}
              {snapshot.baseline_untouched && ' · baseline untouched'}
            </p>
            <dl>
              <Metric label="Master instruments">{snapshot.master_total.toLocaleString('en-IN')}</Metric>
              <Metric label="Eligible instruments">{snapshot.eligible_total.toLocaleString('en-IN')}</Metric>
              <Metric label="Actually evaluated">{snapshot.evaluated.toLocaleString('en-IN')}</Metric>
              <Metric label="Selected">{snapshot.selected_count}</Metric>
              <Metric label="Rejected">{snapshot.rejected_count}</Metric>
            </dl>
            {snapshot.no_suitable_stocks && (
              <p role="status">NO SUITABLE STOCKS for this budget — a valid outcome. No candidates passed the gates.</p>
            )}
            {snapshot.coverage_report && (
              <>
                <h3>Market coverage</h3>
                <dl>
                  <Metric label="Total master instruments">
                    {snapshot.coverage_report.total_master_instruments.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="Eligible instruments">
                    {snapshot.coverage_report.eligible_instruments.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="With historical evidence">
                    {snapshot.coverage_report.instruments_with_historical_evidence.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="With fresh evidence">
                    {snapshot.coverage_report.instruments_with_fresh_historical_evidence.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="Actually scored">
                    {snapshot.coverage_report.instruments_actually_scored.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="Missing data">
                    {snapshot.coverage_report.instruments_missing_data.toLocaleString('en-IN')}
                  </Metric>
                  <Metric label="Excluded · stale evidence">
                    {snapshot.coverage_report.instruments_excluded_stale_evidence}
                  </Metric>
                  <Metric label="Excluded · future evidence">
                    {snapshot.coverage_report.instruments_excluded_future_evidence}
                  </Metric>
                  <Metric label="Quote budget">
                    {snapshot.coverage_report.quote_budget_state.replace(/_/g, ' ')}
                  </Metric>
                  <Metric label="Intraday budget">
                    {snapshot.coverage_report.intraday_budget_state.replace(/_/g, ' ')}
                  </Metric>
                  <Metric label="Selected">{snapshot.coverage_report.selected_instruments}</Metric>
                  <Metric label="Rejected">{snapshot.coverage_report.rejected_instruments}</Metric>
                  <Metric label="Fresh coverage">
                    {snapshot.coverage_report.coverage_percentage}%
                  </Metric>
                  <Metric label="Historical coverage">
                    {snapshot.coverage_report.historical_coverage_percentage}%
                  </Metric>
                </dl>
                <p className="data-label">
                  A low fresh-coverage figure means the universe lacks current daily evidence,
                  not that the stocks are unsuitable.
                </p>
              </>
            )}

            <h3>Market and sector conditions</h3>
            {snapshot.market_direction?.direction ? (
              <p>Market direction: {snapshot.market_direction.direction}
                {snapshot.market_direction.source ? ` (source: ${snapshot.market_direction.source})` : ''}</p>
            ) : <p>No market direction evidence supplied — factor excluded, not fabricated.</p>}
            {snapshot.sector_strength ? (
              <p>Sector strength evidence present for {Object.keys(snapshot.sector_strength.sectors ?? {}).length} sector(s).</p>
            ) : <p>No sector strength evidence supplied — factor excluded, not fabricated.</p>}
            <h3>Missing data</h3>
            {Object.keys(snapshot.missing_data_counts ?? {}).length > 0 ? (
              <ul>
                {Object.entries(snapshot.missing_data_counts).map(([reason, count]) => (
                  <li key={reason}>{reason}: {count}</li>
                ))}
              </ul>
            ) : <p>No missing data recorded.</p>}
            <ul>
              {(snapshot.disclosures ?? []).map((line, index) => <li key={index}>{line}</li>)}
            </ul>
          </Card>

          <Card title="Candidate rankings">
            {snapshot.selected.length === 0 ? (
              <p>No candidates selected for this budget.</p>
            ) : (
              <DataTable columns={['Rank', 'Symbol', 'Score', 'Price', 'Qty available', 'Est. costs', 'ATR%', 'Strategy fit', 'Detail']}>
                {snapshot.selected.map(candidate => (
                  <tr key={candidate.token} className={candidate.symbol === selected?.symbol ? 'selected' : ''}>
                    <td>{candidate.rank}</td>
                    <td><strong>{candidate.symbol}</strong></td>
                    <td>{candidate.score?.toFixed(1) ?? '—'}</td>
                    <td>{rupee(candidate.estimated_costs?.reference_price_inr)}</td>
                    <td>{candidate.quantity_available ?? '—'}</td>
                    <td>{rupee(candidate.estimated_costs?.round_trip_fees_inr)}</td>
                    <td>{candidate.risk_indicators?.atr_pct != null ? `${(candidate.risk_indicators.atr_pct * 100).toFixed(2)}%` : '—'}</td>
                    <td>
                      {Object.values(candidate.strategy_fit ?? {}).map(fit => (
                        <div key={fit.strategy}>
                          {fit.strategy}: {fit.suitable === true ? 'suitable' : fit.suitable === false ? 'not suitable' : 'unknown'}
                        </div>
                      ))}
                    </td>
                    <td>
                      <Button type="button" onClick={() => setSelectedSymbol(candidate.symbol)}>
                        {candidate.symbol === selected?.symbol ? 'Selected' : 'View'}
                      </Button>
                    </td>
                  </tr>
                ))}
              </DataTable>
            )}
          </Card>

          {selected && (
            <Card title={`${selected.symbol} — selection explanation`}>
              <p>
                Score {selected.score?.toFixed(1) ?? '—'}/100 (ranking index, not a profit probability) ·
                eligibility: {selected.eligible ? 'eligible' : selected.eligible_reason ?? 'not eligible'}
              </p>
              <h3>Ranking factors</h3>
              <ul>
                {Object.values(selected.factors ?? {}).map(factor => (
                  <li key={factor.name}>{factorLine(factor)}</li>
                ))}
              </ul>
              <h3>Estimated trading costs</h3>
              <dl>
                <Metric label="Reference price">{rupee(selected.estimated_costs?.reference_price_inr)}</Metric>
                <Metric label="Quantity available">{selected.quantity_available ?? '—'}</Metric>
                <Metric label="Round-trip fees">{rupee(selected.estimated_costs?.round_trip_fees_inr)}</Metric>
                <Metric label="Budget utilization">
                  {selected.estimated_costs?.budget_utilization != null
                    ? `${(selected.estimated_costs.budget_utilization * 100).toFixed(1)}%` : '—'}
                </Metric>
              </dl>
              <h3>Risk indicators</h3>
              <dl>
                <Metric label="ATR%">{selected.risk_indicators?.atr_pct != null ? `${(selected.risk_indicators.atr_pct * 100).toFixed(2)}%` : '—'}</Metric>
                <Metric label="Volatility">{selected.risk_indicators?.volatility?.toFixed(4) ?? '—'}</Metric>
                <Metric label="RSI">{selected.risk_indicators?.rsi?.toFixed(1) ?? '—'}</Metric>
                <Metric label="Spread bps">{selected.risk_indicators?.spread_bps?.toFixed(1) ?? '—'}</Metric>
              </dl>
              <h3>Strategy suitability</h3>
              {Object.values(selected.strategy_fit ?? {}).map(fit => (
                <p key={fit.strategy}>
                  <strong>{fit.strategy}</strong>:{' '}
                  {fit.suitable === true ? 'suitable' : fit.suitable === false ? 'not suitable' : 'unknown (missing evidence)'}
                  {' — '}{fit.reason}
                  {fit.missing.length > 0 && ` Missing: ${fit.missing.join(', ')}.`}
                </p>
              ))}
              <h3>Data freshness</h3>
              <p>
                Last daily candle: <strong>{String(selected.data_freshness?.daily ?? '—')}</strong>
                {selected.data_freshness?.daily_session_age != null
                  ? <> · trading-session age <strong>
                      {Number(selected.data_freshness.daily_session_age)}</strong></>
                  : null}
                {selected.data_freshness?.daily_freshness_status != null
                  ? <> · status <strong>
                      {String(selected.data_freshness.daily_freshness_status)}</strong></>
                  : null}
                {' · '}Intraday: {String(selected.data_freshness?.intraday ?? '—')} ·
                {' '}Quote: {String(selected.data_freshness?.quote ?? '—')}
                {selected.data_freshness?.quote_age_seconds != null
                  ? ` (${Number(selected.data_freshness.quote_age_seconds).toFixed(0)}s old)` : ''}
              </p>
              {selected.missing_information.length > 0 && (
                <>
                  <h3>Missing information</h3>
                  <ul>
                    {selected.missing_information.map((item, index) => <li key={index}>{item}</li>)}
                  </ul>
                </>
              )}
            </Card>
          )}

          {snapshot.rejected.length > 0 && (
            <Card title="Rejected stocks">
              <DataTable columns={['Symbol', 'Reason', 'Missing information']}>
                {snapshot.rejected.map(candidate => (
                  <tr key={candidate.token}>
                    <td>{candidate.symbol}</td>
                    <td>{candidate.rejection_reason ?? '—'}</td>
                    <td>{candidate.missing_information.length > 0
                      ? candidate.missing_information.slice(0, 3).join('; ') : '—'}</td>
                  </tr>
                ))}
              </DataTable>
            </Card>
          )}

          {ranked && (
            <Card title="First-eligible vs ranked admission">
              <p>{ranked.comparison.interpretation}</p>
              <p className="data-label">
                Limits under test: {ranked.max_concurrent_positions} concurrent slot(s),{' '}
                {ranked.max_daily_entries} entries/day across {ranked.cycle_count} cycle(s).
              </p>
              <dl>
                <Metric label="Admitted · first eligible">{ranked.comparison.admitted_first_eligible}</Metric>
                <Metric label="Admitted · ranked">{ranked.comparison.admitted_ranked}</Metric>
                <Metric label="Cycles diverging">{ranked.comparison.cycles_with_divergence}</Metric>
                <Metric label="Would displace">{ranked.comparison.would_have_displaced.length}</Metric>
                <Metric label="Would promote">{ranked.comparison.would_have_promoted.length}</Metric>
              </dl>
              {ranked.comparison.would_have_promoted.length > 0 && (
                <>
                  <h3>Ranked admission would promote</h3>
                  <p>{ranked.comparison.would_have_promoted.map(item =>
                    item.cycle_at ? `${item.symbol} � ${stamp(item.cycle_at)}` : item.symbol,
                  ).join(', ')}</p>
                </>
              )}
              {ranked.comparison.would_have_displaced.length > 0 && (
                <>
                  <h3>Ranked admission would displace</h3>
                  <p>{ranked.comparison.would_have_displaced.map(item =>
                    item.cycle_at ? `${item.symbol} � ${stamp(item.cycle_at)}` : item.symbol,
                  ).join(', ')}</p>
                </>
              )}
              <p className="data-label" role="note">
                {ranked.disclaimer}
                {ranked.profitability_claimed === false && ' No profit figure is reported.'}
              </p>
            </Card>
          )}

          {snapshot.baseline_comparison && (
            <Card title="Fixed vs dynamic watchlist comparison">
              <p>{snapshot.baseline_comparison.note}</p>
              <dl>
                <Metric label="Baseline size">{snapshot.baseline_comparison.baseline_size}</Metric>
                <Metric label="Dynamic selected">{snapshot.baseline_comparison.selected_size}</Metric>
                <Metric label="Overlap">{snapshot.baseline_comparison.overlap.length}</Metric>
                <Metric label="Dynamic only">{snapshot.baseline_comparison.dynamic_only.length}</Metric>
                <Metric label="Baseline only">{snapshot.baseline_comparison.baseline_only.length}</Metric>
              </dl>
              {snapshot.baseline_comparison.overlap.length > 0 && (
                <p>Overlap: {snapshot.baseline_comparison.overlap.join(', ')}</p>
              )}
              {snapshot.baseline_comparison.dynamic_only.length > 0 && (
                <p>Dynamic only: {snapshot.baseline_comparison.dynamic_only.join(', ')}</p>
              )}
              {snapshot.baseline_comparison.baseline_only.length > 0 && (
                <p>Baseline only: {snapshot.baseline_comparison.baseline_only.join(', ')}</p>
              )}
            </Card>
          )}
        </>
      ) : (
        <Card label="Dynamic Selection Shadow">
          <p role="status">
            {status === null ? 'Loading shadow snapshots…'
              : 'No shadow scan has been run yet. Confirm the research-only checkbox and run a scan.'}
          </p>
        </Card>
      )}

      {status && status.history.length > 0 && (
        <Card title="Recent shadow runs">
          <DataTable columns={['As of', 'Generated', 'Budget', 'Eligible', 'Evaluated',
            'Fresh coverage', 'Selected', 'Outcome']}>
            {status.history.map((item, index) => (
              <tr key={index}>
                <td>{item.as_of}</td>
                <td>{stamp(item.generated_at)}</td>
                <td>{rupee(Number(item.budget_inr))}</td>
                <td>{item.eligible_total}</td>
                <td>{item.evaluated}</td>
                <td>{item.coverage_report?.coverage_percentage != null
                  ? `${item.coverage_report.coverage_percentage}%` : '—'}</td>
                <td>{item.selected_count}</td>
                <td>{item.outcome}</td>
              </tr>
            ))}
          </DataTable>
        </Card>
      )}
    </div>
  );
}
