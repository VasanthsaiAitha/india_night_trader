import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { DataTable } from '../../components/DataTable';
import { InputField } from '../../components/InputField';
import { Metric } from '../../components/Metric';
import { Select } from '../../components/Select';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import type {
  NewsEvent,
  NewsEventDetail,
  NewsFeedResponse,
  NewsRun,
  NewsStatus,
  NewsSummaryResponse,
  NewsSymbolAggregate,
  NewsResearchResponse,
} from './types';
import { Phase63Workspace } from './Phase63Panels';
import './news-intelligence.css';

const FALLBACK_CATEGORIES = [
  'earnings', 'capital_action', 'orders_contracts', 'mna_stake', 'regulatory_legal',
  'management_board', 'analyst_rating', 'product_operations', 'macro_policy',
  'market_commentary', 'general',
];
const FALLBACK_SENTIMENTS = ['positive', 'negative', 'neutral', 'mixed'];
const FALLBACK_SCOPES = ['company', 'sector', 'market'];
const FALLBACK_DISCLOSURES = [
  'News intelligence is research context only. News scores never affect PAPER signals, entry/exit rules, risk limits or order placement.',
  'Scores are deterministic heuristics, not validated probabilities, investment advice or trading signals.',
  'External news content is untrusted input. Headlines and summaries are stripped to bounded plain text; links open the original source with attribution.',
  'Only public, free feeds and explicitly authorized imports are accepted. No paid subscriptions, paywall bypass or authenticated scraping is used.',
  'LIVE_AUTO remains disabled and news processing never imports broker credentials, account data or execution journals.',
];

type FeedFilters = {
  symbol: string;
  category: string;
  sentiment: string;
  provider: string;
  scope: string;
  includeDuplicates: boolean;
};

const EMPTY_FILTERS: FeedFilters = {
  symbol: '',
  category: '',
  sentiment: '',
  provider: '',
  scope: '',
  includeDuplicates: false,
};

function pad(value: number) {
  return String(value).padStart(2, '0');
}

function toLocalInputValue(date: Date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const IST_FORMATTER = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  dateStyle: 'medium',
  timeStyle: 'short',
});

function formatIst(value?: string | null) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${IST_FORMATTER.format(date)} IST`;
}

function formatNumber(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toFixed(digits);
}

function formatSigned(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '—';
  return value > 0 ? `+${value.toFixed(digits)}` : value.toFixed(digits);
}

function detailMessage(body: unknown, status: number) {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  return `Request failed (HTTP ${status}).`;
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    headers: dashboardHeaders,
    cache: 'no-store',
    signal: signal ?? AbortSignal.timeout(8000),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(detailMessage(body, response.status));
  return body as T;
}

function eventSymbols(event: NewsEvent) {
  return (event.symbols ?? event.matches ?? []).map(match => match.symbol).filter(Boolean);
}

function SentimentLabel({ event }: { event: NewsEvent }) {
  const className = event.sentiment === 'positive'
    ? 'news-sentiment-positive'
    : event.sentiment === 'negative'
      ? 'news-sentiment-negative'
      : event.sentiment === 'mixed'
        ? 'news-sentiment-mixed'
        : 'news-muted';
  return <span className={className}>{event.sentiment}</span>;
}

function EventRows({
  events,
  onExplain,
}: {
  events: NewsEvent[];
  onExplain?: (eventId: string) => void;
}) {
  return <>
    {events.map(event => {
      const symbols = eventSymbols(event);
      const signed = event.scores?.event?.signed_score;
      const impact = event.scores?.event?.impact_score;
      return (
        <tr key={event.event_id} className={event.is_duplicate ? 'news-duplicate-row' : undefined}>
          <td>{formatIst(event.published_at_ist ?? event.published_at)}</td>
          <td>
            <strong>{event.source_name}</strong>
            <div className="news-muted">{event.provider_id}</div>
          </td>
          <td className="news-headline-cell">
            {event.url
              ? <a href={event.url} target="_blank" rel="noopener noreferrer">{event.title}</a>
              : <strong>{event.title}</strong>}
            {event.summary && <p className="news-summary">{event.summary}</p>}
          </td>
          <td>{event.category}</td>
          <td><SentimentLabel event={event} /> <span className="news-muted">{formatSigned(event.sentiment_score)}</span></td>
          <td>{symbols.length ? symbols.join(', ') : <span className="news-muted">unassigned</span>}</td>
          <td>{formatSigned(signed)} <span className="news-muted">/ impact {formatNumber(impact)}</span></td>
          <td>{formatNumber(event.materiality)}</td>
          <td>{formatNumber(event.heuristic_confidence)}</td>
          <td>
            {event.review_required && <span className="news-badge news-badge-warn">review</span>}
            {event.is_duplicate && <span className="news-badge">grouped coverage</span>}
            {event.published_at_inferred && <span className="news-badge news-badge-warn">time inferred</span>}
            {event.published_at_clamped && <span className="news-badge news-badge-warn">future clamped</span>}
            {event.corrections_applied ? <span className="news-badge">reverted {event.corrections_applied}</span> : null}
          </td>
          {onExplain && <td>
            <Button
              type="button"
              aria-label={`Explain event ${event.event_id}`}
              onClick={() => onExplain(event.event_id)}
            >
              Explain
            </Button>
          </td>}
        </tr>
      );
    })}
  </>;
}

function ResearchRows({ events }: { events: NewsEvent[] }) {
  return <>
    {events.map(event => {
      const symbols = eventSymbols(event);
      return (
        <tr key={event.event_id}>
          <td>{formatIst(event.published_at_ist ?? event.published_at)}</td>
          <td>{formatIst(event.first_observed_at_ist ?? event.first_observed_at)}</td>
          <td>{formatIst(event.effective_time_ist ?? event.effective_time)}</td>
          <td>{event.source_name}</td>
          <td className="news-headline-cell">
            <strong>{event.title}</strong>
            {event.summary && <p className="news-summary">{event.summary}</p>}
          </td>
          <td>{event.category}</td>
          <td><SentimentLabel event={event} /> <span className="news-muted">{formatSigned(event.sentiment_score)}</span></td>
          <td>{symbols.length ? symbols.join(', ') : <span className="news-muted">unassigned</span>}</td>
          <td>{formatSigned(event.scores?.event?.signed_score)}</td>
          <td>
            {event.corrections_applied ?? 0}
            {event.published_at_inferred && <span className="news-badge news-badge-warn">time inferred</span>}
            {event.published_at_clamped && <span className="news-badge news-badge-warn">future clamped</span>}
          </td>
        </tr>
      );
    })}
  </>;
}

function ExplanationPanel({ detail }: { detail: NewsEventDetail }) {
  const event = detail.event;
  const explanations = (event.explanations ?? {}) as Record<string, any>;
  const classification = (explanations.classification ?? {}) as Record<string, any>;
  const matching = (explanations.matching ?? {}) as Record<string, any>;
  const dedupe = (explanations.dedupe ?? {}) as Record<string, any>;
  const category = (classification.category ?? {}) as Record<string, any>;
  const sentiment = (classification.sentiment ?? {}) as Record<string, any>;
  const materiality = (classification.materiality ?? {}) as Record<string, any>;
  const confidence = (classification.confidence ?? {}) as Record<string, any>;
  const scope = (classification.scope ?? {}) as Record<string, any>;
  const scores = event.scores;
  const symbols = event.symbols ?? event.matches ?? [];
  const guarded = Array.isArray(matching.guarded_mentions) ? matching.guarded_mentions : [];
  const categoryHits = Array.isArray(category.hits) ? category.hits : [];
  const sentimentHits = Array.isArray(sentiment.hits) ? sentiment.hits : [];
  const risks = Array.isArray(classification.risks) ? classification.risks : [];
  const priceMovement = Array.isArray(classification.price_movement) ? classification.price_movement : [];
  const published = Date.parse(event.published_at);
  const snapshot = Date.parse(detail.as_of ?? '');
  const publicationAge = Number.isFinite(published) && snapshot >= published
    ? (snapshot - published) / 3_600_000
    : undefined;
  const materialityHits = Array.isArray(materiality.keyword_hits) ? materiality.keyword_hits : [];
  const categoryScores = category.scores && typeof category.scores === 'object'
    ? Object.entries(category.scores as Record<string, number>)
    : [];
  const ai = event.ai;
  const corrections = detail.corrections ?? [];
  const duplicates = detail.duplicates ?? [];
  const sourceMeta = event.source_meta ?? {};
  const attribution = typeof sourceMeta.attribution === 'string' ? sourceMeta.attribution : undefined;
  const termsUrl = typeof sourceMeta.terms_url === 'string' ? sourceMeta.terms_url : undefined;
  return (
    <div className="news-explanation" aria-label="Selected event explanation">
      <h3>{event.title}</h3>
      <p className="news-muted">
        Event {event.event_id} · {event.source_name}
        {attribution ? ` · attribution ${attribution}` : ''}
        {termsUrl && <> · <a href={termsUrl} target="_blank" rel="noopener noreferrer">source terms</a></>}
      </p>
      <p>
        Published: {formatIst(event.published_at_ist ?? event.published_at)}
        {event.published_at_inferred ? ' (inferred from first observation)' : ''}
        {event.published_at_clamped ? ' (future timestamp clamped to observation)' : ''} ·
        {' '}First observed: {formatIst(event.first_observed_at_ist ?? event.first_observed_at)} ·
        {' '}Effective: {formatIst(event.effective_time_ist ?? event.effective_time)}
        {publicationAge !== undefined && <> · Published {formatNumber(publicationAge, 1)} h ago</>}
        {scores?.age_hours !== undefined && <> · Available for {formatNumber(scores.age_hours, 1)} h</>}
      </p>
      <p>
        Category <strong>{event.category}</strong> · Sentiment <strong>{event.sentiment}</strong> ·
        {' '}Scope <strong>{event.scope ?? '—'}</strong> · Sectors {(event.sectors ?? []).join(', ') || '—'}
      </p>
      <h3>Business sentiment, price and risk</h3>
      {classification.interpretation && <p>{classification.interpretation}</p>}
      <p>Reported price movement {priceMovement.length
        ? priceMovement.map(hit => `${hit.direction} (${hit.matched_text})`).join(', ')
        : '—'}</p>
      <p>Potential risks {risks.length
        ? risks.map(hit => `${hit.kind.replaceAll('_', ' ')} (${hit.term}${hit.active ? '' : ', contextual'})`).join(', ')
        : '—'}</p>
      <h3>Deterministic classification evidence</h3>
      <ul className="news-evidence-list">
        <li>
          Category scores: {categoryScores.length
            ? categoryScores.map(([name, score]) => `${name}=${formatNumber(score, 3)}`).join(', ')
            : 'none matched (default general)'}
        </li>
        <li>
          Category hits: {categoryHits.length
            ? categoryHits.map((hit: any) => `${hit.term} (${hit.source}, weight ${hit.weight})`).join('; ')
            : 'none'}
        </li>
        <li>
          Sentiment: score {formatSigned(sentiment.score, 4)} · positive weight {formatNumber(sentiment.positive_weight, 3)} ·
          {' '}negative weight {formatNumber(sentiment.negative_weight, 3)} · formula: {sentiment.formula ?? '—'}
        </li>
        <li>
          Sentiment hits: {sentimentHits.length
            ? sentimentHits.map((hit: any) => `${hit.term} (${hit.polarity}, ${hit.source}${hit.negated ? ', negated' : hit.historical ? ', historical' : hit.uncertain ? ', tentative' : `, applied ${hit.applied_weight}`})`).join('; ')
            : 'none'}
        </li>
        <li>Negation rule: {sentiment.negation_rule ?? '—'}</li>
        <li>
          Materiality: base {formatNumber(materiality.category_base, 3)} · keyword boost {formatNumber(materiality.keyword_boost, 3)} ·
          {' '}sentiment boost {formatNumber(materiality.sentiment_boost, 3)} · final {formatNumber(materiality.final, 3)} ·
          {' '}keywords {materialityHits.length ? materialityHits.map((hit: any) => `${hit.term} (+${hit.boost})`).join(', ') : 'none'}
        </li>
        <li>Materiality formula: {materiality.formula ?? '—'}</li>
        <li>
          Heuristic confidence: {formatNumber(confidence.combined, 4)} (category {formatNumber(confidence.category_component, 4)},
          {' '}sentiment {formatNumber(confidence.sentiment_component, 4)}) · {confidence.note ?? 'not a validated probability'}
        </li>
        <li>
          Scope reason: symbol match {String(scope.has_symbol_match ?? false)} · sector hits {JSON.stringify(scope.sector_hits ?? {})}
        </li>
      </ul>
      <h3>Symbol matching evidence</h3>
      {symbols.length > 0 ? <ul className="news-evidence-list">
        {symbols.map(match => (
          <li key={match.symbol}>
            <strong>{match.symbol}</strong> · {match.explanation?.relationship?.replaceAll('_', ' ') ?? 'relationship unavailable'} · {match.match_type ?? '—'} · confidence {formatNumber(match.confidence)} ·
            {' '}matched &quot;{match.matched_text ?? '—'}&quot; · rule {match.explanation?.rule ?? '—'}
            {match.explanation?.context ? ` · context ${match.explanation.context}` : ''}
            {match.explanation?.matched_alias ? ` · alias ${match.explanation.matched_alias}` : ''}
            {match.review_required ? ' · review required' : ''}
            {' '}(deterministic rule strength, not a probability)
          </li>
        ))}
      </ul> : <p>No NSE symbol was matched. Lowercase or title-case short/ambiguous words are not assigned.</p>}
      {guarded.length > 0 && <>
        <h3>Guarded ambiguous mentions (not assigned)</h3>
        <ul className="news-evidence-list">
          {guarded.map((item: any, index: number) => (
            <li key={`${item.ticker}-${index}`}>
              {item.ticker} · matched &quot;{item.matched_text}&quot; · {item.reason} · required context: {item.explanation?.required_context ?? '—'}
            </li>
          ))}
        </ul>
      </>}
      <p className="news-muted">{matching.note ?? 'Match confidence is a deterministic rule strength, not a probability.'}</p>
      <h3>Heuristic score explanation</h3>
      <p>
        Event signed score {formatSigned(scores?.event?.signed_score)} · impact {formatNumber(scores?.event?.impact_score)} ·
        {' '}age {formatNumber(scores?.age_hours)}h · decay {formatNumber(scores?.recency_decay, 4)} ·
        {' '}half-life {scores?.half_life_hours ?? '—'}h · visible at as-of {String(scores?.visible_at_as_of ?? true)}
      </p>
      <p className="news-muted">Formula: {scores?.formula?.event_signed_score ?? '—'}</p>
      <p className="news-muted">Per-symbol: {scores?.formula?.symbol_signed_score ?? '—'}</p>
      <p className="news-muted">Recency decay: {scores?.formula?.recency_decay ?? '—'}</p>
      <p className="news-muted">Effective time: {scores?.formula?.effective_time ?? '—'}</p>
      {(scores?.symbols?.length ?? 0) > 0 && <ul className="news-evidence-list">
        {scores?.symbols?.map(item => (
          <li key={item.symbol}>
            {item.symbol}: signed {formatSigned(item.signed_score)} · impact {formatNumber(item.impact_score)} ·
            {' '}match confidence {formatNumber(item.match_confidence)} × classification confidence
            {' '}{formatNumber(item.components?.classification_confidence)} = heuristic confidence {formatNumber(item.heuristic_confidence)}
          </li>
        ))}
      </ul>}
      <p className="news-warning">{scores?.disclaimer ?? event.score_disclaimer ?? 'Heuristic scores, not validated probabilities.'}</p>
      <h3>Optional AI analysis (supplementary only)</h3>
      {!ai || ai.enabled === false ? (
        <p>{ai?.note ?? 'AI analysis is disabled. Deterministic heuristics remain authoritative.'}</p>
      ) : <>
        <p className="news-muted">{ai.note}</p>
        {ai.assessment ? (
          <p>
            AI assessment: category {ai.assessment.category ?? '—'} · sentiment {ai.assessment.sentiment ?? '—'} ·
            {' '}materiality {formatNumber(ai.assessment.materiality)} · rationale: {ai.assessment.rationale ?? '—'}
          </p>
        ) : (
          <p>
            AI {ai.attempted ? `attempted but not accepted (${ai.error ?? 'unavailable'})` : 'was not attempted for this event'};
            {' '}deterministic fallback remains authoritative.
          </p>
        )}
        <p className="news-muted">Applied to scores: {String(ai.applied_to_scores ?? false)}</p>
      </>}
      <h3>Dedupe and correction provenance</h3>
      <p>
        Duplicate: {String(event.is_duplicate)} · reason {event.duplicate_reason ?? dedupe.reason ?? '—'} ·
        {' '}matched event {event.duplicate_of ?? dedupe.matched_event_id ?? '—'}
        {dedupe.matched_title ? ` · matched title "${dedupe.matched_title}"` : ''}
      </p>
      <p>Related sources {duplicates.length} · recorded corrections {corrections.length}</p>
      {duplicates.length > 0 && <ul className="news-evidence-list">
        {duplicates.map(source => (
          <li key={source.event_id}>
            <strong>{source.source_name}</strong>{' '}
            {source.url
              ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a>
              : source.title}
            <div className="news-muted">
              Published {formatIst(source.published_at)} · First observed {formatIst(source.first_observed_at)}
            </div>
          </li>
        ))}
      </ul>}
      {corrections.length > 0 && <ul className="news-evidence-list">
        {corrections.map(correction => (
          <li key={correction.correction_id ?? correction.observed_at}>
            {formatIst(correction.observed_at)} · changed fields: {(correction.changes?.changed_fields ?? []).join(', ') || '—'}
          </li>
        ))}
      </ul>}
      {!!detail.disclosures?.length && <ul className="news-disclosures">
        {detail.disclosures.map((line, index) => <li key={index}>{line}</li>)}
      </ul>}
    </div>
  );
}

import { ShadowEvaluation } from './ShadowEvaluation';

export function NewsIntelligence() {
  const [reloadToken, setReloadToken] = useState(0);
  const [status, setStatus] = useState<NewsStatus>();
  const [statusError, setStatusError] = useState('');
  const [statusLoading, setStatusLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshMessage, setRefreshMessage] = useState('');

  const [filters, setFilters] = useState<FeedFilters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<FeedFilters>(EMPTY_FILTERS);
  const [feed, setFeed] = useState<NewsFeedResponse>();
  const [feedError, setFeedError] = useState('');
  const [feedLoading, setFeedLoading] = useState(true);

  const [summaryWindow, setSummaryWindow] = useState(72);
  const [summary, setSummary] = useState<NewsSummaryResponse>();
  const [summaryError, setSummaryError] = useState('');
  const [summaryLoading, setSummaryLoading] = useState(true);

  const [selectedEventId, setSelectedEventId] = useState('');
  const [detail, setDetail] = useState<NewsEventDetail>();
  const [detailError, setDetailError] = useState('');
  const [detailLoading, setDetailLoading] = useState(false);

  const [researchAsOf, setResearchAsOf] = useState(() => toLocalInputValue(new Date()));
  const [researchSymbol, setResearchSymbol] = useState('');
  const [researchCategory, setResearchCategory] = useState('');
  const [researchHorizon, setResearchHorizon] = useState('');
  const [researchResult, setResearchResult] = useState<NewsResearchResponse>();
  const [researchSymbolResult, setResearchSymbolResult] = useState<NewsSymbolAggregate>();
  const [researchError, setResearchError] = useState('');
  const [researchLoading, setResearchLoading] = useState(false);

  const catalog = status?.catalog;
  const categories = catalog?.categories ?? FALLBACK_CATEGORIES;
  const sentiments = catalog?.sentiments ?? FALLBACK_SENTIMENTS;
  const scopes = catalog?.scopes ?? FALLBACK_SCOPES;
  const enabledProviders = useMemo(
    () => (status?.providers ?? []).filter(provider => provider.enabled),
    [status],
  );
  const disclosures = status?.disclosures?.length ? status.disclosures : FALLBACK_DISCLOSURES;

  useEffect(() => {
    const lifetime = new AbortController();
    setStatusLoading(true);
    void getJson<NewsStatus>(
      '/api/news/status',
      AbortSignal.any([lifetime.signal, AbortSignal.timeout(8000)]),
    ).then(body => {
      if (!lifetime.signal.aborted) {
        setStatus(body);
        setStatusError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setStatusError(cause instanceof Error ? cause.message : 'Could not load news status.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setStatusLoading(false);
    });
    return () => lifetime.abort();
  }, [reloadToken]);

  useEffect(() => {
    const lifetime = new AbortController();
    const params = new URLSearchParams();
    if (appliedFilters.symbol.trim()) params.set('symbol', appliedFilters.symbol.trim());
    if (appliedFilters.category) params.set('category', appliedFilters.category);
    if (appliedFilters.sentiment) params.set('sentiment', appliedFilters.sentiment);
    if (appliedFilters.provider) params.set('provider_id', appliedFilters.provider);
    if (appliedFilters.scope) params.set('scope', appliedFilters.scope);
    if (appliedFilters.includeDuplicates) params.set('include_duplicates', 'true');
    params.set('limit', '100');
    setFeedLoading(true);
    void getJson<NewsFeedResponse>(
      `/api/news/feed?${params.toString()}`,
      AbortSignal.any([lifetime.signal, AbortSignal.timeout(10000)]),
    ).then(body => {
      if (!lifetime.signal.aborted) {
        setFeed(body);
        setFeedError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setFeedError(cause instanceof Error ? cause.message : 'Could not load the news feed.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setFeedLoading(false);
    });
    return () => lifetime.abort();
  }, [appliedFilters, reloadToken]);

  useEffect(() => {
    const lifetime = new AbortController();
    setSummaryLoading(true);
    void getJson<NewsSummaryResponse>(
      `/api/news/summary?window_hours=${summaryWindow}`,
      AbortSignal.any([lifetime.signal, AbortSignal.timeout(10000)]),
    ).then(body => {
      if (!lifetime.signal.aborted) {
        setSummary(body);
        setSummaryError('');
      }
    }).catch(cause => {
      if (!lifetime.signal.aborted) {
        setSummaryError(cause instanceof Error ? cause.message : 'Could not load the symbol summary.');
      }
    }).finally(() => {
      if (!lifetime.signal.aborted) setSummaryLoading(false);
    });
    return () => lifetime.abort();
  }, [summaryWindow, reloadToken]);

  async function handleRefresh() {
    setRefreshing(true);
    setRefreshMessage('Refreshing configured public feeds…');
    try {
      const response = await fetch('/api/news/refresh', {
        method: 'POST',
        headers: dashboardHeaders,
        cache: 'no-store',
        signal: AbortSignal.timeout(30000),
      });
      const body = await response.json().catch(() => ({})) as { run?: NewsRun; status?: NewsStatus; detail?: string };
      if (response.status === 429) {
        const retry = response.headers.get('Retry-After');
        setRefreshMessage(
          `${body.detail ?? 'Refresh is cooling down.'}${retry ? ` Retry-After: ${retry}s.` : ''}`,
        );
        return;
      }
      if (!response.ok) throw new Error(detailMessage(body, response.status));
      const run = body.run;
      if (run) {
        setRefreshMessage(
          `Refresh ${run.status}: fetched ${run.fetched_count}, inserted ${run.inserted_count}, `
          + `updated ${run.updated_count}, unchanged ${run.unchanged_count}, duplicates ${run.duplicate_count}, `
          + `rejected ${run.rejected_count}, errors ${run.error_count}.`,
        );
      } else {
        setRefreshMessage('Refresh completed.');
      }
      if (body.status) setStatus(body.status);
      setReloadToken(previous => previous + 1);
    } catch (cause) {
      setRefreshMessage(cause instanceof Error ? cause.message : 'Could not refresh news feeds.');
    } finally {
      setRefreshing(false);
    }
  }

  function applyFilters(event: FormEvent) {
    event.preventDefault();
    setAppliedFilters({ ...filters });
  }

  function resetFilters() {
    setFilters({ ...EMPTY_FILTERS });
    setAppliedFilters({ ...EMPTY_FILTERS });
  }

  async function explainEvent(eventId: string) {
    setSelectedEventId(eventId);
    setDetail(undefined);
    setDetailError('');
    setDetailLoading(true);
    try {
      const body = await getJson<NewsEventDetail>(
        `/api/news/events/${encodeURIComponent(eventId)}`,
        AbortSignal.timeout(10000),
      );
      setDetail(body);
    } catch (cause) {
      setDetailError(cause instanceof Error ? cause.message : 'Could not load event explanation.');
    } finally {
      setDetailLoading(false);
    }
  }

  async function runResearch(event: FormEvent) {
    event.preventDefault();
    setResearchError('');
    setResearchLoading(true);
    setResearchResult(undefined);
    setResearchSymbolResult(undefined);
    try {
      if (!researchAsOf.trim()) throw new Error('Enter an as-of timestamp.');
      const asOfDate = new Date(researchAsOf);
      if (Number.isNaN(asOfDate.getTime())) throw new Error('As-of timestamp is invalid.');
      const asOfIso = asOfDate.toISOString();
      const params = new URLSearchParams({ as_of: asOfIso });
      const symbol = researchSymbol.trim().toUpperCase();
      if (symbol) params.set('symbol', symbol);
      if (researchCategory) params.set('category', researchCategory);
      let horizonValue: number | undefined;
      if (researchHorizon.trim()) {
        horizonValue = Number(researchHorizon);
        if (!Number.isFinite(horizonValue) || horizonValue <= 0 || horizonValue > 8760) {
          throw new Error('Research horizon must be greater than 0 and at most 8760 hours.');
        }
        params.set('horizon_hours', String(horizonValue));
      }
      const result = await getJson<NewsResearchResponse>(
        `/api/news/research/events?${params.toString()}`,
        AbortSignal.timeout(12000),
      );
      setResearchResult(result);
      if (symbol) {
        const windowHours = Math.min(720, Math.max(1, horizonValue ?? 72));
        const symbolParams = new URLSearchParams({
          as_of: asOfIso,
          window_hours: String(windowHours),
        });
        const symbolResult = await getJson<NewsSymbolAggregate>(
          `/api/news/research/symbols/${encodeURIComponent(symbol)}?${symbolParams.toString()}`,
          AbortSignal.timeout(12000),
        );
        setResearchSymbolResult(symbolResult);
      }
    } catch (cause) {
      setResearchError(cause instanceof Error ? cause.message : 'Could not run point-in-time research.');
    } finally {
      setResearchLoading(false);
    }
  }

  const lastRun = status?.last_run;
  const marketSummary = summary?.market as {
    net_signed_score?: number;
    event_count?: number;
    conflict_detected?: boolean;
    by_category?: Record<string, number>;
  } | undefined;

  return (
    <div className="news-intelligence">
      <ShadowEvaluation />
      <Card label="News Intelligence">
        <h2>NEWS INTELLIGENCE</h2>
        <p>
          Breaking news research workspace for Indian equities: verified free public feeds, isolated
          storage, deterministic NSE symbol matching, explainable event classification and heuristic
          scoring, optional local AI comparison only, and a look-ahead-safe point-in-time research
          interface. Phase 6.3 adds a permission-gated persistent scheduler, dashboard-only alerts,
          automated point-in-time reports, blind human quality labeling and an isolated trading
          research context interface. News scores never affect PAPER signals, entry/exit rules or
          orders, and LIVE_AUTO remains disabled.
        </p>
        <ul className="news-disclosures" aria-label="News intelligence disclosures">
          {disclosures.map((line, index) => <li key={index}>{line}</li>)}
        </ul>
        <div className="news-toolbar">
          <Button type="button" onClick={() => void handleRefresh()} disabled={refreshing}>
            {refreshing ? 'Refreshing feeds…' : 'Refresh news feeds'}
          </Button>
          <span className="news-muted" role="status" aria-label="Refresh status">
            {refreshMessage || 'Refreshing contacts only the configured public feeds; GET views never trigger provider requests.'}
          </span>
        </div>
        {statusError && <p role="alert" className="news-warning">Status unavailable: {statusError}</p>}
        {statusLoading && !status && <p role="status">Loading news status…</p>}
        {status && <>
          <p className="news-status-line">
            Generated {formatIst(status.generated_at)} · Deterministic ruleset {status.ruleset ?? '—'} ·
            {' '}Score method {status.score_method ?? '—'} · Calibrated probability:
            {' '}{String(status.calibrated_probability ?? false)} · AI:
            {' '}{status.ai?.enabled
              ? `${status.ai.provider ?? 'local'} (${status.ai.model ?? 'unconfigured'})`
              : 'disabled (deterministic only)'}
          </p>
          {status.cooldown && <p className={status.cooldown.remaining_seconds > 0 ? 'news-warning' : 'news-muted'}>
            Refresh cooldown {status.cooldown.refresh_cooldown_seconds}s ·
            {' '}{status.cooldown.remaining_seconds > 0
              ? `next refresh allowed in ${status.cooldown.remaining_seconds}s (${formatIst(status.cooldown.next_refresh_allowed_at)})`
              : 'refresh available now'}
            {status.cooldown.in_progress ? ' · refresh in progress' : ''}
          </p>}
          <dl className="news-metric-grid">
            <Metric label="Primary events">{status.counts?.primary_events ?? 0}</Metric>
            <Metric label="Events (24h)">{status.counts?.primary_events_24h ?? 0}</Metric>
            <Metric label="Symbol-matched">{status.counts?.matched_primary_events ?? 0}</Metric>
            <Metric label="Symbols covered">{status.counts?.symbols_matched ?? 0}</Metric>
            <Metric label="Duplicate rows">{status.counts?.duplicate_events ?? 0}</Metric>
            <Metric label="All stored rows">{status.counts?.events ?? 0}</Metric>
          </dl>
          {status.ai && <p className="news-muted">
            AI policy: {status.ai.note ?? 'Deterministic heuristics remain authoritative.'}
            {' '}{status.ai.applied_to_scores === false ? 'AI output is never applied to scores.' : ''}
            {status.ai.config_error ? ` Config error: ${status.ai.config_error}` : ''}
            {status.ai.provider === 'local_http_ollama_compatible' && status.ai.live_verified === false
              ? ' Local AI endpoint not live-verified; mock-tested only.'
              : ''}
          </p>}
        </>}
      </Card>

      <Card title="Provider health">
        <p>
          Verified public RSS feeds only. Conditional GETs, per-provider cooldowns, failure backoff
          and bounded payloads protect sources; failed providers degrade independently.
        </p>
        {statusError && <p className="news-warning">Provider health unavailable: {statusError}</p>}
        {enabledProviders.length > 0 ? (
          <div className="news-table-scroll">
            <DataTable columns={[
              'Provider', 'Health', 'Last success', 'Last attempt', 'HTTP', 'Last error / next allowed',
              'Items', 'Attribution',
            ]}>
              {enabledProviders.map(provider => (
                <tr key={provider.provider_id}>
                  <td>
                    <strong>{provider.name}</strong>
                    <div className="news-muted">{provider.provider_id} · {provider.source_name}</div>
                    {provider.verification_note && <div className="news-muted">{provider.verification_note}</div>}
                  </td>
                  <td><span className={`news-badge news-health-${provider.health}`}>{provider.health}</span></td>
                  <td>{formatIst(provider.last_success_at)}</td>
                  <td>{formatIst(provider.last_attempt_at)}</td>
                  <td>{provider.last_status ?? '—'}</td>
                  <td className={provider.last_error ? 'news-warning' : 'news-muted'}>
                    {provider.last_error ?? '—'}
                    {(provider.cooldown_remaining_seconds ?? 0) > 0 && <>
                      <div>
                        next allowed {formatIst(provider.next_allowed_at)}
                        {' '}({provider.cooldown_remaining_seconds}s)
                      </div>
                    </>}
                  </td>
                  <td>
                    {provider.last_item_count ?? 0}
                    {(provider.last_rejected_count ?? 0) > 0 && ` · rejected ${provider.last_rejected_count}`}
                    {(provider.last_truncated_count ?? 0) > 0 && ` · truncated ${provider.last_truncated_count}`}
                  </td>
                  <td>
                    {provider.attribution ?? '—'}
                    {provider.terms_url && <>
                      {' '}<a href={provider.terms_url} target="_blank" rel="noopener noreferrer">terms</a>
                    </>}
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
        ) : statusLoading ? (
          <p role="status">Loading provider health…</p>
        ) : (
          <p>No public providers enabled (NIGHT_TRADER_NEWS_PROVIDERS may be set to none).</p>
        )}
        {lastRun && <>
          <h3>Latest refresh run</h3>
          <p className={lastRun.error_count > 0 ? 'news-warning' : 'news-muted'}>
            {formatIst(lastRun.started_at)} · status {lastRun.status} · fetched {lastRun.fetched_count} ·
            {' '}inserted {lastRun.inserted_count} · updated {lastRun.updated_count} ·
            {' '}unchanged {lastRun.unchanged_count} · duplicates {lastRun.duplicate_count} ·
            {' '}rejected {lastRun.rejected_count} · errors {lastRun.error_count}
          </p>
          {(lastRun.providers?.length ?? 0) > 0 && (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Provider', 'Run status', 'HTTP', 'Items', 'Inserted', 'Updated', 'Unchanged',
                'Duplicates', 'Rejected', 'Next allowed / retry', 'Error',
              ]}>
                {lastRun.providers?.map(provider => (
                  <tr key={provider.provider_id}>
                    <td>{provider.name ?? provider.provider_id}</td>
                    <td>{provider.status}</td>
                    <td>{provider.status_code ?? '—'}</td>
                    <td>{provider.item_count ?? 0}</td>
                    <td>{provider.inserted ?? 0}</td>
                    <td>{provider.updated ?? 0}</td>
                    <td>{provider.unchanged ?? 0}</td>
                    <td>{provider.duplicate ?? 0}</td>
                    <td>{provider.rejected ?? 0}</td>
                    <td>
                      {formatIst(provider.next_allowed_at)}
                      {provider.retry_after_seconds != null ? ` (${provider.retry_after_seconds}s)` : ''}
                    </td>
                    <td className={provider.error ? 'news-warning' : undefined}>
                      {provider.error ?? '—'}
                    </td>
                  </tr>
                ))}
              </DataTable>
            </div>
          )}
        </>}
      </Card>

      <Phase63Workspace
        status={status}
        statusError={statusError}
        statusLoading={statusLoading}
        reloadToken={reloadToken}
        onReloadStatus={() => setReloadToken(previous => previous + 1)}
        categories={categories}
        sentiments={sentiments}
      />

      <Card title="Symbol summary and conflicts">
        <p>
          Heuristic aggregate scores over primary visible events only. Duplicate rows are excluded.
          Scores decay with a 24-hour half-life and are dampened when strong positive and negative
          events coexist; they are not validated probabilities or trading signals.
        </p>
        <div className="news-toolbar">
          <label>Summary window
            <Select value={summaryWindow} onChange={event => setSummaryWindow(Number(event.target.value))}>
              <option value={24}>24 hours</option>
              <option value={72}>72 hours</option>
              <option value={168}>7 days</option>
            </Select>
          </label>
          <span className="news-muted">
            {summaryLoading
              ? 'Loading symbol summary…'
              : summary
                ? `${summary.event_count} primary event(s) in ${summary.window_hours}h window · ${summary.total_symbols ?? summary.symbols.length} symbol(s) matched`
                : ''}
          </span>
        </div>
        {summaryError && <p role="alert" className="news-warning">{summaryError}</p>}
        {summary && <>
          <dl className="news-metric-grid">
            <Metric label="Window events">{summary.event_count}</Metric>
            <Metric
              label="Market net signed score"
              className={(marketSummary?.net_signed_score ?? 0) < 0 ? 'pnl-loss' : (marketSummary?.net_signed_score ?? 0) > 0 ? 'pnl-profit' : undefined}
            >
              {formatSigned(marketSummary?.net_signed_score)}
            </Metric>
            <Metric label="Market conflict">
              {marketSummary?.conflict_detected ? 'detected' : 'none'}
            </Metric>
            <Metric label="Conflicting symbols">{summary.conflicts?.length ?? 0}</Metric>
          </dl>
          {(summary.conflicts?.length ?? 0) > 0 && (
            <div className="news-conflicts" role="status" aria-label="Conflict alerts">
              <strong>Conflicts:</strong>{' '}
              {summary.conflicts?.map(item => (
                <span key={item.symbol} className="news-badge news-badge-warn">
                  {item.symbol}: {item.positive_event_count} positive / {item.negative_event_count} negative ·
                  {' '}net {formatSigned(item.net_signed_score)}
                </span>
              ))}
            </div>
          )}
          {summary.symbols.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Symbol', 'Primary events', 'Positive', 'Negative', 'Net signed score',
                'Gross impact', 'Conflict', 'Heuristic confidence',
              ]}>
                {summary.symbols.map(item => (
                  <tr key={item.symbol} className={item.conflict_detected ? 'news-conflict-row' : undefined}>
                    <td><strong>{item.symbol}</strong></td>
                    <td>{item.event_count}</td>
                    <td>{item.positive_event_count}</td>
                    <td>{item.negative_event_count}</td>
                    <td className={item.net_signed_score < 0 ? 'pnl-loss' : item.net_signed_score > 0 ? 'pnl-profit' : undefined}>
                      {formatSigned(item.net_signed_score)}
                    </td>
                    <td>{formatNumber(item.gross_impact_score)}</td>
                    <td>{item.conflict_detected ? 'detected (0.5x dampening)' : 'none'}</td>
                    <td>{formatNumber(item.heuristic_confidence)}</td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : <p>No symbol-matched primary events are in the selected window.</p>}
          <p className="news-muted">
            Symbol match confidence and heuristic confidence are deterministic rule strengths, not probabilities.
          </p>
        </>}
      </Card>

      <Card title="News feed">
        <p>
          Attribution and link-out only: headlines and excerpts are stripped to bounded plain text
          and shown with source links. External article text is untrusted and never executed.
        </p>
        <form className="news-filters" onSubmit={applyFilters}>
          <InputField
            label="Feed symbol"
            placeholder="e.g. RELIANCE or ITC-EQ"
            value={filters.symbol}
            onChange={event => setFilters(previous => ({ ...previous, symbol: event.target.value }))}
          />
          <label>Feed category
            <Select
              value={filters.category}
              onChange={event => setFilters(previous => ({ ...previous, category: event.target.value }))}
            >
              <option value="">All categories</option>
              {categories.map(category => <option key={category} value={category}>{category}</option>)}
            </Select>
          </label>
          <label>Feed sentiment
            <Select
              value={filters.sentiment}
              onChange={event => setFilters(previous => ({ ...previous, sentiment: event.target.value }))}
            >
              <option value="">All sentiments</option>
              {sentiments.map(sentiment => <option key={sentiment} value={sentiment}>{sentiment}</option>)}
            </Select>
          </label>
          <label>Feed provider
            <Select
              value={filters.provider}
              onChange={event => setFilters(previous => ({ ...previous, provider: event.target.value }))}
            >
              <option value="">All providers</option>
              {enabledProviders.map(provider => (
                <option key={provider.provider_id} value={provider.provider_id}>{provider.name}</option>
              ))}
              <option value="authorized_import">Operator-authorized import</option>
            </Select>
          </label>
          <label>Feed scope
            <Select
              value={filters.scope}
              onChange={event => setFilters(previous => ({ ...previous, scope: event.target.value }))}
            >
              <option value="">All scopes</option>
              {scopes.map(scope => <option key={scope} value={scope}>{scope}</option>)}
            </Select>
          </label>
          <label className="news-check">
            <input
              type="checkbox"
              checked={filters.includeDuplicates}
              onChange={event => setFilters(previous => ({ ...previous, includeDuplicates: event.target.checked }))}
            />
            Include duplicates in feed
          </label>
          <Button type="submit">Apply filters</Button>
          <Button type="button" onClick={resetFilters}>Reset filters</Button>
        </form>
        {feedError && <p role="alert" className="news-warning">{feedError}</p>}
        {feed && <p className="news-muted">
          Showing {feed.count} of {feed.total} stored row(s) · generated {formatIst(feed.generated_at)} ·
          {' '}heuristic scores recomputed at request time · score method {feed.score_method ?? '—'} ·
          {' '}calibrated probability: {String(feed.calibrated_probability ?? false)}
        </p>}
        {feedLoading && !feed && <p role="status">Loading news feed…</p>}
        {feedLoading && feed && <p className="news-muted" role="status">Updating feed…</p>}
        {feed && feed.events.length > 0 ? (
          <div className="news-table-scroll">
            <DataTable columns={[
              'Published (IST)', 'Source', 'Headline and excerpt', 'Category', 'Sentiment',
              'Symbols', 'Signed / impact score', 'Materiality', 'Heuristic conf.', 'Flags', 'Explanation',
            ]}>
              <EventRows events={feed.events} onExplain={eventId => void explainEvent(eventId)} />
            </DataTable>
          </div>
        ) : feed && !feedLoading ? (
          <p>No stored news events match the current filters. Use Refresh news feeds or an authorized import.</p>
        ) : null}
        {feed && feed.events.length === 0 && (feed.total > 0) && (
          <p className="news-muted">Offset {feed.offset} is beyond the available rows.</p>
        )}
      </Card>

      {selectedEventId && (
        <Card title="Event explanation">
          {detailLoading && <p role="status">Loading event explanation…</p>}
          {detailError && <p role="alert" className="news-warning">{detailError}</p>}
          {detail ? <ExplanationPanel detail={detail} /> : (!detailLoading && !detailError && (
            <p className="news-muted">Selected event {selectedEventId}.</p>
          ))}
        </Card>
      )}

      <Card title="Point-in-time news research">
        <h3>Look-ahead-safe research interface</h3>
        <p>
          Read-only point-in-time research. An event is visible only when both publication time and
          first-observed time are at or before the requested as-of time. The effective time is the
          later of publication and first observation; scores decay at as-of; corrections observed
          after as-of are reverted; stored symbol matches are used without applying a later
          instrument universe. Research views never trigger provider network requests.
        </p>
        <form className="news-filters" onSubmit={event => void runResearch(event)}>
          <InputField
            label="Research as-of (local time, sent as explicit UTC offset)"
            type="datetime-local"
            value={researchAsOf}
            onChange={event => setResearchAsOf(event.target.value)}
          />
          <InputField
            label="Research symbol"
            placeholder="e.g. RELIANCE or TCS-EQ"
            value={researchSymbol}
            onChange={event => setResearchSymbol(event.target.value)}
          />
          <label>Research category
            <Select
              value={researchCategory}
              onChange={event => setResearchCategory(event.target.value)}
            >
              <option value="">All categories</option>
              {categories.map(category => <option key={category} value={category}>{category}</option>)}
            </Select>
          </label>
          <InputField
            label="Research horizon (hours, optional)"
            type="number"
            min="1"
            max="8760"
            placeholder="e.g. 72"
            value={researchHorizon}
            onChange={event => setResearchHorizon(event.target.value)}
          />
          <Button type="submit" disabled={researchLoading}>
            {researchLoading ? 'Running research…' : 'Run point-in-time research'}
          </Button>
        </form>
        {researchError && <p role="alert" className="news-warning">{researchError}</p>}
        {researchResult && <>
          <p className="news-status-line">
            As-of {researchResult.as_of} · look-ahead safe {String(researchResult.look_ahead_safe ?? false)} ·
            {' '}read-only {String(researchResult.read_only ?? false)} · triggers provider requests
            {' '}{String(researchResult.triggers_provider_requests ?? false)} · {researchResult.count} visible event(s)
          </p>
          {researchResult.guard && <p className="news-muted">{researchResult.guard}</p>}
          {researchSymbolResult && <>
            <h3>Symbol point-in-time aggregate: {String(researchSymbolResult.symbol ?? researchSymbol.toUpperCase())}</h3>
            <dl className="news-metric-grid">
              <Metric label="Primary events in window">{researchSymbolResult.event_count}</Metric>
              <Metric
                label="Net signed score"
                className={(researchSymbolResult.net_signed_score ?? 0) < 0 ? 'pnl-loss' : (researchSymbolResult.net_signed_score ?? 0) > 0 ? 'pnl-profit' : undefined}
              >
                {formatSigned(researchSymbolResult.net_signed_score)}
              </Metric>
              <Metric label="Conflict">
                {researchSymbolResult.conflict_detected ? 'detected (0.5x dampening)' : 'none'}
              </Metric>
              <Metric label="Heuristic confidence">{formatNumber(researchSymbolResult.heuristic_confidence)}</Metric>
              <Metric label="Known symbol">{String(researchSymbolResult.known_symbol ?? false)}</Metric>
            </dl>
            <p className="news-muted">
              Positive events {researchSymbolResult.positive_event_count} · negative events
              {' '}{researchSymbolResult.negative_event_count} · gross impact
              {' '}{formatNumber(researchSymbolResult.gross_impact_score)} · as-of {researchSymbolResult.as_of}
            </p>
          </>}
          {researchResult.events.length > 0 ? (
            <div className="news-table-scroll">
              <DataTable columns={[
                'Published (IST)', 'First observed (IST)', 'Effective (IST)', 'Source', 'Headline',
                'Category', 'Sentiment', 'Symbols', 'Signed score', 'Revisions reverted',
              ]}>
                <ResearchRows events={researchResult.events} />
              </DataTable>
            </div>
          ) : <p>No events were visible at the requested as-of time with these filters.</p>}
          {!!researchResult.disclosures?.length && <ul className="news-disclosures">
            {researchResult.disclosures.map((line, index) => <li key={index}>{line}</li>)}
          </ul>}
        </>}
      </Card>
    </div>
  );
}
