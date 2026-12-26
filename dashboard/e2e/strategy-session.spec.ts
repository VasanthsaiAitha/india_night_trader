import { expect, test } from '@playwright/test';

test('strategy setup saves selected strategies and starts an automated paper session', async ({ page }) => {
  let saved: Record<string, any> | undefined;
  let state = 'idle';
  await page.route('**/api/report', route => route.fulfill({
    status: 503, json: { detail: 'No paper report available yet.' },
  }));
  await page.route('**/api/dashboard/paper', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { config: null } });
      return;
    }
    expect(route.request().headers()['x-night-trader-dashboard']).toBe('1');
    saved = route.request().postDataJSON();
    await route.fulfill({ json: saved });
  });
  await page.route('**/api/session**', async route => {
    const action = new URL(route.request().url()).pathname.split('/').at(-1);
    if (route.request().method() === 'POST' && action) {
      expect(route.request().headers()['x-paper-control']).toBe('1');
      if (action === 'start') state = 'running';
    }
    await route.fulfill({
      json: {
        enabled: true, state, paused: false, error: null,
        capital: { allocated: 500000, reserved: 0, deployed: 0, remaining: 500000 },
        strategy: state === 'running' ? {
          signal_as_of: '2026-12-03', session_date: '2026-12-10',
          strategies: ['opening_range', 'momentum'],
          scan: {
            as_of: '2026-12-03', universe_size: 10, screened_count: 5,
            shortlist_size: 2, evaluated_count: 2, rejected_count: 8,
          },
          performance: { total_trades: 0, net_pnl_inr: 0, open_positions: 0 },
          open_positions: 0, rejections_count: 1,
          outcome: { status: 'running', detail: 'Strategy scan complete.' },
        } : null,
      },
    });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Paper Session Setup' }).click();
  await page.getByLabel('Starting paper balance (₹)').fill('5000');
  await page.getByLabel('Stock selection').selectOption('strategy');
  await expect(page.getByText('Automated strategy session', { exact: true })).toBeVisible();
  await page.getByLabel('VWAP reversion').uncheck();
  await page.getByLabel('Max concurrent positions').fill('2');
  await page.getByRole('button', { name: 'Start automated strategy session' }).click();
  await expect(page.getByText('Automated paper session started.')).toBeVisible();
  const card = page.getByRole('region', { name: 'Paper session controls' });
  await expect(card.getByRole('status')).toHaveText('Watching for paper quotes');
  await expect(card.getByText('Automated strategy PAPER session', { exact: false })).toBeVisible();
  await expect(card.getByText('signals as of 2026-12-03', { exact: false })).toBeVisible();
  await expect(card.getByText('Simulated trades: 0', { exact: false })).toBeVisible();
  expect(saved?.mode).toBe('paper');
  expect(saved?.starting_cash_inr).toBe(5000);
  expect(saved?.rules).toEqual({});
  expect(saved?.strategy).toEqual({
    enabled: true,
    strategies: ['opening_range', 'momentum'],
    max_concurrent_positions: 2,
  });
});

test('live strategy setup saves watchlist and shows prospective verification status', async ({ page }) => {
  let saved: Record<string, any> | undefined;
  let state = 'idle';
  await page.route('**/api/report', route => route.fulfill({
    status: 503, json: { detail: 'No paper report available yet.' },
  }));
  await page.route('**/api/dashboard/paper', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { config: null } });
      return;
    }
    saved = route.request().postDataJSON();
    await route.fulfill({ json: saved });
  });
  await page.route('**/api/session**', async route => {
    const action = new URL(route.request().url()).pathname.split('/').at(-1);
    if (route.request().method() === 'POST' && action === 'start') state = 'running';
    await route.fulfill({
      json: {
        enabled: true, state, paused: false, error: null,
        capital: { allocated: 500000, reserved: 0, deployed: 0, remaining: 500000 },
        strategy: state === 'running' ? {
          signal_as_of: '2026-12-24', session_date: '2026-12-24',
          signal_mode: 'live', data_source: 'kotak_read_only_historical_details_1min',
          quote_source: 'kotak_read_only_quotes',
          strategies: ['opening_range', 'momentum'],
          scan: {
            as_of: '2026-12-24', master_size: 2435, sampled_count: 2,
            evaluated_count: 2, rejected_count: 0,
          },
          performance: { total_trades: 0, net_pnl_inr: 0, open_positions: 0 },
          open_positions: 0, rejections_count: 0,
          verification: {
            scope: 'prospective_live_paper', paper_only: true,
            live_auto_enabled: false, real_orders_submitted: 0,
            historical_cache_written: false, holdout_touched: false,
            strategies: {
              opening_range: {
                signal: 'verified', actionable_signal: 'unverified',
                entry: 'unverified', exit: 'unverified',
                detail: 'Signal evaluation observed; only HOLD signals occurred.',
              },
            },
            summary: { entry_verified: [], exit_verified: [] },
          },
          outcome: { status: 'running', detail: 'Live scan complete.' },
        } : null,
      },
    });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Paper Session Setup' }).click();
  await page.getByLabel('Stock selection').selectOption('strategy');
  await page.getByLabel('VWAP reversion').uncheck();
  await page.getByLabel('Signal mode').selectOption('live');
  await page.getByLabel('Live watchlist symbols (optional, max 20, NSE EQ)')
    .fill('RELIANCE-EQ, HDFCBANK-EQ');
  await page.getByRole('button', { name: 'Start automated strategy session' }).click();
  await expect(page.getByText('Automated paper session started.')).toBeVisible();
  const card = page.getByRole('region', { name: 'Paper session controls' });
  await expect(card.getByText('prospective live read-only validation', { exact: false })).toBeVisible();
  await expect(card.getByText('Signal mode: live', { exact: false })).toContainText('kotak_read_only_quotes');
  await expect(card.getByText('Live scan: 2 watchlist sampled', { exact: false })).toBeVisible();
  const verification = card.locator('.strategy-verification');
  await expect(verification).toContainText('LIVE_AUTO disabled');
  await expect(verification).toContainText('opening_range');
  await expect(verification).toContainText('signal verified');
  await expect(verification).toContainText('entry unverified');
  await expect(verification).toContainText('exit unverified');
  expect(saved?.strategy).toEqual({
    enabled: true,
    strategies: ['opening_range', 'momentum'],
    max_concurrent_positions: 1,
    signal_mode: 'live',
    live_symbols: ['RELIANCE-EQ', 'HDFCBANK-EQ'],
  });
});

test('live strategy report renders verification, provenance and unverified entry/exit', async ({ page }) => {
  const report = {
    mode: 'PAPER ONLY',
    data_label: 'external',
    equity: 10000000,
    starting_cash: 10000000,
    state: {
      last_at: '2026-12-24T07:15:00Z',
      last_health: 'Live strategy scan complete.',
      session_outcome: { status: 'running', detail: 'Live strategy scan complete.' },
      positions: {},
    },
    fills: [],
    events: [],
    strategy: {
      as_of: '2026-12-24',
      signal_date: '2026-12-24',
      session_date: '2026-12-24',
      signal_mode: 'live',
      data_source: 'kotak_read_only_historical_details_1min',
      quote_source: 'kotak_read_only_quotes',
      strategies: ['opening_range'],
      scan: {
        as_of: '2026-12-24',
        signal_mode: 'live',
        data_source: 'kotak_read_only_historical_details_1min',
        master_size: 2435,
        sampled_count: 1,
        evaluated_count: 1,
        rejected_count: 0,
        candidates: [{
          rank: 1, symbol: 'RELIANCE-EQ', score: null, price_inr: 1223.9,
          selection_reason: 'Live watchlist',
          data_source: 'kotak_read_only_historical_details_1min',
          rejection_reason: null,
          signals: [{ strategy: 'opening_range', side: 'HOLD', reason: 'No breakout.' }],
        }],
      },
      performance: { total_trades: 0, net_pnl_inr: 0, open_positions: 0 },
      rejections: [],
      verification: {
        scope: 'prospective_live_paper',
        paper_only: true,
        live_auto_enabled: false,
        real_orders_submitted: 0,
        signal_mode: 'live',
        historical_cache_written: false,
        holdout_touched: false,
        market_data: {
          minute_sources: ['kotak_read_only_historical_details_1min'],
          quote_source: 'kotak_read_only_quotes',
          last_quote_accepted_at: '2026-12-24T07:14:00+00:00',
          symbols: {
            'RELIANCE-EQ': {
              source: 'kotak_read_only_historical_details_1min',
              bar_count: 205, first_bar_at: '2026-12-24T09:15:00+05:30',
              last_bar_at: '2026-12-24T12:39:00+05:30', last_close_inr: 1223.9,
              volume: 3946797, skipped_rows: 0, rejected_provider_bars: 0,
              cache_written: false, holdout_touched: false,
            },
          },
        },
        strategies: {
          opening_range: {
            signal: 'verified', actionable_signal: 'unverified',
            entry: 'unverified', exit: 'unverified',
            evaluations: 1, side_counts: { HOLD: 1 },
            entry_fills: 0, exit_fills: 0,
            detail: 'Only HOLD signals occurred on live bars.',
          },
        },
        summary: {
          signal_verified: ['opening_range'],
          actionable_signal_verified: [],
          entry_verified: [], exit_verified: [],
          all_strategies_entry_exit_verified: false,
        },
        disclosures: ['Simulated fills only; LIVE_AUTO is disabled.'],
      },
    },
  };
  await page.route('**/api/report', route => route.fulfill({ json: report }));
  await page.route('**/api/session**', route => route.fulfill({
    json: { enabled: false, state: 'idle', paused: false, error: null },
  }));
  await page.goto('/');
  const card = page.getByRole('region', { name: 'Strategy performance' });
  await expect(card.getByText('Signal mode: live', { exact: false }))
    .toContainText('kotak_read_only_quotes');
  await expect(card.getByText('Live watchlist scan as of 2026-12-24', { exact: false }))
    .toContainText('1 sampled');
  await expect(card.getByText('Live watchlist scan as of 2026-12-24', { exact: false }))
    .toContainText('2435 master');
  const verification = card.locator('.strategy-verification-report');
  await expect(verification.getByText('Prospective live PAPER verification', { exact: true })).toBeVisible();
  await expect(verification).toContainText('real orders submitted 0');
  await expect(verification).toContainText('LIVE_AUTO disabled');
  await expect(verification).toContainText('historical cache written no');
  await expect(verification.getByRole('cell', { name: 'opening_range' })).toBeVisible();
  await expect(verification.getByRole('cell', { name: 'unverified', exact: true }).first()).toBeVisible();
  await expect(verification.getByRole('cell', { name: 'Only HOLD signals occurred on live bars.' })).toBeVisible();
  await expect(verification).toContainText('kotak_read_only_historical_details_1min');
  await expect(verification.getByRole('cell', { name: 'RELIANCE-EQ' })).toBeVisible();
  await expect(verification).toContainText('Simulated fills only; LIVE_AUTO is disabled.');
});

test('strategy report renders point-in-time scan, metrics, rejections and decisions', async ({ page }) => {
  const report = {
    mode: 'PAPER ONLY',
    data_label: 'synthetic',
    equity: 500480,
    starting_cash: 500000,
    state: {
      last_at: '2026-12-10T04:31:00Z',
      last_health: 'Reached the configured close; end-of-session performance report saved.',
      session_outcome: { status: 'complete', detail: 'Reached the configured close; end-of-session performance report saved.' },
      positions: {},
    },
    fills: [
      { symbol: 'TEST-EQ', side: 'BUY', qty: 10, price: 1051, strategy: 'opening_range', exit_reason: null },
      { symbol: 'TEST-EQ', side: 'SELL', qty: 10, price: 1095, strategy: 'opening_range', exit_reason: 'target' },
    ],
    events: [
      { at: '2026-12-10T04:30:00Z', kind: 'STRATEGY', symbol: 'TEST-EQ', detail: 'Selected rank #1 score 67.91.' },
      { at: '2026-12-10T04:31:00Z', kind: 'FILL', symbol: 'TEST-EQ', detail: 'opening_range: Breakout above opening range.' },
    ],
    strategy: {
      as_of: '2026-12-03',
      signal_date: '2026-12-03',
      session_date: '2026-12-10',
      strategies: ['opening_range', 'momentum'],
      scan: {
        as_of: '2026-12-03',
        data_source: 'historical_cache',
        universe_size: 10,
        screened_count: 5,
        shortlist_size: 2,
        evaluated_count: 2,
        rejected_count: 8,
        candidates: [{
          rank: 1, symbol: 'TEST-EQ', score: 67.91,
          selection_reason: 'Rank #1 composite score 67.91',
          rejection_reason: null,
          signals: [{ strategy: 'opening_range', side: 'BUY', reason: 'Breakout above opening range.' }],
        }],
        rejected_by_reason: { 'Price above max 25.0': 8 },
        rejected_sample: [{ symbol: 'PRICEY-EQ', reason: 'Price above max 25.0' }],
        rejected_truncated: 0,
      },
      performance: {
        total_trades: 1, winning_trades: 1, losing_trades: 0, win_rate: 1,
        gross_pnl_inr: 4.9, fees_inr: 0.1, net_pnl_inr: 4.8,
        average_win_inr: 4.8, average_loss_inr: 0, profit_factor: null,
        by_strategy: {
          opening_range: { total_trades: 1, win_rate: 1, net_pnl_inr: 4.8, fees_inr: 0.1 },
        },
        exit_reasons: { target: 1 },
        open_positions: 0, fees_paid_inr: 0.1, realized_pnl_inr: 4.8,
      },
      rejections: ['PRICEY-EQ: Data completeness below 80%'],
    },
  };
  await page.route('**/api/report', route => route.fulfill({ json: report }));
  await page.route('**/api/session**', route => route.fulfill({
    json: { enabled: false, state: 'idle', paused: false, error: null },
  }));
  await page.goto('/');
  const card = page.getByRole('region', { name: 'Strategy performance' });
  await expect(card).toBeVisible();
  await expect(card.getByText('Signal date: 2026-12-03', { exact: false })).toContainText('Execution date: 2026-12-10');
  await expect(card.getByText('Point-in-time scan as of 2026-12-03', { exact: false }))
    .toContainText('10 universe');
  await expect(card.getByText('Strategy trades', { exact: true }).locator('+ dd')).toHaveText('1');
  await expect(card.getByText('Strategy net P&L', { exact: true }).locator('+ dd')).toContainText('4.80');
  await expect(card.getByText('Selection and rejection reasons', { exact: true })).toBeVisible();
  await expect(card.getByRole('cell', { name: 'Rank #1 composite score 67.91' })).toBeVisible();
  await expect(card.getByRole('cell', { name: /opening_range BUY/ })).toBeVisible();
  await expect(card.getByText('Recorded rejections', { exact: true })).toBeVisible();
  await expect(card.getByText('PRICEY-EQ: Data completeness below 80%')).toBeVisible();
  await expect(card.getByText('Strategy decisions and fills', { exact: true })).toBeVisible();
  await expect(card.getByRole('cell', { name: 'Selected rank #1 score 67.91.' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Simulated fills' })).toContainText('TEST-EQ');
});

test('independent PAPER portfolio limits are shown for strategies added to a saved setup', async ({ page }) => {
  let saved: Record<string, any> | undefined;
  await page.route('**/api/report', route => route.fulfill({
    status: 503, json: { detail: 'No paper report available yet.' },
  }));
  await page.route('**/api/dashboard/paper', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({
        json: {
          config: {
            mode: 'paper',
            data_label: 'external',
            starting_cash_inr: 1000000,
            max_position_inr: 250000,
            risk_per_entry_inr: 10000,
            daily_loss_inr: 20000,
            max_entries_per_day: 5,
            sessions: {
              '2026-12-15': {
                open: '09:15', entries_until: '14:30', exit_after: '15:05', close: '15:30',
              },
            },
            rules: {},
            strategy: {
              enabled: true,
              strategies: ['opening_range'],
              max_concurrent_positions: 1,
              evaluation_mode: 'shared',
              portfolios: { opening_range: { starting_capital_inr: 120000 } },
            },
          },
        },
      });
      return;
    }
    saved = route.request().postDataJSON();
    await route.fulfill({ json: saved });
  });
  await page.route('**/api/session**', route => route.fulfill({
    json: {
      enabled: true, state: 'idle', paused: false, error: null,
      capital: { allocated: 1000000, reserved: 0, deployed: 0, remaining: 1000000 },
      strategy: null,
    },
  }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Paper Session Setup' }).click();
  await expect(page.getByText('Automated strategy session', { exact: true })).toBeVisible();
  await page.getByRole('checkbox', { name: 'Momentum (EMA/RSI)' }).check();
  await page.getByLabel('Evaluation mode').selectOption('independent');
  const momentumCapital = page.getByLabel('Momentum (EMA/RSI) starting capital (INR)', { exact: true });
  await expect(momentumCapital).toBeVisible();
  await expect(momentumCapital).toHaveValue('100000');
  await momentumCapital.fill('111111');
  await page.getByRole('button', { name: 'Save paper session' }).click();
  await expect(page.getByText('Paper session settings saved.')).toBeVisible();
  expect(saved?.strategy).toEqual({
    enabled: true,
    strategies: ['opening_range', 'momentum'],
    max_concurrent_positions: 1,
    evaluation_mode: 'independent',
    portfolios: {
      opening_range: {
        starting_capital_inr: 120000,
        max_position_inr: 25000,
        risk_per_entry_inr: 1000,
        daily_loss_inr: 2000,
        max_entries_per_day: 5,
        max_concurrent_positions: 2,
      },
      momentum: {
        starting_capital_inr: 111111,
        max_position_inr: 25000,
        risk_per_entry_inr: 1000,
        daily_loss_inr: 2000,
        max_entries_per_day: 5,
        max_concurrent_positions: 2,
      },
    },
  });
});
