import { expect, test, type Page, type Route } from '@playwright/test';

test.describe.configure({ timeout: 90_000 });

function factor(name: string, available: boolean, overrides: Record<string, any> = {}) {
  return {
    name,
    available,
    value: available ? 1.0 : null,
    score: available ? 70.0 : null,
    weight: 0.2,
    note: available ? `${name} evidence present (fixture).` : `${name} evidence unavailable (fixture).`,
    ...overrides,
  };
}

function candidate(symbol: string, overrides: Record<string, any> = {}) {
  return {
    symbol,
    token: `tok-${symbol}`,
    name: `${symbol} Ltd`,
    eligible: true,
    eligible_reason: null,
    selected: true,
    rank: 1,
    score: 71.5,
    factors: {
      liquidity: factor('liquidity', true),
      trend_strength: factor('trend_strength', true),
      volatility_fit: factor('volatility_fit', true),
      intraday_movement: factor('intraday_movement', false),
      opening_range: factor('opening_range', false),
      risk_adjusted: factor('risk_adjusted', true),
      cost_efficiency: factor('cost_efficiency', true),
      data_quality: factor('data_quality', true),
      market_direction: factor('market_direction', false),
      sector_strength: factor('sector_strength', false),
    },
    rejection_reason: null,
    data_freshness: {
      daily: '2026-12-17',
      intraday: null,
      quote: null,
      quote_age_seconds: null,
      daily_session_age: 1,
      daily_freshness_status: 'fresh',
    },
    estimated_costs: {
      reference_price_inr: 8.05,
      quantity_available: 12,
      round_trip_fees_inr: 0.05,
      spread_paise: null,
      budget_utilization: 0.97,
    },
    risk_indicators: { atr_pct: 0.019, volatility: 0.011, rsi: 55.2, spread_bps: null },
    missing_information: ['Quote provider not configured.', 'Intraday candle provider not configured.'],
    strategy_fit: {
      opening_range: {
        strategy: 'opening_range', suitable: null,
        reason: 'Unknown without intraday candles.', missing: ['intraday_candles'],
      },
      momentum: {
        strategy: 'momentum', suitable: true,
        reason: 'Close above EMA20, RSI 55.2; momentum evaluation possible.', missing: [],
      },
      vwap: {
        strategy: 'vwap', suitable: null,
        reason: 'Unknown without intraday candles.', missing: ['intraday_candles'],
      },
    },
    quantity_available: 12,
    ...overrides,
  };
}

function snapshotFixture(budget: string) {
  const selected = [candidate('CHEAP-EQ')];
  const rejected: any[] = [
    candidate('RICH-EQ', {
      eligible: false, selected: false, rank: 0, score: null,
      rejection_reason: 'Budget below one share plus modeled costs (fixture).',
      missing_information: [],
    }),
  ];
  return {
    as_of: '2026-12-18',
    generated_at: '2026-12-18T10:00:00+00:00',
    budget_inr: budget,
    master_total: 2000,
    eligible_total: 1800,
    evaluated: 1800,
    selected_count: selected.length,
    rejected_count: rejected.length,
    selected,
    rejected,
    missing_data_counts: { quote_missing: 1800, intraday_missing: 1800 },
    provider_stats: { failures: 0, quotes: { calls: 0, failures: 0, budget: 0, disabled: false, last_error: null } },
    market_direction: null,
    sector_strength: null,
    no_suitable_stocks: false,
    outcome: 'CANDIDATES SELECTED',
    disclosures: [
      'PAPER research only. No orders are placed and no broker is contacted by this scanner.',
      'Ranking scores are 0-100 composite indices used to order candidates; they are not probabilities of profit.',
    ],
    baseline_comparison: {
      baseline_symbols: ['HDFCBANK-EQ'],
      baseline_size: 1,
      selected_symbols: selected.map(item => item.symbol),
      selected_size: selected.length,
      overlap: [],
      dynamic_only: selected.map(item => item.symbol),
      baseline_only: ['HDFCBANK-EQ'],
      note: 'Comparison of selections only. The baseline watchlist, trades, positions, risk limits and orders are unchanged by this shadow evaluation.',
    },
    coverage_report: {
      total_master_instruments: 2471,
      eligible_instruments: 2400,
      instruments_with_historical_evidence: 40,
      instruments_with_fresh_historical_evidence: 36,
      instruments_actually_scored: 30,
      instruments_missing_data: 2360,
      instruments_excluded_stale_evidence: 4,
      instruments_excluded_future_evidence: 0,
      quote_budget_state: 'not_configured',
      quote_budget_exhausted: false,
      intraday_budget_state: 'not_configured',
      intraday_budget_exhausted: false,
      selected_instruments: selected.length,
      rejected_instruments: rejected.length,
      coverage_percentage: 1.5,
      historical_coverage_percentage: 1.67,
      scored_coverage_percentage: 1.25,
      missing_data_breakdown: { daily_history_missing: 2360 },
    },
    is_shadow: true,
    paper_only: true,
    baseline_untouched: true,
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

test('dynamic selection shadow renders rankings, explanations, missing data and baseline comparison', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];
  const runPosts: Record<string, any>[] = [];
  let lastSnapshot: Record<string, any> | null = null;

  await page.route('**/api/dashboard/dynamic-selection/run', async route => {
    if (route.request().headers()['x-night-trader-dashboard'] !== '1') {
      invalidHeaders.push(`${route.request().method()} ${route.request().url()}`);
    }
    const payload = route.request().postDataJSON();
    runPosts.push(payload);
    lastSnapshot = snapshotFixture(String(payload.budget_inr));
    await route.fulfill({ json: lastSnapshot });
  });
  await page.route('**/api/dashboard/dynamic-selection', async route => {
    if (route.request().headers()['x-night-trader-dashboard'] !== '1') {
      invalidHeaders.push(`${route.request().method()} ${route.request().url()}`);
    }
    if (lastSnapshot) {
      await route.fulfill({
        json: {
          latest: lastSnapshot,
          history: [{
            as_of: lastSnapshot.as_of,
            generated_at: lastSnapshot.generated_at,
            budget_inr: lastSnapshot.budget_inr,
            eligible_total: lastSnapshot.eligible_total,
            evaluated: lastSnapshot.evaluated,
            selected_count: lastSnapshot.selected_count,
            no_suitable_stocks: lastSnapshot.no_suitable_stocks,
            outcome: lastSnapshot.outcome,
          }],
          paper_only: true,
          baseline_untouched: true,
        },
      });
      return;
    }
    await route.fulfill({
      json: { latest: null, history: [], paper_only: true, baseline_untouched: true },
    });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Dynamic Selection' }).click();
  await expect(page.getByText('Dynamic Stock Selection · Shadow Evaluation')).toBeVisible();
  await expect(page.getByText(/No shadow scan has been run yet/)).toBeVisible();

  // The run button stays disabled until the research-only confirmation is ticked.
  const runButton = page.getByRole('button', { name: 'Run research scan' });
  await expect(runButton).toBeDisabled();
  await page.getByLabel(/I confirm this is a PAPER research run/).check();
  await expect(runButton).toBeEnabled();

  await page.getByLabel(/Virtual budget/).selectOption('200');
  await runButton.click();

  await expect(page.getByText(/Scan 2026-12-18 · budget ₹200\.00/)).toBeVisible();
  await expect(page.getByText(/outcome CANDIDATES SELECTED/)).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Rank' })).toBeVisible();
  await expect(page.getByText('CHEAP-EQ').first()).toBeVisible();
  await expect(page.getByText('RICH-EQ').first()).toBeVisible();

  // Candidate explanation with factors, costs, strategy fit and missing data.
  // The first selected candidate opens automatically after a run.
  await expect(page.getByText(/CHEAP-EQ — selection explanation/)).toBeVisible();
  await expect(page.getByText(/liquidity: 70\.0\/100/)).toBeVisible();
  await expect(page.getByText(/market_direction: unavailable/)).toBeVisible();
  await expect(page.getByText(/momentum.*suitable/i).first()).toBeVisible();
  await expect(page.getByText(/Quote provider not configured/).first()).toBeVisible();
  await expect(page.getByText(/not probabilities of profit/).first()).toBeVisible();

  // Market coverage panel: every measured metric reaches the dashboard.
  const metric = (label: string) =>
    page.locator('.ui-metric', { hasText: label }).first();
  await expect(page.getByText('Market coverage')).toBeVisible();
  await expect(metric('Total master instruments')).toContainText('2,471');
  await expect(metric('With fresh evidence')).toContainText('36');
  await expect(metric('Actually scored')).toContainText('30');
  await expect(metric('Excluded · stale evidence')).toContainText('4');
  await expect(metric('Quote budget')).toContainText('not configured');
  await expect(metric('Fresh coverage')).toContainText('1.5%');

  // Data freshness panel exposes the last candle date and trading-session age.
  await expect(page.getByText(/Last daily candle:/)).toBeVisible();
  await expect(page.getByText(/trading-session age/)).toBeVisible();

  // Fixed-vs-dynamic comparison and baseline untouched disclosure.
  await expect(page.getByText('Fixed vs dynamic watchlist comparison')).toBeVisible();
  await expect(page.getByText(/baseline watchlist, trades, positions, risk limits and orders are unchanged/)).toBeVisible();
  await expect(page.getByText('HDFCBANK-EQ').first()).toBeVisible();

  // The run payload carried the confirmation and budget; every request was authenticated.
  expect(runPosts).toHaveLength(1);
  expect(runPosts[0]).toMatchObject({ budget_inr: 200, research_only_confirmed: true });
  expect(invalidHeaders).toEqual([]);
});

test('dynamic selection shadow shows NO SUITABLE STOCKS as a valid outcome', async ({ page }) => {
  await mockShell(page);
  const empty = {
    ...snapshotFixture('100'),
    selected: [],
    selected_count: 0,
    rejected_count: 1,
    rejected: [candidate('CHEAP-EQ', {
      eligible: false, selected: false, rank: 0, score: null,
      rejection_reason: 'Budget below one share plus modeled costs (fixture).',
      missing_information: [],
    })],
    no_suitable_stocks: true,
    outcome: 'NO SUITABLE STOCKS',
    baseline_comparison: {
      baseline_symbols: [], baseline_size: 0,
      selected_symbols: [], selected_size: 0,
      overlap: [], dynamic_only: [], baseline_only: [],
      note: 'Comparison of selections only.',
    },
  };
  await page.route('**/api/dashboard/dynamic-selection/run', async route => {
    await route.fulfill({ json: empty });
  });
  await page.route('**/api/dashboard/dynamic-selection', async route => {
    await route.fulfill({ json: { latest: null, history: [], paper_only: true, baseline_untouched: true } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Dynamic Selection' }).click();
  await page.getByLabel(/I confirm this is a PAPER research run/).check();
  await page.getByRole('button', { name: 'Run research scan' }).click();

  await expect(page.getByText('NO SUITABLE STOCKS for this budget — a valid outcome. No candidates passed the gates.')).toBeVisible();
  await expect(page.getByText(/Budget below one share plus modeled costs/).first()).toBeVisible();
});

test('dynamic selection shadow compares first-eligible vs ranked admission without claiming profit', async ({ page }) => {
  await mockShell(page);
  const rankedPosts: Record<string, any>[] = [];

  const snapshot = {
    ...snapshotFixture('10000'),
    selected: [candidate('HIGH-EQ', { score: 95 }), candidate('CHEAP-EQ', { score: 10, rank: 2 })],
    selected_count: 2,
    admission_order: ['CHEAP-EQ', 'HIGH-EQ'],
  };
  await page.route('**/api/dashboard/dynamic-selection/run', async route => {
    await route.fulfill({ json: snapshot });
  });
  await page.route('**/api/dashboard/dynamic-selection/ranked-admission', async route => {
    rankedPosts.push(route.request().postDataJSON());
    await route.fulfill({
      json: {
        as_of: '2026-12-18',
        cycle_count: 1,
        max_concurrent_positions: 2,
        max_daily_entries: 5,
        policies: {
          first_eligible: [{ cycle_at: '2026-12-18T10:00:00+00:00', policy: 'first_eligible',
            candidate_count: 2, admitted_count: 1, decisions: [] }],
          ranked: [{ cycle_at: '2026-12-18T10:00:00+00:00', policy: 'ranked',
            candidate_count: 2, admitted_count: 1, decisions: [] }],
        },
        comparison: {
          admitted_first_eligible: 1, admitted_ranked: 1, cycle_count: 1,
          cycles_with_divergence: 1,
          would_have_displaced: [{ symbol: 'CHEAP-EQ', strategy: 'dynamic-scan', cycle_at: snapshot.generated_at }],
          would_have_promoted: [{ symbol: 'HIGH-EQ', strategy: 'dynamic-scan', cycle_at: snapshot.generated_at }],
          interpretation: 'Ranked admission changes which candidates receive limited slots.',
        },
        profitability_claimed: false,
        disclaimer: 'Hypothetical admission comparison only.',
        is_shadow: true, paper_only: true, baseline_untouched: true,
      },
    });
  });
  await page.route('**/api/dashboard/dynamic-selection', async route => {
    await route.fulfill({ json: { latest: { ...snapshot, admission_order: undefined }, history: [], ranked_admission: null,
      paper_only: true, baseline_untouched: true } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Dynamic Selection' }).click();
  await page.getByLabel(/I confirm this is a PAPER research run/).check();
  await page.getByRole('button', { name: 'Compare admission policies' }).click();
  await expect(page.getByText('Run a new research scan to capture candidate arrival order.')).toBeVisible();
  expect(rankedPosts).toHaveLength(0);
  await page.getByRole('button', { name: 'Run research scan' }).click();
  await expect(page.getByText(/Scan 2026-12-18 · budget ₹10,000\.00/)).toBeVisible();

  await page.getByLabel(/Concurrent slots/).selectOption('2');
  await page.getByLabel(/Daily entries/).selectOption('5');
  await page.getByRole('button', { name: 'Compare admission policies' }).click();

  const metric = (label: string) =>
    page.locator('.ui-metric', { hasText: label }).first();
  await expect(page.getByText('First-eligible vs ranked admission')).toBeVisible();
  await expect(metric('Admitted · first eligible')).toContainText('1');
  await expect(metric('Cycles diverging')).toContainText('1');
  await expect(page.getByText('Ranked admission would promote')).toBeVisible();
  await expect(page.getByText('Ranked admission would displace')).toBeVisible();
  // No profit figure is claimed anywhere in the comparison panel.
  await expect(page.getByText(/No profit figure is reported\./)).toBeVisible();
  await expect(page.getByText(/No hypothetical P&L is computed/i)).toBeHidden();

  expect(rankedPosts).toHaveLength(1);
  expect(rankedPosts[0]).toMatchObject({
    max_concurrent_positions: 2, max_daily_entries: 5, research_only_confirmed: true,
  });
  expect(rankedPosts[0].cycles[0]).toEqual([
    expect.objectContaining({ symbol: 'CHEAP-EQ', observed_at: snapshot.generated_at, evidence_status: 'fresh' }),
    expect.objectContaining({ symbol: 'HIGH-EQ', observed_at: snapshot.generated_at, evidence_status: 'fresh' }),
  ]);
});
