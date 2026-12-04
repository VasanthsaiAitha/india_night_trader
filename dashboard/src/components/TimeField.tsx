import { useId, useState } from 'react';
import { Button } from './Button';
import './TimeField.css';

const twoDigits = (value: number) => String(value).padStart(2, '0');

function TimeNumber({ label, value, min, max, onChange }: {
  label: string; value: number; min: number; max: number; onChange: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label>
      {label}
      <input type="number" inputMode="numeric" min={min} max={max} step={1}
        value={draft ?? twoDigits(value)}
        onChange={event => {
          const input = event.currentTarget;
          setDraft(input.value);
          if (input.value !== '' && input.validity.valid) onChange(input.valueAsNumber);
        }}
        onBlur={() => setDraft(null)} />
    </label>
  );
}

export function TimeField({ label, name, defaultValue }: { label: string; name: string; defaultValue: string }) {
  const pickerId = useId();
  const [time, setTime] = useState(defaultValue);
  const [hours24, minute] = (time || defaultValue).split(':').map(Number);
  const hour = hours24 % 12 || 12;
  const period = hours24 >= 12 ? 'PM' : 'AM';

  function update(nextHour: number, nextMinute: number, nextPeriod: string) {
    const nextHours24 = nextHour % 12 + (nextPeriod === 'PM' ? 12 : 0);
    setTime(`${twoDigits(nextHours24)}:${twoDigits(nextMinute)}`);
  }

  return (
    <div className="ui-time-field">
      <label htmlFor={`${pickerId}-input`}>{label}</label>
      <div className="ui-time-control">
        <input id={`${pickerId}-input`} className="ui-input ui-time-input" type="time"
          name={name} value={time} required onChange={event => setTime(event.target.value)} />
        <Button className="ui-time-trigger" popoverTarget={pickerId} aria-haspopup="dialog"
          aria-label={`Open picker for ${label}`}>
          <span className="ui-time-clock" aria-hidden="true" />
        </Button>
      </div>
      <div id={pickerId} className="ui-time-picker" popover="auto" role="dialog" aria-label={`Choose ${label}`}>
        <div className="ui-time-editor">
          <TimeNumber label="Hour" value={hour} min={1} max={12} onChange={value => update(value, minute, period)} />
          <span className="ui-time-colon" aria-hidden="true">:</span>
          <TimeNumber label="Minute" value={minute} min={0} max={59} onChange={value => update(hour, value, period)} />
          <div className="ui-time-period" role="group" aria-label="AM or PM">
            {['AM', 'PM'].map(value => (
              <Button key={value} aria-pressed={value === period} onClick={() => update(hour, minute, value)}>
                {value}
              </Button>
            ))}
          </div>
        </div>
        <Button className="ui-time-done" popoverTarget={pickerId} popoverTargetAction="hide">Done</Button>
      </div>
    </div>
  );
}
