import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { FieldGroup } from './components/FieldGroup';
import { InputField } from './components/InputField';
import { Select } from './components/Select';
import { TimeField } from './components/TimeField';
import { PaperSessionControls } from './PaperSessionControls';
import { dashboardHeaders } from './KotakSessionPanel';
import { Discovery, fresh, type Scan } from './Discovery';
import template from '../../config.example.json';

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

const session = Object.values(template.sessions)[0];
type Rule = Record<(typeof priceFields)[number][0], number>;
type Saved = Omit<typeof template, 'rules' | 'sessions'> & {
  rules: Record<string, Rule>;
  sessions: Record<string, typeof session>;
};

export function PaperSessionSetup({ showControls = true }: { showControls?: boolean }) {
  const [automatic,setAutomatic] = useState(false);
  const [scan,setScan] = useState<Scan>();
  const [cap,setCap] = useState(1000000);
  const [budget,setBudget] = useState(0);
  const nextRow = useRef(2);
  const [rows, setRows] = useState([1]);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saved, setSaved] = useState<Saved>();
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const lifetime = new AbortController();
    void fetch('/api/dashboard/paper', { headers: dashboardHeaders, signal: lifetime.signal })
      .then(response => response.ok ? response.json() : null)
      .then(result => {
        if (!result?.config || lifetime.signal.aborted) return;
        const config: Saved = result.config;
        const rowCount = Object.keys(config.rules).length;
        setSaved(config);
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
    const download = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'download';
    const data = new FormData(event.currentTarget);
    const field = (name: string) => String(data.get(name) ?? '').trim();
    const date = field('session_date');
    const times = timeFields.map(([key]) => field(key));
    if (!times.every((time, index) => index === 0 || time > times[index - 1])) {
      setError('Session open, entry cutoff, scheduled exit, and close must be in that order.');
      return;
    }

    const rules = new Map<string, { buy_limit: number; stop: number; target: number }>();
    if (automatic) {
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

    const config = {
      ...template,
      ...Object.fromEntries(riskFields.map(([key]) => [key, Number(field(key))])),
      data_label: automatic ? 'external' : field('data_label'),
      sessions: { [date]: Object.fromEntries(timeFields.map(([key]) => [key, field(key)])) },
      rules: Object.fromEntries(rules),
    };
    if (!download) {
      setSaving(true);
      try {
        const response = await fetch('/api/dashboard/paper', {
          method: 'POST', headers: dashboardHeaders, body: JSON.stringify(config),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Could not save paper session.');
        setRevision(previous => previous + 1);
        setMessage('Paper session settings saved.');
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
  return (
    <>
    <Card title="Paper Session Setup">
      <p>Save your paper budget and watchlist, then start below. External quotes require a Kotak sign-in.</p>
      <form key={savedSession?.[0] ?? 'new'} onSubmit={submit} onChange={e=>{
        const data = new FormData(e.currentTarget);
        setBudget(Math.min(Number(data.get('starting_cash_inr')),Number(data.get('max_position_inr'))));
      }}>
        <FieldGroup title="Session in India time">
          <div className="setup-grid">
            <InputField label="Session date" name="session_date" type="date" required
              defaultValue={savedSession?.[0] ?? new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Kolkata' }).format()} />
            {automatic ? <p>External quotes · PAPER</p> : <label>Quote source<Select name="data_label" defaultValue={saved?.data_label ?? 'synthetic'}>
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
        <label>Stock selection<Select value={automatic?'automatic':'manual'} onChange={e=>{setScan(undefined);setAutomatic(e.target.value==='automatic');}}>
          <option value="manual">Manual</option><option value="automatic">Automatic</option>
        </Select></label>
        {automatic ? <Discovery budget={budget} cap={cap} setCap={setCap} scan={scan} update={setScan}/> : <FieldGroup title="Watchlist prices in INR">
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
        <Button type="submit" disabled={saving}>Save paper session</Button>
        <Button type="submit" value="download" disabled={saving}>Download paper config</Button>
        {message && <p role="status">{message}</p>}
      </form>
    </Card>
    {showControls && <PaperSessionControls key={revision} />}
    </>
  );
}
