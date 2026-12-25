import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { FieldGroup } from '../../components/FieldGroup';
import { InputField } from '../../components/InputField';
import { Select } from '../../components/Select';
import { TimeField } from '../../components/TimeField';
import { PaperSessionControls } from './PaperSessionControls';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { Discovery, fresh, type Scan } from './Discovery';
import template from '../../../../config.example.json';

const riskFields = [
  ['starting_cash_inr', 'Starting paper balance (₹)'],
  ['max_position_inr', 'Maximum position size (₹)'],
  ['risk_per_entry_inr', 'Risk per entry (₹)'],
  ['daily_loss_inr', 'Daily loss limit (₹)'],
  ['max_entries_per_day', 'Maximum entries per day'],
] as const;

const timeFields = [
  ['open', 'Session opens'],
  ['entries_until', 'Last entry time'],
  ['exit_after', 'Scheduled exit'],
  ['close', 'Session closes'],
] as const;

const priceFields = [
  ['buy_limit', 'Buy limit'],
  ['stop', 'Stop'],
  ['target', 'Target'],
] as const;

const strategies = [
  ['opening_range', 'Opening range (ORB)'],
  ['momentum', 'Momentum (EMA/RSI)'],
  ['vwap', 'VWAP reversion'],
] as const;

const independentPortfolioFields = [
  ['starting_capital_inr', 'starting capital (INR)', 100000],
  ['max_position_inr', 'max position (INR)', 25000],
  ['risk_per_entry_inr', 'risk per entry (INR)', 1000],
  ['daily_loss_inr', 'daily loss limit (INR)', 2000],
  ['max_entries_per_day', 'max entries per day', 5],
  ['max_concurrent_positions', 'max concurrent positions', 2],
] as const;

const session = Object.values(template.sessions)[0];
type Rule = Record<(typeof priceFields)[number][0], number>;
type SavedStrategy = {
  enabled?: boolean;
  strategies?: string[];
  max_concurrent_positions?: number;
  signal_mode?: 'historical' | 'live';
  live_symbols?: string[];
  evaluation_mode?: 'shared' | 'independent';
  portfolios?: Record<string, Record<string, number>>;
};
type Saved = Omit<typeof template, 'rules' | 'sessions'> & {
  rules: Record<string, Rule>;
  sessions: Record<string, typeof session>;
  strategy?: SavedStrategy;
};
type Selection = 'manual' | 'automatic' | 'strategy';

export function PaperSessionSetup({ showControls = true }: { showControls?: boolean }) {
  const [selection, setSelection] = useState<Selection>('manual');
  const automatic = selection === 'automatic';
  const strategyMode = selection === 'strategy';
  const [scan, setScan] = useState<Scan>();
  const [cap, setCap] = useState(1000000);
  const [budget, setBudget] = useState(0);
  const nextRow = useRef(2);
  const [rows, setRows] = useState([1]);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saved, setSaved] = useState<Saved>();
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const [evaluationMode, setEvaluationMode] = useState<'shared' | 'independent'>('shared');

  useEffect(() => {
    const lifetime = new AbortController();
    void fetch('/api/dashboard/paper', { headers: dashboardHeaders, signal: lifetime.signal })
      .then(response => response.ok ? response.json() : null)
      .then(result => {
        if (!result?.config || lifetime.signal.aborted) return;
        const config: Saved = result.config;
        const rowCount = Object.keys(config.rules).length;
        setSaved(config);
        if (config.strategy?.enabled) setSelection('strategy');
        if (config.strategy?.evaluation_mode === 'independent') setEvaluationMode('independent');
        setRows(Array.from({ length: rowCount }, (_, index) => index + 1));
        nextRow.current = rowCount + 1;
      })
      .catch(() => {});
    return () => lifetime.abort();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    setMessage('');
    const intent = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
    const download = intent === 'download';
    const startAfterSave = intent === 'start';
    const data = new FormData(event.currentTarget);
    const field = (name: string) => String(data.get(name) ?? '').trim();
    const date = field('session_date');
    const times = timeFields.map(([key]) => field(key));
    if (!times.every((time, index) => index === 0 || time > times[index - 1])) {
      setError('Session open, entry cutoff, scheduled exit, and close must be in that order.');
      return;
    }

    const rules = new Map<string, { buy_limit: number; stop: number; target: number }>();
    if (strategyMode) {
      if (!data.getAll('strategy').length) {
        setError('Select at least one strategy for the automated session.');
        return;
      }
    } else if (automatic) {
      const effective = Math.min(Number(field('starting_cash_inr')),Number(field('max_position_inr')));
      const today = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kolkata'}).format();
      if (date !== today || scan?.budget !== effective || scan.cap !== cap || !fresh(scan).length) {
        setError('No trade. Use today in India and wait for a fresh eligible candidate.');
        return;
      }
      for (const c of fresh(scan).slice(0,3)) rules.set(c.symbol,c.rule);
      if (!rules.size) return;
    } else for (const [index, row] of rows.entries()) {
      const symbol = field(`symbol-${row}`).toUpperCase();
      if (!symbol || rules.has(symbol)) {
        setError(`Enter a unique stock symbol for row ${index + 1}.`);
        return;
      }
      const prices = Object.fromEntries(priceFields.map(([key]) => [key, Number(field(`${key}-${row}`))]));
      const { buy_limit, stop, target } = prices;
      if (!(0 < stop && stop < buy_limit && buy_limit < target)) {
        setError(`For ${symbol}, the stop must be below the buy limit, and the target must be above it.`);
        return;
      }
      rules.set(symbol, { buy_limit, stop, target });
    }

    let strategy: SavedStrategy | undefined;
    if (strategyMode) {
      const picked = data.getAll('strategy').map(String);
      const maxConcurrent = Number(field('max_concurrent_positions'));
      if (!Number.isInteger(maxConcurrent) || maxConcurrent < 1 || maxConcurrent > 100) {
        setError('Max concurrent positions must be an integer between 1 and 100.');
        return;
      }
      const signalMode = field('signal_mode') === 'live' ? 'live' : 'historical';
      const liveSymbols = signalMode === 'live'
        ? field('live_symbols').split(/[\s,]+/).map(symbol => symbol.trim().toUpperCase()).filter(Boolean)
        : [];
      if (liveSymbols.length > 20) {
        setError('Live watchlist supports at most 20 NSE EQ symbols.');
        return;
      }
      let portfolios: Record<string, Record<string, number>> | undefined;
      if (evaluationMode === 'independent') {
        portfolios = {};
        for (const [name] of strategies) {
          if (!picked.includes(name)) continue;
          const row: Record<string, number> = {};
          for (const [key, label, fallback] of independentPortfolioFields) {
            const raw = field(`portfolio-${name}-${key}`);
            const value = raw === '' ? fallback : Number(raw);
            const whole = key === 'max_entries_per_day' || key === 'max_concurrent_positions';
            if (whole ? (!Number.isInteger(value) || value < 1 || value > 100) : (!(value > 0) || !Number.isFinite(value))) {
              setError(`${name}: ${label} is invalid for an independent PAPER portfolio.`);
              return;
            }
            row[key] = value;
          }
          portfolios[name] = row;
        }
      }
      strategy = {
        enabled: true,
        strategies: picked,
        max_concurrent_positions: maxConcurrent,
        ...(signalMode === 'live' ? { signal_mode: signalMode } : {}),
        ...(liveSymbols.length ? { live_symbols: liveSymbols } : {}),
        ...(evaluationMode === 'independent'
          ? { evaluation_mode: 'independent' as const, portfolios: portfolios ?? {} }
          : {}),
      };
    }

    const config = {
      ...template,
      ...Object.fromEntries(riskFields.map(([key]) => [key, Number(field(key))])),
      data_label: automatic ? 'external' : field('data_label'),
      sessions: { [date]: Object.fromEntries(timeFields.map(([key]) => [key, field(key)])) },
      rules: Object.fromEntries(rules),
      ...(strategy ? { strategy } : {}),
    };
    if (!download) {
      setSaving(true);
      try {
        const response = await fetch('/api/dashboard/paper', {
          method: 'POST', headers: dashboardHeaders, body: JSON.stringify(config),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Could not save paper session.');
        if (startAfterSave) {
          const started = await fetch('/api/session/start', {
            method: 'POST', headers: { 'X-Paper-Control': '1' },
          });
          const startedResult = await started.json();
          if (!started.ok) throw new Error(startedResult.detail || 'Could not start paper session.');
          setMessage('Automated paper session started.');
        } else {
          setMessage('Paper session settings saved.');
        }
        setRevision(previous => previous + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : 'Could not save paper session.');
      } finally {
        setSaving(false);
      }
      return;
    }
    const url = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2) + '\n'], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `paper-session-${date}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setMessage('Downloaded ' + link.download);
  }

  const savedSession = Object.entries(saved?.sessions ?? {})[0];
  const savedRules = Object.entries(saved?.rules ?? {});
  const savedStrategy = saved?.strategy;
  return (
    <>
    <Card title="Paper Session Setup">
      <p>Save your paper budget and watchlist, then start below. Signed-in Kotak quotes are used for historical/manual external mode; live strategy validation uses the read-only consumer-key market-data client.</p>
      <form key={savedSession?.[0] ?? 'new'} onSubmit={submit} onChange={e=>{
        const data = new FormData(e.currentTarget);
        setBudget(Math.min(Number(data.get('starting_cash_inr')),Number(data.get('max_position_inr'))));
      }}>
        <FieldGroup title="Session in India time">
          <div className="setup-grid">
            <InputField label="Session date" name="session_date" type="date" required
              defaultValue={savedSession?.[0] ?? new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Kolkata' }).format()} />
            {automatic ? <p>External quotes · PAPER</p> : strategyMode ? (
              <label>Quote source<Select name="data_label" defaultValue={saved?.data_label ?? 'external'}>
                <option value="external">External quotes</option>
                <option value="synthetic">Synthetic test</option>
              </Select></label>
            ) : <label>Quote source<Select name="data_label" defaultValue={saved?.data_label ?? 'synthetic'}>
              <option value="external">External quotes</option>
              <option value="synthetic">Synthetic test</option>
            </Select></label>}
            {timeFields.map(([key, label]) => (
              <TimeField key={key} label={label} name={key} defaultValue={savedSession?.[1][key] ?? session[key]} />
            ))}
          </div>
        </FieldGroup>
        <FieldGroup title="Paper risk limits">
          <p>These starting values come from the demo config. Edit them for your paper session.</p>
          <div className="setup-grid">
            {riskFields.map(([key, label]) => {
              const whole = key === 'max_entries_per_day';
              return <InputField key={key} label={label} name={key} type="number" required
                min={whole ? 1 : 0.01} max={whole ? Number.MAX_SAFE_INTEGER : 1_000_000_000}
                step={whole ? 1 : 0.01} defaultValue={saved?.[key] ?? template[key]} />;
            })}
          </div>
        </FieldGroup>
        <label>Stock selection<Select value={selection} onChange={e=>{setScan(undefined);setSelection(e.target.value as Selection);}}>
          <option value="manual">Manual</option>
          <option value="automatic">Automatic</option>
          <option value="strategy">Strategy automation</option>
        </Select></label>
        {strategyMode && <FieldGroup title="Automated strategy session">
          <p>Historical mode (default) ranks NSE stocks from point-in-time cached history and evaluates strategies on complete cached minute sessions. Live mode is explicit prospective PAPER validation on today's read-only 1-minute bars and quotes without writing historical cache rows or using the research holdout. Stale, missing, or incomplete data is rejected with reasons recorded in the session report. No real orders are submitted.</p>
          <div className="setup-grid">
            {strategies.map(([name, label]) => (
              <label key={name}>
                <span>{label}</span>
                <input type="checkbox" name="strategy" value={name}
                  defaultChecked={savedStrategy?.strategies?.includes(name) ?? true} />
              </label>
            ))}
            <InputField label="Max concurrent positions" name="max_concurrent_positions" type="number"
              required min={1} max={100} step={1}
              defaultValue={savedStrategy?.max_concurrent_positions ?? 1} />
            <label>Signal mode<Select name="signal_mode" defaultValue={savedStrategy?.signal_mode ?? 'historical'}>
              <option value="historical">Historical cached sessions</option>
              <option value="live">Prospective live read-only data</option>
            </Select></label>
            <label>Evaluation mode<Select name="evaluation_mode" value={evaluationMode}
              onChange={event => setEvaluationMode(event.target.value === 'independent' ? 'independent' : 'shared')}>
              <option value="shared">Shared PAPER account (default)</option>
              <option value="independent">Independent PAPER portfolio per strategy</option>
            </Select></label>
            <InputField label="Live watchlist symbols (optional, max 20, NSE EQ)" name="live_symbols"
              maxLength={500}
              defaultValue={(savedStrategy?.live_symbols ?? []).join(', ')} />
          </div>
          {evaluationMode === 'independent' && <FieldGroup title="Independent PAPER portfolio limits">
            <p>Each selected strategy receives its own isolated simulated cash, positions, risk limits, entry counters and drawdown. Virtual accounts are never pooled. Default experiments use INR 100000 capital, INR 25000 max position, INR 1000 risk per entry, INR 2000 daily loss, 5 entries per day and 2 concurrent positions.</p>
            {strategies.filter(([name]) => (savedStrategy?.strategies?.length ? savedStrategy.strategies.includes(name) : true)).map(([name, label]) => (
              <div key={name} className="setup-grid">
                {independentPortfolioFields.map(([key, fieldLabel, fallback]) => (
                  <InputField key={key}
                    label={`${label} ${fieldLabel}`}
                    name={`portfolio-${name}-${key}`}
                    type="number" required
                    min={key === 'max_entries_per_day' || key === 'max_concurrent_positions' ? 1 : 0.01}
                    max={key === 'max_entries_per_day' || key === 'max_concurrent_positions' ? 100 : 1000000000}
                    step={key === 'max_entries_per_day' || key === 'max_concurrent_positions' ? 1 : 0.01}
                    defaultValue={savedStrategy?.portfolios?.[name]?.[key] ?? fallback} />
                ))}
              </div>
            ))}
          </FieldGroup>}
          <p>Default historical mode uses complete cached minute sessions from the latest completed NSE date before today (and before the research holdout). Live mode evaluates only today's consumer-key read-only Kotak minute bars and quotes for the optional watchlist (or current-master ranking when empty), recurring within the session. Live PAPER entries and exits use fresh validated quotes, budget and risk limits, stop/target, and the mandatory 15:05 IST MIS cutoff. Entry/exit are marked live-verified only after actually observed simulated fills.</p>
        </FieldGroup>}
        {automatic ? <Discovery budget={budget} cap={cap} setCap={setCap} scan={scan} update={setScan}/> : strategyMode ? null : <FieldGroup title="Watchlist prices in INR">
          {rows.map((row, index) => (
            <div className="setup-grid setup-row" key={row}>
              <InputField label={`Stock ${index + 1} symbol`} name={`symbol-${row}`} maxLength={40} required
                defaultValue={savedRules[index]?.[0]} />
              {priceFields.map(([key, label]) => (
                <InputField key={key} label={label} name={`${key}-${row}`} type="number" required
                  min="0.01" max="1000000000" step="0.01" defaultValue={savedRules[index]?.[1][key]} />
              ))}
              <Button type="button" disabled={rows.length === 1}
                onClick={() => setRows(rows.filter(id => id !== row))}>Remove stock {index + 1}</Button>
            </div>
          ))}
          <Button type="button" disabled={rows.length >= 100}
            onClick={() => setRows([...rows, nextRow.current++])}>Add stock</Button>
        </FieldGroup>}
        {error && <p role="alert">{error}</p>}
        <div className="session-actions">
          <Button type="submit" disabled={saving}>Save paper session</Button>
          {strategyMode && <Button type="submit" value="start" disabled={saving}>
            Start automated strategy session
          </Button>}
          <Button type="submit" value="download" disabled={saving}>Download paper config</Button>
        </div>
        {message && <p role="status">{message}</p>}
      </form>
    </Card>
    {showControls && <PaperSessionControls key={revision} />}
    </>
  );
}
