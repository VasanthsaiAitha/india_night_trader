import { useEffect, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { Metric } from '../../components/Metric';
import { NewYorkTime } from '../../components/NewYorkTime';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import type {
  ExportRecord, ExportResult, ExportsResponse, SessionDetail, SessionSummary,
} from './types';
import { STRATEGY_LABELS } from './types';
import { inr, pnlClass, signedInr, text } from './format';

const classificationLabels: Record<string, string> = {
  synthetic_paper: 'Synthetic PAPER',
  live_paper: 'Live PAPER',
  historical_cache_paper: 'Historical cache PAPER',
  historical_replay: 'Historical replay',
};

function TimeText({ value }: { value?: string | null }) {
  if (!value) return <>Unavailable</>;
  return Number.isFinite(Date.parse(value)) ? <NewYorkTime value={value} /> : <>{value}</>;
}

function downloadFormats(record: ExportRecord): string[] {
  const formats = record.formats?.split(',').map(item => item.trim()).filter(Boolean);
  return formats?.length ? formats : ['json', 'csv', 'html'];
}

export function SessionExplorer({
  sessions, sessionsError, selectedSessionId, onSelectSession, onRefresh, refreshToken = 0,
}: {
  sessions: SessionSummary[];
  sessionsError?: string;
  selectedSessionId: string;
  onSelectSession: (sessionId: string) => void;
  onRefresh?: () => void;
  refreshToken?: number;
}) {
  const effectiveSessionId = selectedSessionId || sessions[0]?.session_id || '';
  const [detail, setDetail] = useState<SessionDetail>();
  const [detailError, setDetailError] = useState('');
  const [exports, setExports] = useState<ExportRecord[]>([]);
  const [exportError, setExportError] = useState('');
  const [exportMessage, setExportMessage] = useState('');
  const [downloadMessage, setDownloadMessage] = useState('');
  const [exporting, setExporting] = useState(false);
  const [exportVersion, setExportVersion] = useState(0);
  const selectedDetail = detail?.session_id === effectiveSessionId ? detail : undefined;

  useEffect(() => {
    if (!effectiveSessionId) {
      setDetail(undefined);
      setExports([]);
      setDetailError('');
      setExportError('');
      return;
    }
    const lifetime = new AbortController();
    const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]);
    const reportsPromise = fetch(
      `/api/strategy-research/reports?session_id=${encodeURIComponent(effectiveSessionId)}`,
      { headers: dashboardHeaders, cache: 'no-store', signal },
    ).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      return body as ExportsResponse;
    });
    void Promise.all([
      fetch(`/api/strategy-research/sessions/${encodeURIComponent(effectiveSessionId)}`, {
        headers: dashboardHeaders, cache: 'no-store', signal,
      }).then(async response => {
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
        return body as SessionDetail;
      }),
      reportsPromise,
    ]).then(([sessionDetail, exportsBody]) => {
      if (!lifetime.signal.aborted) {
        setDetail(sessionDetail);
        setExports(exportsBody.exports ?? []);
        setDetailError('');
        setExportError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setDetailError(cause instanceof Error ? cause.message : 'Could not load session detail.');
        setExports([]);
      }
    });
    return () => lifetime.abort();
  }, [effectiveSessionId, refreshToken, exportVersion]);

  async function exportReport() {
    if (!effectiveSessionId) return;
    setExporting(true);
    setExportMessage('');
    setExportError('');
    try {
      const response = await fetch('/api/strategy-research/reports/export', {
        method: 'POST',
        headers: dashboardHeaders,
        body: JSON.stringify({ session_id: effectiveSessionId, include_report: false }),
        signal: AbortSignal.timeout(15000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      const result = body as ExportResult;
      setExportMessage(
        `Morning report exported with ${result.export.sections} documented sections in JSON, CSV and HTML. Prior exports were preserved.`,
      );
      setExportVersion(previous => previous + 1);
      onRefresh?.();
    } catch (cause) {
      setExportError(cause instanceof Error ? cause.message : 'Could not export the morning report.');
    } finally {
      setExporting(false);
    }
  }

  async function downloadExport(record: ExportRecord, format: string) {
    setDownloadMessage('');
    try {
      const response = await fetch(
        `/api/strategy-research/reports/${encodeURIComponent(record.export_id)}/download/${format}`,
        { headers: dashboardHeaders, cache: 'no-store', signal: AbortSignal.timeout(15000) },
      );
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `strategy-research-${record.session_id}-${record.export_id}.${format}`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setDownloadMessage(`Downloaded ${format.toUpperCase()} morning report export ${record.export_id}.`);
    } catch (cause) {
      setExportError(cause instanceof Error ? cause.message : 'Could not download the report export.');
    }
  }

  return (
    <>
      <Card title="Historical session explorer">
        <p>
          Persisted PAPER research sessions with provenance and completion status. Synthetic test runs,
          historical cache runs and prospective live PAPER validation are distinguished; incomplete
          sessions are never presented as complete evidence.
        </p>
        {sessionsError && <p role="alert">{sessionsError}</p>}
        {sessions.length ? (
          <div className="research-table-scroll">
            <DataTable columns={[
              'Session', 'Recorded', 'Classification', 'Execution date', 'Signal date',
              'Modes', 'Completion', 'Strategies', 'Outcome', 'Select',
            ]}>
              {sessions.map(session => (
                <tr key={session.session_id}
                  className={session.session_id === effectiveSessionId ? 'research-selected-row' : undefined}>
                  <td><code>{session.session_id}</code></td>
                  <td><TimeText value={session.recorded_at} /></td>
                  <td>
                    {classificationLabels[session.classification] ?? session.classification}
                    <span className="research-badge">
                      {session.is_synthetic ? 'synthetic' : session.is_live_paper ? 'live PAPER' : session.data_label ?? 'cache'}
                    </span>
                  </td>
                  <td>{session.session_date ?? 'Unavailable'}</td>
                  <td>{session.signal_date ?? 'Unavailable'}</td>
                  <td>{session.evaluation_mode ?? 'Unavailable'} / {session.signal_mode ?? 'Unavailable'}</td>
                  <td className={session.completion_status === 'complete' ? 'pnl-profit' : 'research-warning'}>
                    {session.completion_status}
                    {session.is_incomplete ? ' (incomplete)' : ''}
                  </td>
                  <td>{session.strategies?.length ? session.strategies.join(', ') : 'none'}</td>
                  <td>{session.outcome_status ?? 'Unavailable'}</td>
                  <td>
                    <Button type="button" aria-pressed={session.session_id === effectiveSessionId}
                      onClick={() => { onSelectSession(session.session_id); setExportMessage(''); }}>
                      View session
                    </Button>
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
        ) : <p>No research sessions have been persisted yet.</p>}
      </Card>

      {effectiveSessionId && (
        <Card title="Selected session detail and morning report">
          {detailError && <p role="alert">{detailError}</p>}
          {!selectedDetail && !detailError && <p role="status">Loading selected session…</p>}
          {selectedDetail && <>
            <p className="research-status-line">
              Session <code>{selectedDetail.session_id}</code> ·
              {' '}Classification: <strong>{classificationLabels[selectedDetail.classification] ?? selectedDetail.classification}</strong> ·
              {' '}Completion: <strong className={selectedDetail.completion_status === 'complete' ? 'pnl-profit' : 'research-warning'}>
                {selectedDetail.completion_status}
              </strong>
              {selectedDetail.is_incomplete ? ' — incomplete session evidence' : ''}
            </p>
            <p className="research-muted">
              Evaluation mode: {selectedDetail.evaluation_mode ?? 'Unavailable'} ·
              Signal mode: {selectedDetail.signal_mode ?? 'Unavailable'} ·
              Data label: {selectedDetail.data_label ?? 'Unavailable'} ·
              Outcome: {selectedDetail.outcome_status ?? 'Unavailable'} — {selectedDetail.outcome_detail ?? ''}
            </p>
            <p className="research-muted">
              Provenance source: {selectedDetail.source} ·
              Report SHA-256: <code>{selectedDetail.report_sha256}</code> ·
              First recorded: <TimeText value={selectedDetail.first_recorded_at} /> ·
              Last recorded: <TimeText value={selectedDetail.recorded_at} />
            </p>
            {(selectedDetail.portfolios?.length ?? 0) > 0 && (
              <DataTable columns={[
                'Portfolio', 'Starting capital', 'Cash', 'Equity', 'Realized P&L',
                'Unrealized P&L', 'Charges', 'Closed trades', 'Open positions',
              ]}>
                {selectedDetail.portfolios?.map(portfolio => (
                  <tr key={portfolio.strategy}>
                    <td><strong>{STRATEGY_LABELS[portfolio.strategy] ?? portfolio.strategy}</strong></td>
                    <td>{inr(portfolio.starting_capital_inr)}</td>
                    <td>{inr(portfolio.cash_inr)}</td>
                    <td>{inr(portfolio.equity_inr)}</td>
                    <td className={pnlClass(portfolio.realized_pnl_inr)}>{signedInr(portfolio.realized_pnl_inr)}</td>
                    <td className={pnlClass(portfolio.unrealized_pnl_inr)}>{signedInr(portfolio.unrealized_pnl_inr)}</td>
                    <td>{inr(portfolio.fees_paid_inr)}</td>
                    <td>{portfolio.closed_trades ?? portfolio.analytics?.total_trades ?? 0}</td>
                    <td>{portfolio.open_positions ?? 0}</td>
                  </tr>
                ))}
              </DataTable>
            )}
            {(selectedDetail.rejections_summary?.total ?? 0) > 0 && <p className="research-muted">
              Recorded rejections: {selectedDetail.rejections_summary?.total} ·
              {' '}by category: {Object.entries(selectedDetail.rejections_summary?.by_category ?? {})
                .map(([category, count]) => `${category} (${count})`).join(', ') || 'none'}
            </p>}

            <h3>Morning report exports (15 sections)</h3>
            <p>
              Exports are immutable: each run creates new JSON, CSV and HTML files and a new journal
              export record. Estimated charges are explicitly marked; no investment advice is included.
            </p>
            <div className="research-actions">
              <Button type="button" onClick={() => void exportReport()} disabled={exporting}>
                {exporting ? 'Exporting…' : 'Export 15-section morning report'}
              </Button>
            </div>
            {exportMessage && <p role="status">{exportMessage}</p>}
            {exportError && <p role="alert">{exportError}</p>}
            {downloadMessage && <p role="status">{downloadMessage}</p>}
            {exports.length ? (
              <div className="research-table-scroll">
                <DataTable columns={[
                  'Export', 'Generated', 'Session date', 'Classification', 'Completion',
                  'Sections', 'SHA-256', 'Downloads',
                ]}>
                  {exports.map(record => (
                    <tr key={record.export_id}>
                      <td><code>{record.export_id}</code></td>
                      <td><TimeText value={record.generated_at} /></td>
                      <td>{record.session_date ?? 'Unavailable'}</td>
                      <td>{classificationLabels[record.classification ?? ''] ?? record.classification ?? 'Unavailable'}</td>
                      <td className={record.completion_status === 'complete' ? 'pnl-profit' : 'research-warning'}>
                        {record.completion_status ?? 'Unavailable'}
                      </td>
                      <td>{record.sections}</td>
                      <td><code title={record.report_sha256}>{record.report_sha256.slice(0, 12)}…</code></td>
                      <td>
                        <div className="research-download-links">
                          {downloadFormats(record).map(format => (
                            <Button key={format} type="button"
                              onClick={() => void downloadExport(record, format)}>
                              {format.toUpperCase()}
                            </Button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </DataTable>
              </div>
            ) : <p>No morning report exports have been saved for this session yet.</p>}
            {selectedDetail.provenance && Object.keys(selectedDetail.provenance).length > 0 && (
              <p className="research-muted">
                Provenance: {Object.entries(selectedDetail.provenance)
                  .map(([key, value]) => `${key}: ${text(value)}`).join(' · ')}
              </p>
            )}
          </>}
        </Card>
      )}
    </>
  );
}
