import { useEffect, useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { FieldGroup } from '../../components/FieldGroup';
import { InputField } from '../../components/InputField';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import {
  STRATEGY_LABELS, STRATEGIES,
  type PortfolioSettings, type ResearchConfig,
} from './types';

type PortfolioNumberKey =
  | 'starting_capital_inr'
  | 'max_position_inr'
  | 'risk_per_entry_inr'
  | 'daily_loss_inr'
  | 'max_entries_per_day'
  | 'max_concurrent_positions';

const numberFields: { key: PortfolioNumberKey; label: string; whole?: boolean }[] = [
  { key: 'starting_capital_inr', label: 'Starting capital (INR)' },
  { key: 'max_position_inr', label: 'Max position (INR)' },
  { key: 'risk_per_entry_inr', label: 'Risk per entry (INR)' },
  { key: 'daily_loss_inr', label: 'Daily loss limit (INR)' },
  { key: 'max_entries_per_day', label: 'Max entries/day', whole: true },
  { key: 'max_concurrent_positions', label: 'Max concurrent positions', whole: true },
];

function defaultPortfolio(config: ResearchConfig, strategy: string): PortfolioSettings {
  return {
    strategy,
    starting_capital_inr: Number(config.defaults.starting_capital_inr ?? 100000),
    max_position_inr: Number(config.defaults.max_position_inr ?? 25000),
    risk_per_entry_inr: Number(config.defaults.risk_per_entry_inr ?? 1000),
    daily_loss_inr: Number(config.defaults.daily_loss_inr ?? 2000),
    max_entries_per_day: Number(config.defaults.max_entries_per_day ?? 5),
    max_concurrent_positions: Number(config.defaults.max_concurrent_positions ?? 2),
  };
}

function normalizePortfolios(
  config: ResearchConfig,
  selected: string[],
  existing: Record<string, PortfolioSettings>,
): Record<string, PortfolioSettings> {
  return Object.fromEntries(selected.map(name => {
    const current = existing[name] ?? config.portfolios[name] ?? defaultPortfolio(config, name);
    return [name, { ...current, strategy: name }];
  }));
}

export function StrategyConfigPanel({ onSaved }: { onSaved?: () => void }) {
  const [config, setConfig] = useState<ResearchConfig>();
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  const [evaluationMode, setEvaluationMode] = useState('shared');
  const [signalMode, setSignalMode] = useState('historical');
  const [selected, setSelected] = useState<string[]>([...STRATEGIES]);
  const [portfolios, setPortfolios] = useState<Record<string, PortfolioSettings>>({});

  function applyConfig(next: ResearchConfig) {
    setConfig(next);
    setEvaluationMode(next.evaluation_mode || 'shared');
    setSignalMode(next.signal_mode || 'historical');
    const names = next.strategies?.length ? next.strategies : [...STRATEGIES];
    setSelected(names);
    setPortfolios(normalizePortfolios(next, names, next.portfolios ?? {}));
  }

  useEffect(() => {
    const lifetime = new AbortController();
    void fetch('/api/strategy-research/config', {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        applyConfig(body as ResearchConfig);
        setError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not load strategy configuration.');
      }
    });
    return () => lifetime.abort();
  }, []);

  function toggleStrategy(name: string, checked: boolean) {
    setSelected(previous => {
      const next = checked
        ? [...new Set([...previous, name])]
        : previous.filter(item => item !== name);
      if (config) setPortfolios(normalizePortfolios(config, next, portfolios));
      return next;
    });
  }

  function updatePortfolio(strategy: string, key: PortfolioNumberKey, raw: string) {
    if (!config) return;
    const value = Number(raw);
    setPortfolios(previous => ({
      ...previous,
      [strategy]: {
        ...(previous[strategy] ?? config.portfolios[strategy] ?? defaultPortfolio(config, strategy)),
        strategy,
        [key]: Number.isFinite(value) ? value : 0,
      },
    }));
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!config) return;
    setError('');
    setMessage('');
    if (!selected.length) {
      setError('Select at least one strategy for PAPER research.');
      return;
    }
    let overrides: Record<string, Partial<PortfolioSettings>> = {};
    if (evaluationMode === 'independent') {
      for (const name of selected) {
        const row = portfolios[name] ?? config.portfolios[name] ?? defaultPortfolio(config, name);
        const cleaned: Partial<PortfolioSettings> = {};
        for (const field of numberFields) {
          const value = Number(row[field.key]);
          if (field.whole) {
            if (!Number.isInteger(value) || value < 1 || value > 100) {
              setError(`${STRATEGY_LABELS[name] ?? name}: ${field.label} must be an integer between 1 and 100.`);
              return;
            }
          } else if (!(value > 0) || !Number.isFinite(value)) {
            setError(`${STRATEGY_LABELS[name] ?? name}: ${field.label} must be a positive INR amount.`);
            return;
          }
          (cleaned as Record<string, number>)[field.key] = value;
        }
        overrides[name] = cleaned;
      }
    } else {
      overrides = {};
    }
    setSaving(true);
    try {
      const payload = {
        enabled: true,
        strategies: selected,
        evaluation_mode: evaluationMode,
        signal_mode: signalMode,
        max_concurrent_positions: config.max_concurrent_positions,
        ...(signalMode === 'live' ? { live_symbols: config.live_symbols ?? [] } : {}),
        portfolios: overrides,
      };
      const response = await fetch('/api/strategy-research/config', {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(8000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      applyConfig(body as ResearchConfig);
      setMessage(evaluationMode === 'independent'
        ? 'Strategy configuration saved. Independent PAPER portfolios use isolated sleeves.'
        : 'Strategy configuration saved in shared PAPER mode.');
      onSaved?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not save strategy configuration.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="Session configuration">
      <p>
        PAPER-only strategy research configuration. Changing these settings never places a real order
        and never enables LIVE_AUTO. Every independent strategy runs its own simulated virtual sleeve;
        accounts are never pooled.
      </p>
      {error && <p role="alert">{error}</p>}
      {!config && !error && <p role="status">Loading strategy configuration…</p>}
      {config && (
        <form onSubmit={save} noValidate>
          <p>
            Source: <strong>{config.source}</strong> · Saved setup: {config.saved ? 'yes' : 'no'} ·
            Default evaluation mode: <strong>{config.default_evaluation_mode}</strong> ·
            Enabled: {config.enabled ? 'yes' : 'no'}
          </p>
          {!config.saved && <p className="research-warning">
            Save a Paper Session Setup first before changing strategy configuration.
          </p>}
          <div className="research-config-grid">
            <label>Evaluation mode
              <Select value={evaluationMode} onChange={event => setEvaluationMode(event.target.value)}>
                {(config.available_evaluation_modes ?? ['shared', 'independent']).map(mode => (
                  <option key={mode} value={mode}>
                    {mode === 'independent' ? 'Independent PAPER portfolios' : 'Shared PAPER account'}
                  </option>
                ))}
              </Select>
            </label>
            <label>Signal mode
              <Select value={signalMode} onChange={event => setSignalMode(event.target.value)}>
                <option value="historical">Historical cached sessions</option>
                <option value="live">Prospective live read-only data</option>
              </Select>
            </label>
          </div>
          <FieldGroup title="Strategy portfolios">
            <div className="research-config-grid">
              {STRATEGIES.map(name => {
                const checked = selected.includes(name);
                return (
                  <label key={name} className="research-check">
                    <input type="checkbox" checked={checked}
                      onChange={event => toggleStrategy(name, event.target.checked)} />
                    {STRATEGY_LABELS[name] ?? name}
                    <span className="research-muted"> ({name})</span>
                  </label>
                );
              })}
            </div>
          </FieldGroup>
          {evaluationMode === 'independent' && selected.length > 0 && <FieldGroup title="Independent virtual portfolio limits">
            <p className="research-muted">
              Each portfolio below has isolated simulated cash, positions, risk limits, entry counters
              and drawdown. Same-symbol holdings may coexist across independent sleeves.
            </p>
            <div className="research-portfolio-config">
              {selected.map(name => {
                const row = portfolios[name] ?? config.portfolios[name] ?? defaultPortfolio(config, name);
                return (
                  <div key={name} className="research-config-card">
                    <h3>{STRATEGY_LABELS[name] ?? name}</h3>
                    <div className="research-config-grid">
                      {numberFields.map(field => (
                        <InputField key={field.key} label={field.label}
                          type="number"
                          min={field.whole ? 1 : 0.01}
                          max={field.whole ? 100 : 1_000_000_000}
                          step={field.whole ? 1 : 0.01}
                          value={Number.isFinite(Number(row[field.key])) ? String(row[field.key]) : ''}
                          onChange={event => updatePortfolio(name, field.key, event.target.value)} />
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </FieldGroup>}
          {evaluationMode === 'shared' && <p className="research-muted">
            Shared mode preserves the existing single PAPER simulation book. Selected strategies share
            that simulated account and its configured limits.
          </p>}
          <div className="research-actions">
            <Button type="submit" disabled={saving || !config.saved}>
              {saving ? 'Saving…' : 'Save strategy configuration'}
            </Button>
            {config.defaults && <span className="research-muted">
              Independent defaults: {inrDefault(config, 'starting_capital_inr')} capital ·
              {' '}{inrDefault(config, 'max_position_inr')} max position ·
              {' '}{inrDefault(config, 'risk_per_entry_inr')} risk/entry ·
              {' '}{inrDefault(config, 'daily_loss_inr')} daily loss ·
              {' '}{Number(config.defaults.max_entries_per_day ?? 5)} entries/day ·
              {' '}{Number(config.defaults.max_concurrent_positions ?? 2)} concurrent
            </span>}
          </div>
          {message && <p role="status">{message}</p>}
        </form>
      )}
      {config?.disclosures?.length ? <ul className="research-disclosures">
        {config.disclosures.map((line, index) => <li key={index}>{line}</li>)}
      </ul> : null}
    </Card>
  );
}

function inrDefault(config: ResearchConfig, key: string): string {
  const value = Number(config.defaults?.[key]);
  return Number.isFinite(value)
    ? new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(value)
    : 'Unavailable';
}
