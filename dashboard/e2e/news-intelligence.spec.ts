import { expect, test, type Page, type Route } from '@playwright/test';

test.describe.configure({ timeout: 90_000 });

const CATALOG = {
  categories: [
    'earnings', 'capital_action', 'orders_contracts', 'mna_stake', 'regulatory_legal',
    'management_board', 'analyst_rating', 'product_operations', 'macro_policy',
    'market_commentary', 'general',
  ],
  sentiments: ['positive', 'negative', 'neutral', 'mixed'],
  scopes: ['company', 'sector', 'market'],
};

const DISCLOSURES = [
  'News intelligence is research context only. News scores never affect PAPER signals, entry/exit rules, risk limits or order placement.',
  'Scores are deterministic heuristics, not validated probabilities, investment advice or trading signals.',
  'External news content is untrusted input. Headlines and summaries are stripped to bounded plain text; links open the original source with attribution.',
  'Only public, free feeds and explicitly authorized imports are accepted. No paid subscriptions, paywall bypass or authenticated scraping is used.',
  'LIVE_AUTO remains disabled and news processing never imports broker credentials, account data or execution journals.',
];

const GUARD =
  'Point-in-time guard: an event is visible only when published_at <= as_of AND first_observed_at <= as_of; '
  + 'effective_time = max(published_at, first_observed_at); corrections observed after as_of are reverted; '
  + 'stored symbol matches are used without applying a later universe; scores decay at as_of.';

const RELIANCE_TITLE = 'Reliance Industries shares jump 5% after strong Q3 results';
const TCS_TITLE = 'TCS wins large order from global bank';

function scores(overrides: Record<string, any> = {}) {
  return {
    method: 'deterministic_heuristic_v1',
    calibrated_probability: false,
    heuristic_only: true,
    as_of: '2026-12-28T16:00:00+00:00',
    effective_time: '2026-12-28T16:00:00+00:00',
    visible_at_as_of: true,
    age_hours: 0,
    recency_decay: 1,
    half_life_hours: 24,
    event: {
      signed_score: 47.84,
      impact_score: 47.84,
      sentiment_score: 0.65,
      materiality: 0.8,
      relevance: 0.92,
      classification_confidence: 0.84,
      visibility: 'visible',
      conflict: false,
    },
    symbols: [
      {
        symbol: 'RELIANCE',
        match_type: 'company_name',
        match_confidence: 0.92,
        matched_text: 'Reliance Industries',
        signed_score: 47.84,
        impact_score: 47.84,
        heuristic_confidence: 0.7728,
        review_required: false,
        components: { classification_confidence: 0.84 },
      },
    ],
    components: [
      { name: 'sentiment_score', value: 0.65, range: '-1..1' },
      { name: 'materiality', value: 0.8, range: '0..1' },
      { name: 'relevance', value: 0.92, range: '0..1' },
      { name: 'recency_decay', value: 1, range: '0..1' },
    ],
    formula: {
      event_signed_score: '100 * sentiment_score * materiality * relevance * recency_decay',
      symbol_signed_score: '100 * sentiment_score * materiality * match_confidence * classification_confidence * recency_decay',
      recency_decay: '0.5 ** (age_hours / half_life_hours)',
      effective_time: 'max(published_at, first_observed_at)',
    },
    disclaimer: 'Deterministic heuristic scores only; not validated probabilities or trading signals.',
    ...overrides,
  };
}

function relianceEvent() {
  return {
    event_id: 'nw_reliance',
    provider_id: 'et_markets',
    source_name: 'Economic Times',
    source_url: 'https://example.com/et-markets-rss',
    external_id: 'et-reliance',
    url: 'https://example.com/news/reliance-q3',
    title: RELIANCE_TITLE,
    summary: 'Net profit rises 12% to Rs 5,000 crore; company beats estimates.',
    published_at: '2026-12-28T15:00:00+00:00',
    published_at_ist: '2026-12-28T20:30:00+05:30',
    published_at_inferred: false,
    published_at_clamped: false,
    first_observed_at: '2026-12-28T16:00:00+00:00',
    first_observed_at_ist: '2026-12-28T21:30:00+05:30',
    effective_time: '2026-12-28T16:00:00+00:00',
    effective_time_ist: '2026-12-28T21:30:00+05:30',
    is_duplicate: false,
    duplicate_of: null,
    duplicate_reason: null,
    scope: 'company',
    category: 'earnings',
    sentiment: 'positive',
    sentiment_score: 0.65,
    materiality: 0.8,
    relevance: 0.92,
    heuristic_confidence: 0.84,
    calibrated_probability: false,
    review_required: false,
    primary_symbol: 'RELIANCE',
    sectors: ['energy'],
    symbols: [
      {
        symbol: 'RELIANCE',
        confidence: 0.92,
        match_type: 'company_name',
        matched_text: 'Reliance Industries',
        review_required: false,
        calibrated_probability: false,
        confidence_basis: 'deterministic rule strength, not a probability',
        explanation: {
          rule: 'company_phrase',
          matched_alias: 'Reliance Industries',
          relationship: 'primary_subject',
          context: 'Reliance Industries shares jump 5% after strong Q3 results',
          notes: ['Unambiguous company phrase matched.'],
        },
      },
    ],
    matches: [],
    scores: scores(),
    classification: { category: 'earnings', sentiment: 'positive', materiality: 0.8, scope: 'company' },
    explanations: {},
    source_meta: {
      attribution: 'Economic Times Markets',
      terms_url: 'https://example.com/et-terms',
      provider_verified_at: '2026-12-28',
    },
    ai: {
      enabled: false,
      attempted: false,
      accepted: false,
      applied_to_scores: false,
      provider: 'null',
      fallback: 'deterministic_heuristics',
      note: 'AI analysis is disabled. Deterministic heuristics remain authoritative.',
    },
    fetched_via: 'provider',
    score_method: 'deterministic_heuristic_v1',
    ruleset: 'news-rules-v1',
    score_disclaimer: 'Deterministic heuristic scores only; not validated probabilities or trading signals.',
  };
}

function tcsEvent() {
  return {
    ...relianceEvent(),
    event_id: 'nw_tcs',
    external_id: 'et-tcs',
    url: 'https://example.com/news/tcs-order',
    title: TCS_TITLE,
    summary: 'Contract worth Rs 1,200 crore.',
    published_at: '2026-12-28T15:15:00+00:00',
    published_at_ist: '2026-12-28T20:45:00+05:30',
    first_observed_at: '2026-12-28T16:00:00+00:00',
    first_observed_at_ist: '2026-12-28T21:30:00+05:30',
    effective_time: '2026-12-28T16:00:00+00:00',
    effective_time_ist: '2026-12-28T21:30:00+05:30',
    category: 'orders_contracts',
    sentiment: 'positive',
    sentiment_score: 0.5,
    materiality: 0.6,
    relevance: 0.86,
    heuristic_confidence: 0.8,
    primary_symbol: 'TCS',
    sectors: ['technology'],
    symbols: [
      {
        symbol: 'TCS',
        confidence: 0.86,
        match_type: 'uppercase_ticker',
        matched_text: 'TCS',
        review_required: false,
        calibrated_probability: false,
        confidence_basis: 'deterministic rule strength, not a probability',
        explanation: {
          rule: 'uppercase_ticker_token',
          context: 'TCS wins large order from global bank',
          notes: ['Uppercase standalone ticker token matched.'],
        },
      },
    ],
    scores: scores({
      event: {
        signed_score: 25.8,
        impact_score: 25.8,
        sentiment_score: 0.5,
        materiality: 0.6,
        relevance: 0.86,
        classification_confidence: 0.8,
        visibility: 'visible',
        conflict: false,
      },
      symbols: [
        {
          symbol: 'TCS',
          match_type: 'uppercase_ticker',
          match_confidence: 0.86,
          matched_text: 'TCS',
          signed_score: 25.8,
          impact_score: 25.8,
          heuristic_confidence: 0.688,
          review_required: false,
          components: { classification_confidence: 0.8 },
        },
      ],
    }),
  };
}

function duplicateEvent() {
  return {
    ...relianceEvent(),
    event_id: 'nw_dup',
    provider_id: 'authorized_import',
    source_name: 'Mint',
    fetched_via: 'import',
    external_id: 'mint-dup',
    url: 'https://example.com/news/reliance-syndicated',
    title: `${RELIANCE_TITLE} (syndicated)`,
    is_duplicate: true,
    duplicate_of: 'nw_reliance',
    duplicate_reason: 'near_duplicate_title',
  };
}

function relianceDetail() {
  const event = relianceEvent();
  return {
    generated_at: '2026-12-28T16:00:00+00:00',
    event: {
      ...event,
      explanations: {
        classification: {
          ruleset: 'news-rules-v1',
          category: {
            scores: { earnings: 0.92, general: 0.05 },
            hits: [{ term: 'results', source: 'title', weight: 0.92 }],
          },
          sentiment: {
            score: 0.65,
            positive_weight: 0.65,
            negative_weight: 0,
            formula: '(positive_weight - negative_weight) / (positive_weight + negative_weight)',
            hits: [{ term: 'beats estimates', polarity: 'positive', source: 'summary', applied_weight: 0.65, negated: false }],
            negation_rule: 'Sentiment terms immediately preceded by a negation cue are recorded but contribute zero weight.',
          },
          materiality: {
            category_base: 0.55,
            keyword_boost: 0.2,
            sentiment_boost: 0.05,
            final: 0.8,
            keyword_hits: [{ term: 'results', boost: 0.2 }],
            formula: 'clamp(category_base + keyword_boost + sentiment_boost, 0.05, 0.95)',
          },
          confidence: {
            combined: 0.84,
            category_component: 0.92,
            sentiment_component: 0.76,
            note: 'Heuristic rule strength, not a validated probability.',
          },
          scope: {
            has_symbol_match: true,
            sector_hits: { energy: 1 },
          },
        },
        matching: {
          guarded_mentions: [
            {
              ticker: 'ITC',
              matched_text: 'itc',
              reason: 'Lowercase short ticker ignored without company name or exchange qualifier.',
              explanation: { required_context: 'Exchange-qualified ticker or full company name.' },
            },
          ],
          note: 'Match confidence is a deterministic rule strength, not a probability.',
        },
        dedupe: {
          reason: null,
          matched_event_id: null,
          matched_title: null,
        },
      },
    },
    duplicates: [duplicateEvent()],
    corrections: [
      {
        correction_id: 'nc_1',
        observed_at: '2026-12-28T16:30:00+00:00',
        source: 'provider',
        changes: { changed_fields: ['summary', 'materiality'] },
      },
    ],
    duplicate_count: 1,
    correction_count: 1,
    disclosures: DISCLOSURES,
  };
}

function makeStatus(overrides: Record<string, any> = {}) {
  return {
    generated_at: '2026-12-28T16:00:00+00:00',
    schema_version: 1,
    ruleset: 'news-rules-v1',
    score_method: 'deterministic_heuristic_v1',
    deterministic_only_capable: true,
    calibrated_probability: false,
    look_ahead_safe_research: true,
    integration: 'research_context_only_not_connected_to_strategy_or_execution',
    enabled_provider_ids: ['et_markets'],
    counts: {
      events: 3,
      primary_events: 2,
      duplicate_events: 1,
      matched_primary_events: 2,
      symbols_matched: 2,
      primary_events_24h: 2,
    },
    providers: [
      {
        provider_id: 'et_markets',
        name: 'Economic Times Markets',
        source_name: 'Economic Times',
        url: 'https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms',
        attribution: 'Economic Times Markets',
        terms_url: 'https://example.com/et-terms',
        verified_at: '2026-12-28',
        verification_note: 'Live-verified 2026-12-28: 50 items with headlines and excerpts.',
        min_interval_seconds: 300,
        max_items: 80,
        enabled: true,
        health: 'healthy',
        last_attempt_at: '2026-12-28T16:00:00+00:00',
        last_success_at: '2026-12-28T16:00:00+00:00',
        last_error: null,
        last_status: 200,
        next_allowed_at: '2026-12-28T16:05:00+00:00',
        cooldown_remaining_seconds: 280,
        consecutive_failures: 0,
        last_item_count: 3,
        last_rejected_count: 0,
        last_truncated_count: 0,
        last_run_id: 'nr_1',
        has_cached_validators: true,
      },
      {
        provider_id: 'mint_markets',
        name: 'Mint Markets',
        source_name: 'Mint',
        enabled: false,
        health: 'disabled',
        last_error: null,
        last_status: null,
        consecutive_failures: 0,
        last_item_count: 0,
      },
    ],
    cooldown: {
      refresh_cooldown_seconds: 60,
      next_refresh_allowed_at: '2026-12-28T16:01:00+00:00',
      remaining_seconds: 30,
      in_progress: false,
    },
    last_run: makeRun(),
    recent_runs: [],
    recent_imports: [],
    settings: { refresh_cooldown_seconds: 60, retention_days: 120 },
    catalog: CATALOG,
    ai: {
      enabled: false,
      attempted: false,
      accepted: false,
      applied_to_scores: false,
      provider: 'null',
      fallback: 'deterministic_heuristics',
      note: 'AI analysis is disabled. Deterministic heuristics remain authoritative.',
      loopback_only: true,
      live_verified: false,
    },
    disclosures: DISCLOSURES,
    ...overrides,
  };
}

function makeRun(overrides: Record<string, any> = {}) {
  return {
    run_id: 'nr_1',
    started_at: '2026-12-28T16:00:00+00:00',
    finished_at: '2026-12-28T16:00:02+00:00',
    trigger: 'dashboard',
    status: 'ok',
    providers: [
      {
        provider_id: 'et_markets',
        name: 'Economic Times Markets',
        source_name: 'Economic Times',
        status: 'ok',
        status_code: 200,
        error_code: null,
        error: null,
        item_count: 3,
        inserted: 2,
        updated: 0,
        unchanged: 0,
        duplicate: 1,
        rejected: 0,
        rejected_total: 0,
        truncated: 0,
        next_allowed_at: '2026-12-28T16:05:00+00:00',
        retry_after_seconds: null,
        duration_ms: 120,
        not_modified: false,
      },
    ],
    fetched_count: 3,
    inserted_count: 2,
    updated_count: 0,
    unchanged_count: 0,
    duplicate_count: 1,
    rejected_count: 0,
    error_count: 0,
    summary: {
      ruleset: 'news-rules-v1',
      score_method: 'deterministic_heuristic_v1',
      enabled_provider_ids: ['et_markets'],
    },
    ...overrides,
  };
}

function makeSummary(overrides: Record<string, any> = {}) {
  const reliance: Record<string, any> = {
    symbol: 'RELIANCE',
    as_of: '2026-12-28T16:00:00+00:00',
    event_count: 2,
    positive_event_count: 1,
    negative_event_count: 1,
    neutral_event_count: 0,
    raw_signed_score_sum: -11.0,
    net_signed_score: -5.5,
    gross_impact_score: 45.2,
    conflict_detected: true,
    conflict_penalty_factor: 0.5,
    heuristic_confidence: 0.78,
    conflicting_event_ids: ['nw_reliance', 'nw_reliance_neg'],
    categories: { earnings: 1, regulatory_legal: 1 },
    latest_event_at: '2026-12-28T15:30:00+00:00',
    calibrated_probability: false,
    known_symbol: true,
  };
  const tcs: Record<string, any> = {
    ...reliance,
    symbol: 'TCS',
    event_count: 1,
    negative_event_count: 0,
    raw_signed_score_sum: 12.5,
    net_signed_score: 12.5,
    gross_impact_score: 12.5,
    conflict_detected: false,
    conflict_penalty_factor: 1,
    heuristic_confidence: 0.8,
    conflicting_event_ids: [],
    categories: { orders_contracts: 1 },
  };
  return {
    generated_at: '2026-12-28T16:00:00+00:00',
    as_of: '2026-12-28T16:00:00+00:00',
    window_hours: 72,
    half_life_hours: 24,
    event_count: 2,
    market: {
      net_signed_score: 7.0,
      event_count: 2,
      conflict_detected: true,
      by_category: { earnings: 1, orders_contracts: 1, regulatory_legal: 1 },
    },
    symbols: [reliance, tcs],
    total_symbols: 2,
    conflicts: [
      {
        symbol: 'RELIANCE',
        net_signed_score: -5.5,
        positive_event_count: 1,
        negative_event_count: 1,
        conflicting_event_ids: ['nw_reliance', 'nw_reliance_neg'],
      },
    ],
    focus: null,
    known_symbols: ['RELIANCE', 'TCS'],
    score_method: 'deterministic_heuristic_v1',
    calibrated_probability: false,
    disclosures: DISCLOSURES,
    ...overrides,
  };
}

async function mockShell(page: Page) {
  await page.route('**/api/report', route => route.fulfill({
    status: 503,
    json: { detail: 'No paper report available yet.' },
  }));
  await page.route('**/api/dashboard/paper', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { config: null } });
      return;
    }
    await route.fulfill({ json: route.request().postDataJSON() });
  });
  await page.route('**/api/session**', route => route.fulfill({
    json: { enabled: false, state: 'idle', paused: false, error: null },
  }));
}

function trackHeader(route: Route, invalidHeaders: string[]) {
  if (route.request().headers()['x-night-trader-dashboard'] !== '1') {
    invalidHeaders.push(`${route.request().method()} ${route.request().url()}`);
  }
}

test('news intelligence dashboard renders providers, metrics, feed filters, explanation, summary and point-in-time research', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];
  const unexpectedRequests: string[] = [];
  const feedRequests: string[] = [];
  const summaryRequests: string[] = [];
  const researchRequests: string[] = [];
  const symbolRequests: string[] = [];
  const detailRequests: string[] = [];
  const refreshHeaders: Record<string, string>[] = [];
  let refreshCalls = 0;
  let statusCalls = 0;
  let feedState = [relianceEvent(), tcsEvent()];

  let statusState = makeStatus();
  const refreshedStatus = makeStatus({
    generated_at: '2026-12-28T16:01:00+00:00',
    counts: {
      events: 4,
      primary_events: 3,
      duplicate_events: 1,
      matched_primary_events: 3,
      symbols_matched: 3,
      primary_events_24h: 3,
    },
    cooldown: {
      refresh_cooldown_seconds: 60,
      next_refresh_allowed_at: '2026-12-28T16:02:00+00:00',
      remaining_seconds: 60,
      in_progress: false,
    },
    last_run: makeRun({ run_id: 'nr_2', started_at: '2026-12-28T16:01:00+00:00', fetched_count: 2, inserted_count: 1, duplicate_count: 0 }),
  });

  await page.route('**/api/news/**', async route => {
    trackHeader(route, invalidHeaders);
    const request = route.request();
    const method = request.method();
    const url = new URL(request.url());
    const path = url.pathname;

    if (path === '/api/news/status' && method === 'GET') {
      statusCalls += 1;
      await route.fulfill({ json: statusState });
      return;
    }
    if (path === '/api/news/feed' && method === 'GET') {
      feedRequests.push(`${path}${url.search}`);
      const symbol = url.searchParams.get('symbol');
      const category = url.searchParams.get('category');
      const sentiment = url.searchParams.get('sentiment');
      const scope = url.searchParams.get('scope');
      const provider = url.searchParams.get('provider_id');
      const includeDuplicates = url.searchParams.get('include_duplicates') === 'true';
      let rows = [...feedState];
      if (includeDuplicates) rows = [...rows, duplicateEvent()];
      if (symbol) {
        const normalized = symbol.toUpperCase().replace(/-EQ$/, '').replace('.NS', '').replace('.BO', '');
        rows = rows.filter(event => event.primary_symbol === normalized);
      }
      if (category) rows = rows.filter(event => event.category === category);
      if (sentiment) rows = rows.filter(event => event.sentiment === sentiment);
      if (scope) rows = rows.filter(event => event.scope === scope);
      if (provider) rows = rows.filter(event => event.provider_id === provider);
      await route.fulfill({
        json: {
          generated_at: '2026-12-28T16:00:00+00:00',
          as_of: '2026-12-28T16:00:00+00:00',
          filters: {
            symbol: symbol ? symbol.toUpperCase() : null,
            category: category ?? null,
            sentiment: sentiment ?? null,
            provider_id: provider ?? null,
            scope: scope ?? null,
            include_duplicates: includeDuplicates,
            since: null,
            until: null,
          },
          count: rows.length,
          total: rows.length,
          limit: Number(url.searchParams.get('limit') ?? '100'),
          offset: 0,
          events: rows,
          catalog: CATALOG,
          score_method: 'deterministic_heuristic_v1',
          calibrated_probability: false,
          disclosures: DISCLOSURES,
        },
      });
      return;
    }
    const detailMatch = path.match(/^\/api\/news\/events\/([^/]+)$/);
    if (detailMatch && method === 'GET') {
      const eventId = decodeURIComponent(detailMatch[1]);
      detailRequests.push(eventId);
      if (eventId === 'nw_reliance') {
        await route.fulfill({ json: relianceDetail() });
        return;
      }
      await route.fulfill({ status: 404, json: { detail: 'News event not found.' } });
      return;
    }
    if (path === '/api/news/summary' && method === 'GET') {
      summaryRequests.push(`${path}${url.search}`);
      const windowHours = Number(url.searchParams.get('window_hours') ?? '72');
      const base = makeSummary();
      await route.fulfill({
        json: {
          ...base,
          window_hours: windowHours,
          event_count: windowHours === 24 ? 1 : base.event_count,
        },
      });
      return;
    }
    if (path === '/api/news/refresh' && method === 'POST') {
      refreshCalls += 1;
      refreshHeaders.push(request.headers());
      if (refreshCalls === 1) {
        const run = makeRun({
          run_id: 'nr_2',
          started_at: '2026-12-28T16:01:00+00:00',
          finished_at: '2026-12-28T16:01:01+00:00',
          fetched_count: 2,
          inserted_count: 1,
          duplicate_count: 0,
        });
        statusState = refreshedStatus;
        feedState = [...feedState, { ...tcsEvent(), event_id: 'nw_infy', title: 'Infosys shares fall after weak guidance', primary_symbol: 'INFY', category: 'earnings', sentiment: 'negative', sentiment_score: -0.4, symbols: [], scores: scores() }];
        await route.fulfill({ json: { run, status: statusState } });
        return;
      }
      await route.fulfill({
        status: 429,
        headers: { 'Retry-After': '42' },
        json: { detail: 'News refresh is cooling down.' },
      });
      return;
    }
    if (path === '/api/news/research/events' && method === 'GET') {
      researchRequests.push(`${path}${url.search}`);
      const asOf = url.searchParams.get('as_of');
      const symbol = url.searchParams.get('symbol');
      const category = url.searchParams.get('category');
      const horizon = url.searchParams.get('horizon_hours');
      const visible = symbol === 'RELIANCE-EQ' || !symbol ? [relianceEvent()] : [];
      await route.fulfill({
        json: {
          as_of: asOf,
          look_ahead_safe: true,
          read_only: true,
          triggers_provider_requests: false,
          guard: GUARD,
          filters: {
            symbol: symbol ?? null,
            category: category ?? null,
            horizon_hours: horizon ? Number(horizon) : null,
            include_duplicates: false,
            limit: 100,
          },
          count: visible.length,
          total_matching: visible.length,
          counts_by_symbol: visible.length ? { RELIANCE: 1 } : {},
          events: visible.map(event => ({
            ...event,
            as_of: asOf,
            visible_at_as_of: true,
            corrections_applied: 1,
            look_ahead_safe: true,
            source_meta: undefined,
            external_id: undefined,
            published_at_raw: undefined,
          })),
          score_method: 'deterministic_heuristic_v1',
          calibrated_probability: false,
          disclosure: 'Point-in-time research only.',
          disclosures: DISCLOSURES,
          integration: 'research_context_only_not_connected_to_strategy_or_execution',
        },
      });
      return;
    }
    const symbolMatch = path.match(/^\/api\/news\/research\/symbols\/([^/]+)$/);
    if (symbolMatch && method === 'GET') {
      symbolRequests.push(`${path}${url.search}`);
      const requested = decodeURIComponent(symbolMatch[1]).toUpperCase().replace(/-EQ$/, '');
      const known = requested === 'RELIANCE';
      await route.fulfill({
        json: {
          symbol: requested,
          as_of: url.searchParams.get('as_of'),
          known_symbol: known,
          event_count: known ? 1 : 0,
          positive_event_count: known ? 1 : 0,
          negative_event_count: 0,
          neutral_event_count: 0,
          raw_signed_score_sum: known ? 47.84 : 0,
          net_signed_score: known ? 47.84 : 0,
          gross_impact_score: known ? 47.84 : 0,
          conflict_detected: false,
          conflict_penalty_factor: 1,
          heuristic_confidence: known ? 0.8 : 0,
          calibrated_probability: false,
          disclosures: DISCLOSURES,
        },
      });
      return;
    }
    unexpectedRequests.push(`${method} ${path}`);
    await route.fulfill({ status: 404, json: { detail: `Unexpected request ${method} ${path}` } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'News Intelligence' }).click();
  await expect(page.getByRole('heading', { name: 'NEWS INTELLIGENCE' })).toBeVisible();

  const overview = page.getByRole('region', { name: 'News Intelligence' });
  const providers = page.getByRole('region', { name: 'Provider health' });
  const summaryRegion = page.getByRole('region', { name: 'Symbol summary and conflicts' });
  const feedRegion = page.getByRole('region', { name: 'News feed' });
  const researchRegion = page.getByRole('region', { name: 'Point-in-time news research' });
  const refreshStatus = page.locator('[aria-label="Refresh status"]');

  // Overview: disclosures, deterministic status, cooldown, metrics and AI policy.
  await expect(overview).toContainText('News intelligence is research context only. News scores never affect PAPER signals, entry/exit rules, risk limits or order placement.');
  await expect(overview).toContainText('Scores are deterministic heuristics, not validated probabilities, investment advice or trading signals.');
  await expect(overview).toContainText('LIVE_AUTO remains disabled and news processing never imports broker credentials, account data or execution journals.');
  await expect(overview).toContainText('Deterministic ruleset news-rules-v1');
  await expect(overview).toContainText('Score method deterministic_heuristic_v1');
  await expect(overview).toContainText('Calibrated probability: false');
  await expect(overview).toContainText('AI: disabled (deterministic only)');
  await expect(overview).toContainText('Refresh cooldown 60s · next refresh allowed in 30s');
  const overviewMetric = (label: string) => overview.locator('.ui-metric', { hasText: label }).locator('dd');
  await expect(overviewMetric('Primary events')).toHaveText('2');
  await expect(overviewMetric('Events (24h)')).toHaveText('2');
  await expect(overviewMetric('Symbol-matched')).toHaveText('2');
  await expect(overviewMetric('Symbols covered')).toHaveText('2');
  await expect(overviewMetric('Duplicate rows')).toHaveText('1');
  await expect(overviewMetric('All stored rows')).toHaveText('3');
  await expect(overview).toContainText('AI analysis is disabled. Deterministic heuristics remain authoritative.');

  // Provider health: enabled providers, attribution, cached validators and latest run.
  await expect(providers).toContainText('Economic Times Markets');
  await expect(providers).toContainText('et_markets · Economic Times');
  await expect(providers).toContainText('Live-verified 2026-12-28: 50 items with headlines and excerpts.');
  const providerRow = providers.locator('tbody tr', { hasText: 'Economic Times Markets' }).first();
  await expect(providerRow).toContainText('healthy');
  await expect(providerRow).toContainText('200');
  await expect(providerRow).toContainText('3');
  await expect(providerRow).toContainText('Economic Times Markets');
  await expect(providerRow.getByRole('link', { name: 'terms' }))
    .toHaveAttribute('rel', 'noopener noreferrer');
  await expect(providers).not.toContainText('Mint Markets');
  await expect(providers).toContainText('Latest refresh run');
  await expect(providers).toContainText('status ok · fetched 3 · inserted 2 · updated 0 · unchanged 0 · duplicates 1 · rejected 0 · errors 0');
  const runRow = providers.locator('tr', { hasText: 'Economic Times Markets' }).last();
  await expect(runRow).toContainText('ok');
  await expect(runRow).toContainText('200');

  // Symbol summary: conflict banner, dampening and window switching.
  await expect(summaryRegion).toContainText('2 primary event(s) in 72h window · 2 symbol(s) matched');
  const summaryMetric = (label: string) => summaryRegion.locator('.news-metric-grid .ui-metric', { hasText: label }).locator('dd');
  await expect(summaryMetric('Window events')).toHaveText('2');
  await expect(summaryMetric('Market net signed score')).toHaveText('+7.00');
  await expect(summaryMetric('Market conflict')).toHaveText('detected');
  await expect(summaryMetric('Conflicting symbols')).toHaveText('1');
  const conflictAlerts = summaryRegion.getByLabel('Conflict alerts');
  await expect(conflictAlerts).toContainText('RELIANCE: 1 positive / 1 negative · net -5.50');
  const relianceRow = summaryRegion.locator('tbody tr', { hasText: 'RELIANCE' });
  await expect(relianceRow).toContainText('detected (0.5x dampening)');
  await expect(relianceRow).toContainText('-5.50');
  const tcsSummaryRow = summaryRegion.locator('tbody tr', { hasText: 'TCS' });
  await expect(tcsSummaryRow).toContainText('none');
  await expect(tcsSummaryRow).toContainText('+12.50');
  await summaryRegion.getByLabel('Summary window').selectOption('24');
  await expect(summaryRegion).toContainText('1 primary event(s) in 24h window');
  await expect.poll(() => summaryRequests.some(url => url.includes('window_hours=24'))).toBe(true);

  // News feed: attribution link-out, rows and filters round-trip through the API.
  await expect(feedRegion).toContainText('Showing 2 of 2 stored row(s)');
  await expect(feedRegion).toContainText('calibrated probability: false');
  const relianceLink = feedRegion.getByRole('link', { name: RELIANCE_TITLE });
  await expect(relianceLink).toHaveAttribute('href', 'https://example.com/news/reliance-q3');
  await expect(relianceLink).toHaveAttribute('target', '_blank');
  await expect(relianceLink).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(feedRegion).toContainText('Net profit rises 12% to Rs 5,000 crore; company beats estimates.');
  await expect(feedRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('earnings');
  await expect(feedRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('RELIANCE');
  await expect(feedRegion.locator('tbody tr', { hasText: TCS_TITLE })).toContainText('orders_contracts');
  await expect(feedRegion.locator('tbody tr', { hasText: TCS_TITLE })).toContainText('TCS');
  expect(feedRequests[0]).toContain('limit=100');

  await feedRegion.getByLabel('Feed symbol').fill('reliance-eq');
  await feedRegion.getByLabel('Feed category').selectOption('earnings');
  await feedRegion.getByRole('button', { name: 'Apply filters' }).click();
  await expect(feedRegion).toContainText('Showing 1 of 1 stored row(s)');
  await expect(feedRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toBeVisible();
  await expect(feedRegion.locator('tbody tr', { hasText: TCS_TITLE })).toHaveCount(0);
  await expect.poll(() => feedRequests.some(url => url.includes('symbol=reliance-eq') && url.includes('category=earnings'))).toBe(true);

  await feedRegion.getByRole('button', { name: 'Reset filters' }).click();
  await expect(feedRegion).toContainText('Showing 2 of 2 stored row(s)');
  await feedRegion.getByLabel('Include duplicates in feed').check();
  await feedRegion.getByRole('button', { name: 'Apply filters' }).click();
  await expect(feedRegion).toContainText('Showing 3 of 3 stored row(s)');
  const duplicateRow = feedRegion.locator('tbody tr', { hasText: '(syndicated)' });
  await expect(duplicateRow).toContainText('grouped coverage');
  await expect.poll(() => feedRequests.some(url => url.includes('include_duplicates=true'))).toBe(true);
  await feedRegion.getByRole('button', { name: 'Reset filters' }).click();
  await expect(feedRegion).toContainText('Showing 2 of 2 stored row(s)');

  // Explanation panel: classification, matching, scoring, AI and provenance evidence.
  await feedRegion.getByRole('button', { name: 'Explain event nw_reliance' }).click();
  const explanationRegion = page.getByRole('region', { name: 'Event explanation' });
  await expect(explanationRegion).toBeVisible();
  await expect(explanationRegion).toContainText(RELIANCE_TITLE);
  await expect(explanationRegion).toContainText('Event nw_reliance · Economic Times · attribution Economic Times Markets · source terms');
  await expect(explanationRegion.getByRole('link', { name: 'source terms' })).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(explanationRegion).toContainText('Published:');
  await expect(explanationRegion).toContainText('First observed:');
  await expect(explanationRegion).toContainText('Effective:');
  await expect(explanationRegion).toContainText('Category earnings · Sentiment positive · Scope company · Sectors energy');
  await expect(explanationRegion).toContainText('Category scores: earnings=0.920, general=0.050');
  await expect(explanationRegion).toContainText('Category hits: results (title, weight 0.92)');
  await expect(explanationRegion).toContainText('Sentiment: score +0.6500 · positive weight 0.650 · negative weight 0.000');
  await expect(explanationRegion).toContainText('Sentiment hits: beats estimates (positive, summary, applied 0.65)');
  await expect(explanationRegion).toContainText('Negation rule: Sentiment terms immediately preceded by a negation cue are recorded but contribute zero weight.');
  await expect(explanationRegion).toContainText('Materiality: base 0.550 · keyword boost 0.200 · sentiment boost 0.050 · final 0.800 · keywords results (+0.2)');
  await expect(explanationRegion).toContainText('Heuristic confidence: 0.8400 (category 0.9200, sentiment 0.7600) · Heuristic rule strength, not a validated probability.');
  await expect(explanationRegion).toContainText('Business sentiment, price and risk');
  await expect(explanationRegion).toContainText('(syndicated)');
  await expect(explanationRegion).toContainText('Scope reason: symbol match true · sector hits {"energy":1}');
  await expect(explanationRegion).toContainText('RELIANCE · primary subject · company_name · confidence 0.92 · matched "Reliance Industries" · rule company_phrase');
  await expect(explanationRegion).toContainText('(deterministic rule strength, not a probability)');
  await expect(explanationRegion).toContainText('Guarded ambiguous mentions (not assigned)');
  await expect(explanationRegion).toContainText('ITC · matched "itc" · Lowercase short ticker ignored without company name or exchange qualifier. · required context: Exchange-qualified ticker or full company name.');
  await expect(explanationRegion).toContainText('Event signed score +47.84 · impact 47.84 · age 0.00h · decay 1.0000 · half-life 24h · visible at as-of true');
  await expect(explanationRegion).toContainText('Formula: 100 * sentiment_score * materiality * relevance * recency_decay');
  await expect(explanationRegion).toContainText('Per-symbol: 100 * sentiment_score * materiality * match_confidence * classification_confidence * recency_decay');
  await expect(explanationRegion).toContainText('RELIANCE: signed +47.84 · impact 47.84 · match confidence 0.92 × classification confidence 0.84 = heuristic confidence 0.77');
  await expect(explanationRegion).toContainText('Deterministic heuristic scores only; not validated probabilities or trading signals.');
  await expect(explanationRegion).toContainText('AI analysis is disabled. Deterministic heuristics remain authoritative.');
  await expect(explanationRegion).toContainText('Duplicate: false · reason — · matched event —');
  await expect(explanationRegion).toContainText('Related sources 1 · recorded corrections 1');
  await expect(explanationRegion).toContainText('changed fields: summary, materiality');
  await expect(explanationRegion).toContainText('External news content is untrusted input.');
  expect(detailRequests).toContain('nw_reliance');

  // Refresh: explicit POST with dashboard/origin headers, reloads data, then surfaces 429 cooldown.
  await page.getByRole('button', { name: 'Refresh news feeds' }).click();
  await expect(refreshStatus).toContainText('Refresh ok: fetched 2, inserted 1, updated 0, unchanged 0, duplicates 0, rejected 0, errors 0.');
  await expect(overviewMetric('Primary events')).toHaveText('3');
  await expect(overview).toContainText('Refresh cooldown 60s · next refresh allowed in 60s');
  await expect.poll(() => statusCalls).toBeGreaterThan(1);
  expect(refreshHeaders).toHaveLength(1);
  expect(refreshHeaders[0]['x-night-trader-dashboard']).toBe('1');
  expect(refreshHeaders[0].origin).toBeTruthy();

  await page.getByRole('button', { name: 'Refresh news feeds' }).click();
  await expect(refreshStatus).toContainText('News refresh is cooling down. Retry-After: 42s.');
  expect(refreshHeaders).toHaveLength(2);

  // Point-in-time research: validation, event query and symbol aggregate.
  await researchRegion.getByLabel('Research symbol').fill('reliance-eq');
  await researchRegion.getByLabel('Research category').selectOption('earnings');
  await researchRegion.getByLabel('Research horizon (hours, optional)').fill('24');
  await researchRegion.getByLabel('Research as-of (local time, sent as explicit UTC offset)').fill('');
  await researchRegion.getByRole('button', { name: 'Run point-in-time research' }).click();
  await expect(researchRegion.getByRole('alert')).toContainText('Enter an as-of timestamp.');
  expect(researchRequests).toHaveLength(0);

  await researchRegion.getByLabel('Research as-of (local time, sent as explicit UTC offset)').fill('2026-12-28T21:30');
  await researchRegion.getByRole('button', { name: 'Run point-in-time research' }).click();
  await expect(researchRegion).toContainText('look-ahead safe true · read-only true · triggers provider requests false · 1 visible event(s)');
  await expect(researchRegion).toContainText(GUARD);
  await expect(researchRegion).toContainText('Symbol point-in-time aggregate: RELIANCE');
  const researchMetric = (label: string) => researchRegion.locator('.news-metric-grid .ui-metric', { hasText: label }).locator('dd');
  await expect(researchMetric('Primary events in window')).toHaveText('1');
  await expect(researchMetric('Net signed score')).toHaveText('+47.84');
  await expect(researchMetric('Conflict')).toHaveText('none');
  await expect(researchMetric('Heuristic confidence')).toHaveText('0.80');
  await expect(researchMetric('Known symbol')).toHaveText('true');
  await expect(researchRegion).toContainText('Positive events 1 · negative events 0 · gross impact 47.84');
  await expect(researchRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('RELIANCE');
  await expect(researchRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('earnings');
  await expect(researchRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('+47.84');
  await expect(researchRegion.locator('tbody tr', { hasText: RELIANCE_TITLE })).toContainText('1');
  await expect(researchRegion).toContainText('Point-in-time guard: an event is visible only when published_at <= as_of AND first_observed_at <= as_of');
  expect(researchRequests).toHaveLength(1);
  expect(researchRequests[0]).toMatch(/as_of=\d{4}-\d{2}-\d{2}T\d{2}%3A\d{2}%3A\d{2}\.\d{3}Z/);
  expect(researchRequests[0]).toContain('symbol=RELIANCE-EQ');
  expect(researchRequests[0]).toContain('category=earnings');
  expect(researchRequests[0]).toContain('horizon_hours=24');
  expect(symbolRequests).toHaveLength(1);
  expect(symbolRequests[0]).toContain('/api/news/research/symbols/RELIANCE-EQ');
  expect(symbolRequests[0]).toContain('window_hours=24');
  expect(symbolRequests[0]).toContain('as_of=');

  expect(invalidHeaders).toEqual([]);
  expect(unexpectedRequests).toEqual([]);
  expect(refreshCalls).toBe(2);
});

test('news intelligence empty state and local AI configuration stay explicit', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];
  const unexpectedRequests: string[] = [];

  const emptyStatus = makeStatus({
    enabled_provider_ids: [],
    counts: {
      events: 0,
      primary_events: 0,
      duplicate_events: 0,
      matched_primary_events: 0,
      symbols_matched: 0,
      primary_events_24h: 0,
    },
    providers: [
      {
        provider_id: 'et_markets',
        name: 'Economic Times Markets',
        source_name: 'Economic Times',
        enabled: false,
        health: 'disabled',
        last_error: null,
        last_status: null,
        consecutive_failures: 0,
        last_item_count: 0,
      },
    ],
    cooldown: {
      refresh_cooldown_seconds: 60,
      next_refresh_allowed_at: '2026-12-28T15:59:00+00:00',
      remaining_seconds: 0,
      in_progress: false,
    },
    last_run: null,
    recent_runs: [],
    recent_imports: [],
    ai: {
      enabled: true,
      attempted: false,
      accepted: false,
      applied_to_scores: false,
      provider: 'local_http_ollama_compatible',
      model: 'qwen2.5:3b',
      fallback: 'deterministic_heuristics',
      note: 'AI analysis is optional and supplementary. Deterministic heuristics remain authoritative.',
      loopback_only: true,
      live_verified: false,
    },
  });

  await page.route('**/api/news/**', async route => {
    trackHeader(route, invalidHeaders);
    const request = route.request();
    const method = request.method();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === '/api/news/status' && method === 'GET') {
      await route.fulfill({ json: emptyStatus });
      return;
    }
    if (path === '/api/news/feed' && method === 'GET') {
      await route.fulfill({
        json: {
          generated_at: '2026-12-28T16:00:00+00:00',
          as_of: '2026-12-28T16:00:00+00:00',
          filters: {},
          count: 0,
          total: 0,
          limit: 100,
          offset: 0,
          events: [],
          catalog: CATALOG,
          score_method: 'deterministic_heuristic_v1',
          calibrated_probability: false,
          disclosures: DISCLOSURES,
        },
      });
      return;
    }
    if (path === '/api/news/summary' && method === 'GET') {
      await route.fulfill({
        json: {
          generated_at: '2026-12-28T16:00:00+00:00',
          as_of: '2026-12-28T16:00:00+00:00',
          window_hours: 72,
          half_life_hours: 24,
          event_count: 0,
          market: { net_signed_score: 0, event_count: 0, conflict_detected: false, by_category: {} },
          symbols: [],
          total_symbols: 0,
          conflicts: [],
          focus: null,
          known_symbols: [],
          score_method: 'deterministic_heuristic_v1',
          calibrated_probability: false,
          disclosures: DISCLOSURES,
        },
      });
      return;
    }
    if (path === '/api/news/research/events' && method === 'GET') {
      await route.fulfill({
        json: {
          as_of: url.searchParams.get('as_of'),
          look_ahead_safe: true,
          read_only: true,
          triggers_provider_requests: false,
          guard: GUARD,
          filters: { symbol: null, category: null, horizon_hours: null, include_duplicates: false, limit: 100 },
          count: 0,
          total_matching: 0,
          counts_by_symbol: {},
          events: [],
          score_method: 'deterministic_heuristic_v1',
          calibrated_probability: false,
          disclosures: DISCLOSURES,
          integration: 'research_context_only_not_connected_to_strategy_or_execution',
        },
      });
      return;
    }
    unexpectedRequests.push(`${method} ${path}`);
    await route.fulfill({ status: 404, json: { detail: `Unexpected request ${method} ${path}` } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'News Intelligence' }).click();
  const overview = page.getByRole('region', { name: 'News Intelligence' });
  const providers = page.getByRole('region', { name: 'Provider health' });
  const summaryRegion = page.getByRole('region', { name: 'Symbol summary and conflicts' });
  const feedRegion = page.getByRole('region', { name: 'News feed' });
  const researchRegion = page.getByRole('region', { name: 'Point-in-time news research' });

  await expect(overview).toContainText('AI: local_http_ollama_compatible (qwen2.5:3b)');
  await expect(overview).toContainText('refresh available now');
  await expect(overview.locator('.ui-metric', { hasText: 'Primary events' }).locator('dd')).toHaveText('0');
  await expect(overview).toContainText('AI analysis is optional and supplementary. Deterministic heuristics remain authoritative.');
  await expect(overview).toContainText('AI output is never applied to scores.');
  await expect(overview).toContainText('Local AI endpoint not live-verified; mock-tested only.');

  await expect(providers).toContainText('No public providers enabled (NIGHT_TRADER_NEWS_PROVIDERS may be set to none).');
  await expect(providers).not.toContainText('Latest refresh run');

  await expect(summaryRegion).toContainText('0 primary event(s) in 72h window · 0 symbol(s) matched');
  await expect(summaryRegion).toContainText('No symbol-matched primary events are in the selected window.');
  await expect(summaryRegion.locator('.ui-metric', { hasText: 'Window events' }).locator('dd')).toHaveText('0');

  await expect(feedRegion).toContainText('Showing 0 of 0 stored row(s)');
  await expect(feedRegion).toContainText('No stored news events match the current filters. Use Refresh news feeds or an authorized import.');

  await researchRegion.getByLabel('Research as-of (local time, sent as explicit UTC offset)').fill('2026-12-28T21:30');
  await researchRegion.getByRole('button', { name: 'Run point-in-time research' }).click();
  await expect(researchRegion).toContainText('look-ahead safe true · read-only true · triggers provider requests false · 0 visible event(s)');
  await expect(researchRegion).toContainText('No events were visible at the requested as-of time with these filters.');
  await expect(researchRegion).not.toContainText('Symbol point-in-time aggregate');

  expect(invalidHeaders).toEqual([]);
  expect(unexpectedRequests).toEqual([]);
});

test('news intelligence surfaces unavailable API responses without fabricating data', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];

  await page.route('**/api/news/**', async route => {
    trackHeader(route, invalidHeaders);
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === '/api/news/refresh' && request.method() === 'POST') {
      await route.fulfill({
        status: 503,
        json: { detail: 'The news intelligence request could not be completed.' },
      });
      return;
    }
    if (path === '/api/news/research/events') {
      await route.fulfill({
        status: 422,
        json: { detail: 'as_of must include an explicit UTC offset.' },
      });
      return;
    }
    await route.fulfill({
      status: 503,
      json: { detail: 'News storage is temporarily unavailable.' },
    });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'News Intelligence' }).click();
  const overview = page.getByRole('region', { name: 'News Intelligence' });
  const providers = page.getByRole('region', { name: 'Provider health' });
  const summaryRegion = page.getByRole('region', { name: 'Symbol summary and conflicts' });
  const feedRegion = page.getByRole('region', { name: 'News feed' });
  const researchRegion = page.getByRole('region', { name: 'Point-in-time news research' });

  await expect(overview.getByRole('alert')).toContainText('Status unavailable: News storage is temporarily unavailable.');
  await expect(overview.getByText('Loading news status…')).toHaveCount(0);
  await expect(providers.getByText('Provider health unavailable: News storage is temporarily unavailable.')).toBeVisible();
  await expect(providers.locator('tbody tr')).toHaveCount(0);
  await expect(summaryRegion.getByRole('alert')).toContainText('News storage is temporarily unavailable.');
  await expect(summaryRegion).not.toContainText('Window events');
  await expect(feedRegion.getByRole('alert')).toContainText('News storage is temporarily unavailable.');
  await expect(feedRegion).not.toContainText('Showing 0 of 0 stored row(s).');

  await page.getByRole('button', { name: 'Refresh news feeds' }).click();
  await expect(page.locator('[aria-label="Refresh status"]'))
    .toContainText('The news intelligence request could not be completed.');

  await researchRegion.getByLabel('Research as-of (local time, sent as explicit UTC offset)').fill('2026-12-28T21:30');
  await researchRegion.getByRole('button', { name: 'Run point-in-time research' }).click();
  await expect(researchRegion.getByRole('alert')).toContainText('as_of must include an explicit UTC offset.');
  await expect(researchRegion).not.toContainText('Point-in-time guard:');

  expect(invalidHeaders).toEqual([]);
});
