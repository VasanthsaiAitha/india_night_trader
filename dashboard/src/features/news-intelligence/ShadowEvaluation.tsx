import { useState } from 'react';

type Metrics = { executed: number; net_paise: number };
type Comparison = { baseline: Metrics; shadow: Metrics; skipped: number };
type Entry = { entry_at: string; symbol: string; news: string; skipped: boolean;
  headlines: { event_id: string; title: string; sentiment: string; category: string }[] };
type Report = { cumulative: Comparison; daily: Record<string, Comparison>; entries: Entry[]; method: string };

export function ShadowEvaluation() {
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState(false);
  async function load(file: File) {
    try {
      const value = JSON.parse(await file.text()) as Report;
      if (!value.daily || !Array.isArray(value.entries) || !value.cumulative?.shadow
          || !value.cumulative.baseline) throw Error('Invalid report');
      setReport(value);
      setError(false);
    } catch {
      setReport(undefined);
      setError(true);
    }
  }
  const data = report ? [...Object.entries(report.daily), ['Cumulative', report.cumulative] as const] : [];
  const scale = Math.max(1, ...data.flatMap(([, r]) => [Math.abs(r.baseline.net_paise), Math.abs(r.shadow.net_paise)]));
  return <section aria-label="News Shadow Evaluation">
    <h2>News Shadow Evaluation</h2>
    <label>Open local evaluation report <input type="file" accept=".json,application/json"
      onChange={event => { if (event.target.files?.[0]) void load(event.target.files[0]); }} /></label>
    {error && <p role="alert">Could not read the evaluation report.</p>}
    {report && <><p>{report.method}</p><p>See Provider health on this page for the latest refresh status.</p>
      <table><caption>Net PAPER P&L comparison (INR)</caption>
        <thead><tr><th>Session</th><th>Baseline</th><th>Shadow</th><th>Skipped</th></tr></thead>
        <tbody>{data.map(([day, value]) => <tr key={day}><th>{day}</th>
          {[value.baseline, value.shadow].map((book, index) => <td key={index}>
            <meter min={-scale} max={scale} value={book.net_paise} aria-label={index ? 'Shadow net P&L' : 'Baseline net P&L'} />
            {(book.net_paise / 100).toFixed(2)} ({book.executed} trades)
          </td>)}<td>{value.skipped}</td></tr>)}</tbody>
      </table>
      <details><summary>Entry decisions and headlines</summary><ul>{report.entries.map((entry, index) =>
        <li key={index}>{entry.entry_at} · {entry.symbol} · {entry.skipped ? 'Hypothetically skipped' : 'Retained'} · {entry.news}
          <ul>{entry.headlines.map(h => <li key={h.event_id}>{h.title} · {h.sentiment} · {h.category}</li>)}</ul>
        </li>)}</ul></details></>}
  </section>;
}
