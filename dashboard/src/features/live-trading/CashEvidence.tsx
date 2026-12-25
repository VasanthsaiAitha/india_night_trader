import { useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { FieldGroup } from '../../components/FieldGroup';
import { InputField } from '../../components/InputField';

const descriptions = {
  unavailable: 'Refresh broker funds to compare the amounts.',
  awaiting_evidence: 'Enter the withdrawable balance shown in Kotak Neo.',
  awaiting_ledger: 'Add the dated cash-ledger closing balance to complete the comparison.',
  ledger_outdated: 'The ledger predates today in India. Check newer debits, holds and settlements.',
  review_difference: 'Review the difference against the ledger and any newer debits or holds.',
  amounts_match: 'The reported amounts match the broker comparison. Real buys still require cash supported by Limits.',
} as const;

export type Reconciliation = {
  status: keyof typeof descriptions;
  reported_at?: string | null;
  withdrawable?: string | null;
  ledger_as_of?: string | null;
  ledger_balance?: string | null;
  net_difference?: string | null;
  ledger_difference?: string | null;
};

export function CashEvidence({comparison, disabled, onSave}: {
  comparison?: Reconciliation;
  disabled: boolean;
  onSave: (body: Record<string, string>) => void;
}) {
  const [validation, setValidation] = useState('');
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const withdrawable = String(data.get('withdrawable') ?? '');
    const ledger_balance = String(data.get('ledger_balance') ?? '');
    const ledger_as_of = String(data.get('ledger_as_of') ?? '');
    if (Boolean(ledger_balance) !== Boolean(ledger_as_of)) {
      setValidation('Enter both the ledger closing balance and its statement date.');
      return;
    }
    setValidation('');
    onSave(ledger_balance ? { withdrawable, ledger_balance, ledger_as_of } : { withdrawable });
  };
  return <FieldGroup title="Compare Neo and cash ledger">
    <p>{descriptions[comparison?.status ?? 'awaiting_evidence']}</p>
    {comparison?.withdrawable != null && <dl>
      <div><dt>Operator-reported withdrawable</dt><dd>₹{comparison.withdrawable}</dd></div>
      {comparison.reported_at && <div><dt>Recorded</dt><dd><time dateTime={comparison.reported_at}>
        {new Date(comparison.reported_at).toLocaleString()}</time></dd></div>}
      {comparison.ledger_balance != null && <div><dt>Reported ledger close ({comparison.ledger_as_of})</dt><dd>₹{comparison.ledger_balance}</dd></div>}
      {comparison.net_difference != null && <div><dt>Net minus withdrawable</dt><dd>₹{comparison.net_difference}</dd></div>}
      {comparison.ledger_difference != null && <div><dt>Ledger minus withdrawable</dt><dd>₹{comparison.ledger_difference}</dd></div>}
    </dl>}
    <form onSubmit={submit} onChange={() => setValidation('')}>
      <div className="setup-grid">
        <InputField name="withdrawable" type="number" min="0" step="0.01" required disabled={disabled}
          label="Withdrawable balance from Neo (₹)" />
        <InputField name="ledger_balance" type="number" step="0.01" disabled={disabled}
          label="Ledger closing balance (₹, optional)" />
        <InputField name="ledger_as_of" type="date" disabled={disabled} label="Ledger statement date" />
      </div>
      <p>Enter a negative ledger balance for a debit. Recording these figures updates the comparison only.</p>
      <Button type="submit" disabled={disabled}>Record cash observation</Button>
      {validation && <p role="alert">{validation}</p>}
    </form>
  </FieldGroup>;
}
