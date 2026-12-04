import { useRef, useState, type FormEvent } from 'react';
import { Button } from './components/Button';
import { Card } from './components/Card';
import { FieldGroup } from './components/FieldGroup';
import { InputField } from './components/InputField';
import { Select } from './components/Select';
import { TimeField } from './components/TimeField';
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

export function PaperSessionSetup() {
  const nextRow = useRef(2);
  const [rows, setRows] = useState([1]);
  const [error, setError] = useState('');
  const [exported, setExported] = useState('');

  function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    setExported('');
    const data = new FormData(event.currentTarget);
    const field = (name: string) => String(data.get(name) ?? '').trim();
    const date = field('session_date');
    const times = timeFields.map(([key]) => field(key));
    if (!times.every((time, index) => index === 0 || time > times[index - 1])) {
      setError('Session open, entry cutoff, scheduled exit, and close must be in that order.');
      return;
    }

    const rules = new Map<string, { buy_limit: number; stop: number; target: number }>();
    for (const [index, row] of rows.entries()) {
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
      data_label: field('data_label'),
      sessions: { [date]: Object.fromEntries(timeFields.map(([key]) => [key, field(key)])) },
      rules: Object.fromEntries(rules),
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2) + '\n'], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `paper-session-${date}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setExported(link.download);
  }

  return (
    <Card title="Paper Session Setup">
      <p>Configure one Indian market session. Downloading settings leaves the session ready to start from the terminal.</p>
      <form onSubmit={download}>
        <FieldGroup title="Session in India time">
          <div className="setup-grid">
            <InputField label="Session date" name="session_date" type="date" required />
            <label>Quote source<Select name="data_label" defaultValue="external">
              <option value="external">External quotes</option>
              <option value="synthetic">Synthetic test</option>
            </Select></label>
            {timeFields.map(([key, label]) => (
              <TimeField key={key} label={label} name={key} defaultValue={session[key]} />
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
                step={whole ? 1 : 0.01} defaultValue={template[key]} />;
            })}
          </div>
        </FieldGroup>
        <FieldGroup title="Watchlist prices in INR">
          {rows.map((row, index) => (
            <div className="setup-grid setup-row" key={row}>
              <InputField label={`Stock ${index + 1} symbol`} name={`symbol-${row}`} maxLength={40} required />
              {priceFields.map(([key, label]) => (
                <InputField key={key} label={label} name={`${key}-${row}`} type="number" required
                  min="0.01" max="1000000000" step="0.01" />
              ))}
              <Button type="button" disabled={rows.length === 1}
                onClick={() => setRows(rows.filter(id => id !== row))}>Remove stock {index + 1}</Button>
            </div>
          ))}
          <Button type="button" disabled={rows.length >= 100}
            onClick={() => setRows([...rows, nextRow.current++])}>Add stock</Button>
        </FieldGroup>
        {error && <p role="alert">{error}</p>}
        <Button type="submit">Download paper config</Button>
        {exported && <p role="status">Downloaded {exported}</p>}
      </form>
    </Card>
  );
}
