import { useEffect, useMemo, useState } from 'react';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { STRATEGY_LABELS, type EquityHistory, type MetricsResponse } from './types';
import { inr, pct, pnlClass, ratePct, signedInr, strategyColor } from './format';

const compactCurrency = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', maximumFractionDigits: 0,
});
const timeFormat = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false,
});

function shortTime(value: number): string {
  return timeFormat.format(value);
}

function pathFor(points: { x: number; y: number }[]): string {
  return points.map((point, index) =>
    `${index === 0 ? 'M' : 'L'} ${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(' ');
}

type EquitySeries = {
  name: string;
  color: string;
  raw: { at: string; value: number; ms: number }[];
  path: string;
  latest: number;
};

function EquityCurve({ history }: { history: EquityHistory }) {
  const width = 640;
  const height = 220;
  const left = 70;
  const right = 16;
  const top = 16;
  const bottom = 30;

  const series: EquitySeries[] = useMemo(() => {
    const entries = Object.entries(history.portfolios ?? {});
    const prepared = entries.map(([name, points], index) => {
      const raw = (points ?? []).map(point => {
        const value = typeof point.equity_paise === 'number'
          ? point.equity_paise / 100
          : (point.equity_inr ?? NaN);
        const ms = Date.parse(point.at);
        return { at: point.at, value, ms };
      }).filter(point => Number.isFinite(point.value) && Number.isFinite(point.ms))
        .sort((a, b) => a.ms - b.ms);
      return { name, color: strategyColor(name, index), raw };
    }).filter(item => item.raw.length > 0);
    if (!prepared.length) return [];
    const allMs = prepared.flatMap(item => item.raw.map(point => point.ms));
    const allValues = prepared.flatMap(item => item.raw.map(point => point.value));
    const minMs = Math.min(...allMs);
    const maxMs = Math.max(...allMs);
    const minValue = Math.min(...allValues);
    const maxValue = Math.max(...allValues);
    const valuePad = maxValue === minValue ? Math.max(Math.abs(maxValue) * 0.01, 1) : (maxValue - minValue) * 0.08;
    const low = minValue - valuePad;
    const high = maxValue + valuePad;
    const maxIndex = Math.max(1, ...prepared.map(item => item.raw.length - 1));
    const xFor = (point: { ms: number }, index: number) => {
      if (maxMs > minMs) {
        return left + ((point.ms - minMs) / (maxMs - minMs)) * (width - left - right);
      }
      return left + (index / maxIndex) * (width - left - right);
    };
    const yFor = (value: number) =>
      top + (1 - (value - low) / (high - low)) * (height - top - bottom);
    return prepared.map(({ name, color, raw }) => {
      const points = raw.map((point, index) => ({
        x: xFor(point, index), y: yFor(point.value),
      }));
      return {
        name, color, raw,
        path: pathFor(points),
        latest: raw[raw.length - 1].value,
      };
    });
  }, [history]);

  if (!series.length) {
    return <p className="research-chart-empty">No equity history has been recorded for this session yet.</p>;
  }
  const allValues = series.flatMap(item => item.raw.map(point => point.value));
  const low = Math.min(...allValues);
  const high = Math.max(...allValues);
  const pad = high === low ? Math.max(Math.abs(high) * 0.01, 1) : (high - low) * 0.08;
  const domainLow = low - pad;
  const domainHigh = high + pad;
  const yFor = (value: number) =>
    top + (1 - (value - domainLow) / (domainHigh - domainLow)) * (height - top - bottom);
  const firstTime = Math.min(...series.map(item => item.raw[0].ms));
  const lastTime = Math.max(...series.map(item => item.raw[item.raw.length - 1].ms));
  return (
    <figure className="research-chart">
      <figcaption>Equity curve per isolated portfolio (INR)</figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img"
        aria-label="Equity curve chart for each PAPER strategy portfolio">
        {[0, 0.5, 1].map(fraction => {
          const value = domainLow + (domainHigh - domainLow) * fraction;
          const y = yFor(value);
          return <g key={fraction}>
            <line x1={left} x2={width - right} y1={y} y2={y} className="research-chart-grid" />
            <text x={left - 8} y={y + 4} textAnchor="end" className="research-chart-axis">
              {compactCurrency.format(value)}
            </text>
          </g>;
        })}
        {series.map(item => (
          <path key={item.name} d={item.path} fill="none" stroke={item.color} strokeWidth={2.2}
            strokeLinejoin="round" strokeLinecap="round" />
        ))}
        <line x1={left} x2={width - right} y1={height - bottom} y2={height - bottom} className="research-chart-axis-line" />
        <text x={left} y={height - 8} className="research-chart-axis">{shortTime(firstTime)} IST</text>
        {firstTime !== lastTime && <text x={width - right} y={height - 8} textAnchor="end" className="research-chart-axis">
          {shortTime(lastTime)} IST
        </text>}
      </svg>
      <div className="research-chart-legend">
        {series.map(item => (
          <span key={item.name}>
            <i style={{ background: item.color }} />{STRATEGY_LABELS[item.name] ?? item.name}: {inr(item.latest)}
          </span>
        ))}
      </div>
    </figure>
  );
}

function NetPnlBars({ metrics }: { metrics: Record<string, { net_pnl_inr?: number | null }> }) {
  const entries = Object.entries(metrics).flatMap(([name, item]) => {
    const value = item.net_pnl_inr;
    return typeof value === 'number' && Number.isFinite(value) ? [{ name, value }] : [];
  });
  if (!entries.length) {
    return <p className="research-chart-empty">No portfolio metrics are available for charting yet.</p>;
  }
  const width = 640;
  const height = 200;
  const left = 60;
  const right = 20;
  const top = 24;
  const bottom = 46;
  const values = entries.map(({ value }) => value);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const span = high - low || 1;
  const zeroY = top + (1 - (0 - low) / span) * (height - top - bottom);
  const slot = (width - left - right) / entries.length;
  const barWidth = Math.min(72, slot * 0.55);
  return (
    <figure className="research-chart">
      <figcaption>Net realized P&amp;L by portfolio (INR, fees included once)</figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img"
        aria-label="Bar chart of net realized P and L per PAPER strategy portfolio">
        <line x1={left} x2={width - right} y1={zeroY} y2={zeroY} className="research-chart-axis-line" />
        {entries.map(({ name, value }, index) => {
          const yValue = top + (1 - (value - low) / span) * (height - top - bottom);
          const y = Math.min(yValue, zeroY);
          const barHeight = Math.max(1, Math.abs(zeroY - yValue));
          const x = left + index * slot + (slot - barWidth) / 2;
          const color = value >= 0 ? '#78edac' : '#ff9b9b';
          return <g key={name}>
            <rect x={x} y={y} width={barWidth} height={barHeight} rx={3} fill={color} opacity={0.85} />
            <text x={x + barWidth / 2} y={value >= 0 ? y - 6 : y + barHeight + 14}
              textAnchor="middle" className="research-chart-value">
              {signedInr(value)}
            </text>
            <text x={x + barWidth / 2} y={height - 14} textAnchor="middle" className="research-chart-axis">
              {name}
            </text>
          </g>;
        })}
      </svg>
    </figure>
  );
}

export function VisualAnalytics({
  sessionId, refreshToken = 0,
}: { sessionId?: string; refreshToken?: number }) {
  const [equity, setEquity] = useState<EquityHistory>();
  const [metrics, setMetrics] = useState<MetricsResponse>();
  const [error, setError] = useState('');

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (sessionId) params.set('session_id', sessionId);
    const query = params.toString();
    const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]);
    void Promise.all([
      fetch(`/api/strategy-research/equity-history${query ? `?${query}` : ''}`, {
        headers: dashboardHeaders, cache: 'no-store', signal,
      }),
      fetch(`/api/strategy-research/metrics${query ? `?${query}` : ''}`, {
        headers: dashboardHeaders, cache: 'no-store', signal,
      }),
    ]).then(async ([equityResponse, metricsResponse]) => {
      const equityBody = await equityResponse.json().catch(() => ({}));
      const metricsBody = await metricsResponse.json().catch(() => ({}));
      if (!equityResponse.ok) throw new Error(equityBody.detail || `HTTP ${equityResponse.status}`);
      if (!metricsResponse.ok) throw new Error(metricsBody.detail || `HTTP ${metricsResponse.status}`);
      if (!lifetime.signal.aborted) {
        setEquity(equityBody as EquityHistory);
        setMetrics(metricsBody as MetricsResponse);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load strategy analytics.');
      }
    });
    return () => lifetime.abort();
  }, [sessionId, refreshToken]);

  const metricEntries = Object.entries(metrics?.metrics ?? {});
  return (
    <Card title="Visual analytics">
      <p>
        Decimal paise analytics over completed simulated round trips. Unavailable metrics are shown
        explicitly rather than fabricated; modeled slippage is embedded in fill prices.
      </p>
      {error && <p role="alert">{error}</p>}
      {!equity && !metrics && !error && <p role="status">Loading visual analytics…</p>}
      {equity && <EquityCurve history={equity} />}
      {metrics && <>
        <NetPnlBars metrics={metrics.metrics} />
        {metricEntries.length > 0 && (
          <DataTable columns={[
            'Portfolio', 'Closed trades', 'Win rate', 'Net P&L', 'Return %',
            'Profit factor', 'Expectancy', 'Max drawdown', 'Evidence',
          ]}>
            {metricEntries.map(([name, item]) => (
              <tr key={name}>
                <td><strong>{STRATEGY_LABELS[name] ?? name}</strong></td>
                <td>{item.total_trades ?? 'Unavailable'}</td>
                <td>{ratePct(item.win_rate)}</td>
                <td className={pnlClass(item.net_pnl_inr)}>{signedInr(item.net_pnl_inr)}</td>
                <td>{pct(item.return_pct)}</td>
                <td>{item.profit_factor == null ? 'Unavailable' : item.profit_factor.toFixed(2)}</td>
                <td className={pnlClass(item.expectancy_inr)}>{signedInr(item.expectancy_inr)}</td>
                <td>{inr(item.max_drawdown_inr)}</td>
                <td>{item.insufficient_evidence
                  ? `Insufficient evidence${item.evidence_level ? ` (${item.evidence_level})` : ''}`
                  : (item.evidence_level ?? 'Available')}</td>
              </tr>
            ))}
          </DataTable>
        )}
        {metricEntries.length > 0 && (
          <div className="research-table-scroll">
            <DataTable columns={[
              'Portfolio', 'Mean hold (s)', 'Mean realized R', 'Longest win streak',
              'Longest loss streak', 'Capital utilization', 'Daily loss limit used',
            ]}>
              {metricEntries.map(([name, item]) => (
                <tr key={name}>
                  <td>{STRATEGY_LABELS[name] ?? name}</td>
                  <td>{item.average_holding_seconds ?? 'Unavailable'}</td>
                  <td>{item.average_realized_r?.toFixed(4) ?? 'Unavailable'}</td>
                  <td>{item.max_consecutive_wins ?? 'Unavailable'}</td>
                  <td>{item.max_consecutive_losses ?? 'Unavailable'}</td>
                  <td>{pct(item.capital_utilization_pct)}</td>
                  <td>{pct(item.daily_loss_limit_utilization_pct)}</td>
                </tr>
              ))}
            </DataTable>
          </div>
        )}
        {metricEntries.some(([, item]) => Object.keys(item.unavailable_metrics ?? {}).length > 0) && (
          <div className="research-muted">
            <h3>Explicit unavailable metrics</h3>
            <ul>
              {metricEntries.flatMap(([name, item]) =>
                Object.entries(item.unavailable_metrics ?? {}).map(([metric, reason]) => (
                  <li key={`${name}-${metric}`}>{name} · {metric}: {reason}</li>
                )))}
            </ul>
          </div>
        )}
        {!!metrics?.notes?.length && <ul className="research-disclosures">
          {metrics.notes.map((line, index) => <li key={index}>{line}</li>)}
        </ul>}
      </>}
    </Card>
  );
}
