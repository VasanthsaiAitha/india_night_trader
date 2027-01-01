import { useEffect, useState } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { LiveStrategyMonitor } from './LiveStrategyMonitor';
import { EntryValidationShadow } from './EntryValidationShadow';
import { MarketDataHealthPanel } from './MarketDataHealthPanel';
import { ResearchComparison } from './ResearchComparison';
import { SessionExplorer } from './SessionExplorer';
import { StrategyConfigPanel } from './StrategyConfigPanel';
import { TradeExplanation, TradeExplorer } from './TradeResearch';
import { VisualAnalytics } from './VisualAnalytics';
import type { SessionSummary, SessionsResponse } from './types';
import './strategy-research.css';

export function StrategyResearch() {
  const [sessionId, setSessionId] = useState('');
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsError, setSessionsError] = useState('');
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [refreshToken, setRefreshToken] = useState(0);
  const [selectedTradeKey, setSelectedTradeKey] = useState<string>();

  useEffect(() => {
    const lifetime = new AbortController();
    setSessionsLoading(true);
    void fetch('/api/strategy-research/sessions?limit=100', {
      headers: dashboardHeaders,
      cache: 'no-store',
      signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    }).then(async response => {
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (!lifetime.signal.aborted) {
        setSessions((body as SessionsResponse).sessions ?? []);
        setSessionsError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setSessionsError(cause instanceof Error ? cause.message : 'Could not load research sessions.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setSessionsLoading(false);
    });
    return () => lifetime.abort();
  }, [refreshToken]);

  useEffect(() => {
    setSelectedTradeKey(undefined);
  }, [sessionId]);

  const effectiveSession = sessionId || undefined;
  return (
    <div className="strategy-research">
      <Card label="Strategy Research">
        <h2>STRATEGY RESEARCH</h2>
        <p>
          PAPER-only strategy research for independent ORB, momentum and VWAP portfolios with
          isolated virtual books, Decimal analytics, persisted provenance and 15-section morning
          reports. No real orders are submitted; LIVE_AUTO is disabled and no strategy is ever
          promoted automatically. Research evidence is not investment advice.
        </p>
        <div className="research-toolbar">
          <label>Research session
            <Select value={sessionId} onChange={event => setSessionId(event.target.value)}>
              <option value="">Latest recorded session</option>
              {sessions.map(session => (
                <option key={session.session_id} value={session.session_id}>
                  {session.session_date ?? 'undated'} · {session.classification} ·
                  {' '}{session.completion_status} · {session.session_id.slice(0, 20)}
                </option>
              ))}
            </Select>
          </label>
          <Button type="button" onClick={() => setRefreshToken(previous => previous + 1)}>
            Refresh research
          </Button>
          <span className="research-muted">
            {sessionsLoading
              ? 'Refreshing persisted sessions…'
              : `${sessions.length} persisted research session(s)`}
          </span>
        </div>
        <ul className="research-disclosures">
          <li>PAPER is the default execution mode; shared mode remains the default evaluation mode for existing setups.</li>
          <li>Independent PAPER portfolios keep separate cash, positions, risk limits, counters and drawdown; virtual accounts are never pooled.</li>
          <li>Historical cache, synthetic test runs and prospective live PAPER validation are classified separately. Never apply later quotes to historical holdout decisions.</li>
        </ul>
      </Card>

      <StrategyConfigPanel onSaved={() => setRefreshToken(previous => previous + 1)} />
      <LiveStrategyMonitor refreshToken={refreshToken} />
      <ResearchComparison sessionId={effectiveSession} refreshToken={refreshToken} />
      <EntryValidationShadow sessionId={effectiveSession} refreshToken={refreshToken} />
      <VisualAnalytics sessionId={effectiveSession} refreshToken={refreshToken} />
      <TradeExplorer
        sessionId={effectiveSession}
        refreshToken={refreshToken}
        selectedTradeKey={selectedTradeKey}
        onSelectTrade={setSelectedTradeKey}
      />
      <TradeExplanation
        sessionId={effectiveSession}
        tradeKey={selectedTradeKey}
        refreshToken={refreshToken}
      />
      <SessionExplorer
        sessions={sessions}
        sessionsError={sessionsError}
        selectedSessionId={sessionId}
        onSelectSession={setSessionId}
        onRefresh={() => setRefreshToken(previous => previous + 1)}
        refreshToken={refreshToken}
      />
      <MarketDataHealthPanel sessionId={effectiveSession} refreshToken={refreshToken} />
    </div>
  );
}
