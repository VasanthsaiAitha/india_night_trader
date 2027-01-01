import { expect, test, type Page, type Route } from '@playwright/test';

test.describe.configure({ timeout: 90_000 });

const mainSessionId = 'sess-complete-1';
const incompleteSessionId = 'sess-incomplete-2';

function settings(strategy: string) {
  return {
    strategy,
    starting_capital_inr: 100000,
    max_position_inr: 25000,
    risk_per_entry_inr: 1000,
    daily_loss_inr: 2000,
    max_entries_per_day: 5,
    max_concurrent_positions: 2,
    source: 'independent_default',
  };
}

function baseConfig(overrides: Record<string, any> = {}) {
  return {
    enabled: true,
    saved: true,
    source: 'dashboard_setup',
    evaluation_mode: 'independent',
    default_evaluation_mode: 'shared',
    available_evaluation_modes: ['shared', 'independent'],
    signal_mode: 'historical',
    strategies: ['opening_range', 'momentum', 'vwap'],
    max_concurrent_positions: 2,
    live_symbols: [],
    portfolios: {
      opening_range: settings('opening_range'),
      momentum: settings('momentum'),
      vwap: settings('vwap'),
    },
    portfolio_overrides: {},
    defaults: {
      starting_capital_inr: 100000,
      max_position_inr: 25000,
      risk_per_entry_inr: 1000,
      daily_loss_inr: 2000,
      max_entries_per_day: 5,
      max_concurrent_positions: 2,
    },
    portfolios_active: true,
    paper_only: true,
    live_auto_enabled: false,
    disclosures: [
      'PAPER is the default execution mode; LIVE_AUTO remains disabled.',
      'Independent mode gives each strategy its own virtual PAPER sleeve; accounts are never pooled.',
    ],
    ...overrides,
  };
}

function zeroMetrics(overrides: Record<string, any> = {}) {
  return {
    total_trades: 0,
    winning_trades: 0,
    losing_trades: 0,
    breakeven_trades: 0,
    win_rate: null,
    gross_pnl_inr: 0,
    fees_inr: 0,
    net_pnl_inr: 0,
    gross_pnl_paise: 0,
    fees_paise: 0,
    net_pnl_paise: 0,
    average_win_inr: null,
    average_loss_inr: null,
    profit_factor: null,
    expectancy_inr: null,
    return_pct: null,
    max_drawdown_inr: null,
    max_drawdown_pct: null,
    exit_reasons: {},
    open_positions: 0,
    starting_capital_inr: 100000,
    fees_paid_inr: 0,
    realized_pnl_inr: 0,
    unrealized_pnl_inr: 0,
    insufficient_evidence: true,
    evidence_level: 'none',
    unavailable_metrics: {
      win_rate: 'No closed trades.',
      profit_factor: 'No closed trades.',
      expectancy_inr: 'No closed trades.',
      return_pct: 'No closed trades.',
      max_drawdown_inr: 'Equity history requires at least two observations.',
      max_drawdown_pct: 'Equity history requires at least two observations.',
    },
    formulas: {
      net_pnl_inr: 'Sum of (exit_price - entry_price) * quantity - entry_fee - exit_fee.',
    },
    ...overrides,
  };
}

function metricsFixture() {
  const opening = {
    ...zeroMetrics(),
    total_trades: 2,
    winning_trades: 2,
    win_rate: 1.0,
    gross_pnl_inr: 100.0,
    fees_inr: 2.2,
    net_pnl_inr: 97.8,
    gross_pnl_paise: 10000,
    fees_paise: 220,
    net_pnl_paise: 9780,
    average_win_inr: 48.9,
    expectancy_inr: 48.9,
    return_pct: 0.0978,
    max_drawdown_inr: 0.0,
    max_drawdown_pct: 0.0,
    exit_reasons: { target: 2 },
    fees_paid_inr: 2.2,
    realized_pnl_inr: 97.8,
    insufficient_evidence: false,
    evidence_level: 'sufficient',
    unavailable_metrics: {
      average_loss_inr: 'No losing closed trades.',
      profit_factor: 'No losing closed trades.',
    },
  };
  const momentum = {
    ...zeroMetrics(),
    total_trades: 1,
    winning_trades: 1,
    win_rate: 1.0,
    gross_pnl_inr: 50.0,
    fees_inr: 1.1,
    net_pnl_inr: 48.9,
    gross_pnl_paise: 5000,
    fees_paise: 110,
    net_pnl_paise: 4890,
    average_win_inr: 48.9,
    expectancy_inr: 48.9,
    return_pct: 0.0489,
    max_drawdown_inr: 0.0,
    max_drawdown_pct: 0.0,
    exit_reasons: { target: 1 },
    fees_paid_inr: 1.1,
    realized_pnl_inr: 48.9,
    insufficient_evidence: false,
    evidence_level: 'sufficient',
    unavailable_metrics: {
      average_loss_inr: 'No losing closed trades.',
      profit_factor: 'No losing closed trades.',
    },
  };
  return { opening_range: opening, momentum, vwap: zeroMetrics() };
}

function comparisonFixture() {
  return {
    session_id: mainSessionId,
    comparison_status: 'partial_insufficient_evidence',
    comparison_note:
      'Insufficient closed-trade evidence for: vwap; ranking is withheld.',
    insufficient_portfolios: ['vwap'],
    min_trades_for_evidence: 1,
    portfolios: [
      {
        strategy: 'opening_range',
        eligible: true,
        insufficient_evidence: false,
        evidence_reasons: [],
        total_trades: 2,
        winning_trades: 2,
        losing_trades: 0,
        win_rate: 1.0,
        gross_pnl_inr: 100.0,
        fees_inr: 2.2,
        net_pnl_inr: 97.8,
        profit_factor: null,
        expectancy_inr: 48.9,
        return_pct: 0.0978,
        max_drawdown_inr: 0.0,
        open_positions: 0,
      },
      {
        strategy: 'momentum',
        eligible: true,
        insufficient_evidence: false,
        evidence_reasons: [],
        total_trades: 1,
        winning_trades: 1,
        losing_trades: 0,
        win_rate: 1.0,
        gross_pnl_inr: 50.0,
        fees_inr: 1.1,
        net_pnl_inr: 48.9,
        profit_factor: null,
        expectancy_inr: 48.9,
        return_pct: 0.0489,
        max_drawdown_inr: 0.0,
        open_positions: 0,
      },
      {
        strategy: 'vwap',
        eligible: false,
        insufficient_evidence: true,
        evidence_reasons: ['No closed trades.'],
        total_trades: 0,
        winning_trades: 0,
        losing_trades: 0,
        win_rate: null,
        gross_pnl_inr: 0,
        fees_inr: 0,
        net_pnl_inr: 0,
        profit_factor: null,
        expectancy_inr: null,
        return_pct: null,
        max_drawdown_inr: null,
        open_positions: 0,
      },
    ],
    ranking: [],
    ranking_withheld: true,
    promotion: 'research_only_not_promoted',
    auto_promoted: false,
    disclosures: [
      'Each portfolio is compared independently; virtual accounts are never combined or offset.',
      'No strategy is automatically promoted to live or to another portfolio.',
    ],
  };
}

function marketDataFixture(sessionId = mainSessionId) {
  return {
    session_id: sessionId,
    signal_mode: 'historical',
    evaluation_mode: 'independent',
    data_source: 'historical_cache',
    quote_source: 'synthetic_quotes',
    scan_error: null,
    symbols: [
      {
        symbol: 'TEST-EQ',
        source: 'historical_cache',
        observed_at: '2026-12-15T04:30:00+00:00',
        bar_count: 375,
        first_bar_at: '2026-12-15T03:45:00+00:00',
        last_bar_at: '2026-12-15T10:00:00+00:00',
        skipped_rows: 0,
        rejected_provider_bars: 0,
        cache_written: false,
        holdout_touched: false,
        rejection_reason: null,
        error: null,
      },
      {
        symbol: 'STALE-EQ',
        source: 'historical_cache',
        observed_at: '2026-12-15T04:30:00+00:00',
        bar_count: 0,
        first_bar_at: null,
        last_bar_at: null,
        skipped_rows: 1,
        rejected_provider_bars: 1,
        cache_written: false,
        holdout_touched: false,
        rejection_reason: 'Stale quote',
        error: 'Stale quote',
      },
    ],
    counts: {
      symbols: 2,
      with_bars: 1,
      with_errors: 1,
      cache_written: false,
      holdout_touched: false,
    },
    disclosures: [
      'Completed candles only; no fabricated candles or look-ahead values are used.',
      'The research holdout is never touched by PAPER decisions.',
    ],
  };
}

function sessionsFixture() {
  return [
    {
      session_id: mainSessionId,
      recorded_at: '2026-12-15T09:36:00+00:00',
      first_recorded_at: '2026-12-15T09:35:00+00:00',
      report_sha256: 'a'.repeat(64),
      source: 'paper_report',
      classification: 'synthetic_paper',
      data_label: 'synthetic',
      evaluation_mode: 'independent',
      signal_mode: 'historical',
      session_date: '2026-12-15',
      signal_date: '2026-12-14',
      outcome_status: 'complete',
      outcome_detail: 'Reached the configured close; end-of-session performance report saved.',
      completion_status: 'complete',
      is_complete: true,
      is_incomplete: false,
      is_synthetic: true,
      is_live_paper: false,
      config_hash: 'cfg-complete',
      strategies: ['opening_range', 'momentum', 'vwap'],
      provenance: { report_source: 'paper_report' },
    },
    {
      session_id: incompleteSessionId,
      recorded_at: '2026-12-14T10:05:00+00:00',
      first_recorded_at: '2026-12-14T09:00:00+00:00',
      report_sha256: 'b'.repeat(64),
      source: 'paper_report',
      classification: 'historical_cache_paper',
      data_label: 'historical',
      evaluation_mode: 'independent',
      signal_mode: 'historical',
      session_date: '2026-12-14',
      signal_date: '2026-12-11',
      outcome_status: 'incomplete',
      outcome_detail: 'Open PAPER position remained at configured close.',
      completion_status: 'incomplete',
      is_complete: false,
      is_incomplete: true,
      is_synthetic: false,
      is_live_paper: false,
      config_hash: 'cfg-incomplete',
      strategies: ['opening_range'],
      provenance: { report_source: 'paper_report' },
    },
  ];
}

function tradesFixture() {
  return [
    {
      trade_key: 'trade-orb-1',
      session_id: mainSessionId,
      portfolio: 'opening_range',
      strategy: 'opening_range',
      symbol: 'TEST-EQ',
      token: '12345',
      side: 'BUY',
      quantity: 10,
      entry_price_paise: 10000,
      exit_price_paise: 10500,
      entry_date: '2026-12-15',
      exit_date: '2026-12-15',
      entry_fee_paise: 50,
      exit_fee_paise: 60,
      gross_pnl_paise: 5000,
      net_pnl_paise: 4890,
      exit_reason: 'target',
      signal_confidence: 0.78,
      entry_at: '2026-12-15T04:45:00+00:00',
      exit_at: '2026-12-15T05:00:00+00:00',
      entry_price_inr: 100,
      exit_price_inr: 105,
      gross_pnl_inr: 50,
      fees_inr: 1.1,
      net_pnl_inr: 48.9,
    },
    {
      trade_key: 'trade-mom-1',
      session_id: mainSessionId,
      portfolio: 'momentum',
      strategy: 'momentum',
      symbol: 'MOM-EQ',
      token: '22345',
      side: 'BUY',
      quantity: 5,
      entry_price_paise: 20000,
      exit_price_paise: 21000,
      entry_date: '2026-12-15',
      exit_date: '2026-12-15',
      entry_fee_paise: 50,
      exit_fee_paise: 60,
      gross_pnl_paise: 5000,
      net_pnl_paise: 4890,
      exit_reason: 'mis_cutoff',
      signal_confidence: 0.72,
      entry_at: '2026-12-15T04:50:00+00:00',
      exit_at: '2026-12-15T09:35:00+00:00',
      entry_price_inr: 200,
      exit_price_inr: 210,
      gross_pnl_inr: 50,
      fees_inr: 1.1,
      net_pnl_inr: 48.9,
    },
  ];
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

test('strategy research dashboard renders isolated portfolios, entry shadow, analytics, explanations, sessions and exports', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];
  const unexpectedRequests: string[] = [];
  const tradeRequestUrls: string[] = [];
  const configPosts: Record<string, any>[] = [];
  const exportPosts: Record<string, any>[] = [];
  const downloadRequests: string[] = [];
  const detailRequests: string[] = [];

  let configState = baseConfig();
  const metrics = metricsFixture();
  const comparison = comparisonFixture();
  const trades = tradesFixture();
  const sessions = sessionsFixture();
  const marketData = marketDataFixture();
  const equity = {
    session_id: mainSessionId,
    portfolios: {
      opening_range: [
        { at: '2026-12-15T04:45:00+00:00', equity_paise: 10000000, equity_inr: 100000 },
        { at: '2026-12-15T05:00:00+00:00', equity_paise: 10009780, equity_inr: 100097.8 },
      ],
      momentum: [
        { at: '2026-12-15T04:30:00+00:00', equity_paise: 10000000, equity_inr: 100000 },
        { at: '2026-12-15T05:01:00+00:00', equity_paise: 10004890, equity_inr: 100048.9 },
      ],
      vwap: [
        { at: '2026-12-15T05:00:00+00:00', equity_paise: 10000000, equity_inr: 100000 },
      ],
    },
  };
  const exportsState: Record<string, Record<string, any>[]> = {
    [mainSessionId]: [
      {
        export_id: 'exp-1',
        session_id: mainSessionId,
        generated_at: '2026-12-15T09:40:00+00:00',
        session_date: '2026-12-15',
        classification: 'synthetic_paper',
        completion_status: 'complete',
        report_sha256: 'a'.repeat(64),
        json_path: 'C:/tmp/research/reports/exp-1/morning_report.json',
        csv_path: 'C:/tmp/research/reports/exp-1/morning_report.csv',
        html_path: 'C:/tmp/research/reports/exp-1/morning_report.html',
        sections: 15,
        formats: 'json,csv,html',
      },
    ],
    [incompleteSessionId]: [],
  };
  const statusFixture = {
    system_health: {
      status: 'RECOVERING',
      message: 'The feed resumed.',
      market_data_source: 'kotak_sfeed_depth_and_rest',
      stream: {
        state: 'connected',
        subscribed: ['RELIANCE-EQ'],
        reconnects: 1,
        quote_age_by_symbol: { 'RELIANCE-EQ': 0.981 },
        quote_interval_percentiles: { p50: 1.125, p95: 1.543, p99: 1.713 },
      },
      rest_fallback_active: true,
      rest_spacing: { request_intervals_measured: 19, minimum_request_interval_seconds: 6.5 },
      positions_awaiting_quotes: ['HDFCBANK-EQ'],
      portfolios: ['opening_range', 'momentum', 'vwap'],
      worker_active: true,
      sqlite_status: 'AVAILABLE',
      open_positions: 1,
    },
    enabled: true,
    state: 'running',
    paused: false,
    error: null,
    evaluation_mode: 'independent',
    signal_mode: 'historical',
    session_id: 'sess-live-1',
    strategies: ['opening_range', 'momentum', 'vwap'],
    live: true,
    outcome: { status: 'running', detail: 'Strategy scan complete.' },
    scan: { as_of: '2026-12-14', universe_size: 10 },
    scan_error: null,
    quote_source: 'synthetic_quotes',
    data_source: 'synthetic_cache',
    rejections_count: 2,
    portfolios: [
      {
        strategy: 'opening_range',
        portfolio: 'opening_range',
        session_id: 'sess-live-1',
        source: 'live_controller',
        live: true,
        settings: settings('opening_range'),
        starting_capital_inr: 100000,
        cash_inr: 100097.8,
        equity_inr: 100097.8,
        realized_pnl_inr: 97.8,
        unrealized_pnl_inr: 0,
        fees_paid_inr: 2.2,
        max_drawdown_paise: 0,
        open_positions: 0,
        closed_trades: 2,
        metrics: metrics.opening_range,
        updated_at: '2026-12-15T05:00:00+00:00',
      },
      {
        strategy: 'momentum',
        portfolio: 'momentum',
        session_id: 'sess-live-1',
        source: 'live_controller',
        live: true,
        settings: settings('momentum'),
        starting_capital_inr: 100000,
        cash_inr: 100048.9,
        equity_inr: 100048.9,
        realized_pnl_inr: 48.9,
        unrealized_pnl_inr: 0,
        fees_paid_inr: 1.1,
        max_drawdown_paise: 0,
        open_positions: 0,
        closed_trades: 1,
        metrics: metrics.momentum,
        updated_at: '2026-12-15T05:00:00+00:00',
      },
      {
        strategy: 'vwap',
        portfolio: 'vwap',
        session_id: 'sess-live-1',
        source: 'live_controller',
        live: true,
        settings: settings('vwap'),
        starting_capital_inr: 100000,
        cash_inr: 100000,
        equity_inr: 100000,
        realized_pnl_inr: 0,
        unrealized_pnl_inr: 0,
        fees_paid_inr: 0,
        max_drawdown_paise: 0,
        open_positions: 0,
        closed_trades: 0,
        metrics: metrics.vwap,
        updated_at: '2026-12-15T05:00:00+00:00',
      },
    ],
    latest_session_id: mainSessionId,
    journal_session_count: 2,
    accounting_note: 'Each portfolio is accounted separately in paise; virtual accounts are never pooled.',
    disclosures: ['PAPER only; no real broker orders are submitted.'],
  };
  const details: Record<string, any> = {
    [mainSessionId]: {
      ...sessions[0],
      portfolios: [
        {
          session_id: mainSessionId,
          strategy: 'opening_range',
          portfolio: 'opening_range',
          starting_capital_inr: 100000,
          cash_inr: 100097.8,
          equity_inr: 100097.8,
          realized_pnl_inr: 97.8,
          fees_paid_inr: 2.2,
          unrealized_pnl_inr: 0,
          open_positions: 0,
          closed_trades: 2,
          analytics: metrics.opening_range,
        },
        {
          session_id: mainSessionId,
          strategy: 'momentum',
          portfolio: 'momentum',
          starting_capital_inr: 100000,
          cash_inr: 100048.9,
          equity_inr: 100048.9,
          realized_pnl_inr: 48.9,
          fees_paid_inr: 1.1,
          unrealized_pnl_inr: 0,
          open_positions: 0,
          closed_trades: 1,
          analytics: metrics.momentum,
        },
        {
          session_id: mainSessionId,
          strategy: 'vwap',
          portfolio: 'vwap',
          starting_capital_inr: 100000,
          cash_inr: 100000,
          equity_inr: 100000,
          realized_pnl_inr: 0,
          fees_paid_inr: 0,
          unrealized_pnl_inr: 0,
          open_positions: 0,
          closed_trades: 0,
          analytics: metrics.vwap,
        },
      ],
      equity,
      market_data: marketData,
      rejections_summary: {
        total: 2,
        by_category: { risk: 1, signal: 1 },
        by_strategy: { opening_range: 1, momentum: 1 },
        top_reasons: [{ reason: 'Max daily entries reached.', count: 1 }],
      },
      provenance: { report_source: 'paper_report' },
    },
    [incompleteSessionId]: {
      ...sessions[1],
      portfolios: [
        {
          session_id: incompleteSessionId,
          strategy: 'opening_range',
          portfolio: 'opening_range',
          starting_capital_inr: 100000,
          cash_inr: 99800,
          equity_inr: 99900,
          realized_pnl_inr: 0,
          fees_paid_inr: 0.5,
          unrealized_pnl_inr: -100,
          open_positions: 1,
          closed_trades: 0,
          analytics: zeroMetrics(),
        },
      ],
      equity: { session_id: incompleteSessionId, portfolios: {} },
      market_data: marketDataFixture(incompleteSessionId),
      rejections_summary: { total: 0, by_category: {}, by_strategy: {}, top_reasons: [] },
      provenance: { report_source: 'paper_report' },
    },
  };
  const explanations: Record<string, any> = {
    'trade-orb-1': {
      session_id: mainSessionId,
      trade_key: 'trade-orb-1',
      trade: trades[0],
      portfolio: { ...statusFixture.portfolios[0] },
      metrics: metrics.opening_range,
      signal: {
        signal_key: 'sig-orb-1',
        session_id: mainSessionId,
        strategy: 'opening_range',
        symbol: 'TEST-EQ',
        token: '12345',
        side: 'BUY',
        confidence: 0.78,
        entry_paise: 10000,
        stop_paise: 9700,
        target_paise: 10500,
        reason: 'Breakout above opening range high.',
        as_of: '2026-12-14',
        observed_at: '2026-12-15T04:44:00+00:00',
        data_source: 'historical_cache',
      },
      signals: [],
      fills: [
        {
          fill_key: 'fill-1',
          session_id: mainSessionId,
          portfolio: 'opening_range',
          strategy: 'opening_range',
          symbol: 'TEST-EQ',
          side: 'BUY',
          quantity: 10,
          price_paise: 10000,
          fee_paise: 50,
          pnl_paise: null,
          at: '2026-12-15T04:45:00+00:00',
          reason: 'Breakout above opening range high.',
          exit_reason: null,
        },
        {
          fill_key: 'fill-2',
          session_id: mainSessionId,
          portfolio: 'opening_range',
          strategy: 'opening_range',
          symbol: 'TEST-EQ',
          side: 'SELL',
          quantity: 10,
          price_paise: 10500,
          fee_paise: 60,
          pnl_paise: 4890,
          at: '2026-12-15T05:00:00+00:00',
          reason: null,
          exit_reason: 'target',
        },
      ],
      related_rejections: [
        {
          rejection_key: 'rej-1',
          session_id: mainSessionId,
          strategy: 'opening_range',
          symbol: 'TEST-EQ',
          category: 'risk',
          reason: 'Max daily entries reached.',
          recorded_at: '2026-12-15T05:10:00+00:00',
        },
      ],
      portfolio_settings: settings('opening_range'),
      accounting: {
        entry_price_inr: 100,
        exit_price_inr: 105,
        quantity: 10,
        gross_pnl_inr: 50,
        gross_pnl_paise: 5000,
        entry_fee_inr: 0.5,
        entry_fee_paise: 50,
        exit_fee_inr: 0.6,
        exit_fee_paise: 60,
        total_fees_inr: 1.1,
        total_fees_paise: 110,
        net_pnl_inr: 48.9,
        net_pnl_paise: 4890,
        formula:
          'gross_pnl_paise = (exit_price_paise - entry_price_paise) * quantity; '
          + 'net_pnl_paise = gross_pnl_paise - entry_fee_paise - exit_fee_paise. '
          + 'Modeled slippage is embedded in simulated fill prices.',
        slippage_double_counted: false,
        charges_estimated: true,
      },
      entry_explanation:
        'opening_range opened a simulated BUY position in TEST-EQ for 10 share(s) at INR 100.00. '
        + 'Matching observed opening_range BUY signal: Breakout above opening range high. (confidence 0.78). '
        + 'Signal entry INR 100.00, stop INR 97.00, target INR 105.00.',
      exit_explanation:
        'Simulated target exit triggered when the bid reached the position target level.',
      provenance: {
        session_id: mainSessionId,
        classification: 'synthetic_paper',
        data_label: 'synthetic',
        evaluation_mode: 'independent',
        signal_mode: 'historical',
        session_date: '2026-12-15',
        completion_status: 'complete',
        outcome_status: 'complete',
        paper_only: true,
        live_auto_enabled: false,
        real_orders_submitted: 0,
      },
      metrics_snapshot: {
        total_trades: 2,
        win_rate: 1.0,
        net_pnl_inr: 97.8,
        fees_inr: 2.2,
        profit_factor: null,
        evidence_level: 'sufficient',
        insufficient_evidence: false,
        unavailable_metrics: { profit_factor: 'No losing closed trades.' },
      },
      disclosures: [
        'This explanation restates recorded simulated PAPER evidence; it is not investment advice.',
      ],
      investment_advice: false,
    },
  };

  await page.route('**/api/strategy-research/**', async route => {
    trackHeader(route, invalidHeaders);
    const request = route.request();
    const method = request.method();
    const url = new URL(request.url());
    const path = url.pathname;

    if (path === '/api/strategy-research/config' && method === 'GET') {
      await route.fulfill({ json: configState });
      return;
    }
    if (path === '/api/strategy-research/config' && method === 'POST') {
      const body = request.postDataJSON();
      configPosts.push(body);
      const nextPortfolios = { ...configState.portfolios };
      for (const [name, values] of Object.entries(body.portfolios ?? {})) {
        nextPortfolios[name] = {
          ...nextPortfolios[name],
          ...(values as Record<string, any>),
          strategy: name,
        };
      }
      configState = {
        ...configState,
        saved: true,
        enabled: Boolean(body.enabled),
        strategies: body.strategies,
        evaluation_mode: body.evaluation_mode,
        signal_mode: body.signal_mode,
        portfolios_active: body.evaluation_mode === 'independent',
        portfolios: nextPortfolios,
        portfolio_overrides: body.portfolios ?? {},
      };
      await route.fulfill({ json: configState });
      return;
    }
    if (path === '/api/strategy-research/status' && method === 'GET') {
      await route.fulfill({ json: statusFixture });
      return;
    }
    if (path === '/api/strategy-research/sessions' && method === 'GET') {
      await route.fulfill({ json: { count: sessions.length, sessions } });
      return;
    }
    const sessionMatch = path.match(/^\/api\/strategy-research\/sessions\/([^/]+)$/);
    if (sessionMatch && method === 'GET') {
      const id = decodeURIComponent(sessionMatch[1]);
      detailRequests.push(id);
      const detail = details[id];
      if (!detail) {
        await route.fulfill({ status: 404, json: { detail: 'Unknown session.' } });
        return;
      }
      await route.fulfill({ json: detail });
      return;
    }
    if (path === '/api/strategy-research/comparison' && method === 'GET') {
      await route.fulfill({ json: comparison });
      return;
    }
    if (path === '/api/strategy-research/metrics' && method === 'GET') {
      await route.fulfill({
        json: {
          session_id: mainSessionId,
          metrics,
          comparison,
          accounting: 'decimal_paise',
          notes: [
            'Closed round trips are the unit of realized performance; entry and exit fees are counted once.',
          ],
        },
      });
      return;
    }
    if (path === '/api/strategy-research/equity-history' && method === 'GET') {
      await route.fulfill({ json: equity });
      return;
    }
    if (path === '/api/strategy-research/trades' && method === 'GET') {
      tradeRequestUrls.push(`${path}${url.search}`);
      const sid = url.searchParams.get('session_id') ?? mainSessionId;
      let rows = sid === incompleteSessionId ? [] : trades;
      const strategy = url.searchParams.get('strategy');
      if (strategy) rows = rows.filter(item => item.strategy === strategy);
      const symbol = url.searchParams.get('symbol');
      if (symbol) rows = rows.filter(item => item.symbol === symbol);
      const exitReason = url.searchParams.get('exit_reason');
      if (exitReason) rows = rows.filter(item => item.exit_reason === exitReason);
      const limit = Number(url.searchParams.get('limit') ?? '200');
      rows = rows.slice(0, limit);
      await route.fulfill({ json: { session_id: sid, count: rows.length, trades: rows } });
      return;
    }
    const explainMatch = path.match(/^\/api\/strategy-research\/trades\/([^/]+)\/explain$/);
    if (explainMatch && method === 'GET') {
      const key = decodeURIComponent(explainMatch[1]);
      const explanation = explanations[key];
      if (!explanation) {
        await route.fulfill({ status: 404, json: { detail: 'Trade not found.' } });
        return;
      }
      await route.fulfill({ json: explanation });
      return;
    }
    if (path === '/api/strategy-research/entry-validation-shadow' && method === 'GET') {
      const baseline = { net_pnl_paise: -5000, sample_size: 1, profit_factor: 0, expectancy_paise: -5000, win_rate: 0 };
      const summary = {
        baseline, observed_entries: 1, open_observed_entries: 0, uncaptured_closed_trades: 0,
        missing_evidence: { executable_ask: 1 }, overlaps: [], combinations: [],
        independent: [{
          rules: ['scan_age_over_60s'], net_pnl_paise: 0, sample_size: 0, profit_factor: null,
          expectancy_paise: null, win_rate: null, trades_flagged: 1,
          losing_trades_avoided: 1, profitable_trades_missed: 0, missing_rule_evidence: 0,
        }],
      };
      await route.fulfill({ json: {
        cohort: { classification: 'synthetic_paper', evaluation_mode: 'independent', signal_mode: 'historical' },
        capture_available: true, primary_scan_age_seconds: 60,
        cumulative: summary, daily: { '2026-12-15': summary },
        entries: [{
          entry_id: 'entry-1', symbol: 'ICICIBANK', strategy: 'vwap', book: 'vwap', quantity: 10,
          entry_evaluated_at: '2026-12-15T05:00:00Z', scan_observed_at: '2026-12-15T04:58:00Z',
          source_candle_closed_at: null, quote_at: null, scan_age_seconds: 120, candle_age_seconds: null,
          quote_age_seconds: null, quote_source: 'synthetic', bid_paise: 164990, ask_paise: null,
          modeled_fill_paise: 165000, stop_paise: 164999, target_paise: 166000,
          net_pnl_paise: -5000, rules: { scan_age_over_60s: true, stop_at_or_above_ask: null },
          missing_evidence: ['executable_ask'], prior_exit_ages_seconds: { strategy_stop_exit: 0 },
          costs: { break_even_bid_paise: 165100 },
        }],
      } });
      return;
    }
    if (path === '/api/strategy-research/market-data' && method === 'GET') {
      const sid = url.searchParams.get('session_id') ?? mainSessionId;
      await route.fulfill({ json: marketDataFixture(sid) });
      return;
    }
    if (path === '/api/strategy-research/reports' && method === 'GET') {
      const sid = url.searchParams.get('session_id') ?? mainSessionId;
      const list = exportsState[sid] ?? [];
      await route.fulfill({ json: { count: list.length, exports: list } });
      return;
    }
    if (path === '/api/strategy-research/reports/export' && method === 'POST') {
      const body = request.postDataJSON();
      exportPosts.push(body);
      const sid = String(body.session_id);
      const list = exportsState[sid] ?? (exportsState[sid] = []);
      const record = {
        export_id: `exp-${list.length + 1}`,
        session_id: sid,
        generated_at: '2026-12-15T09:45:00+00:00',
        session_date: '2026-12-15',
        classification: 'synthetic_paper',
        completion_status: 'complete',
        report_sha256: 'c'.repeat(64),
        json_path: 'C:/tmp/research/reports/exp-2/morning_report.json',
        csv_path: 'C:/tmp/research/reports/exp-2/morning_report.csv',
        html_path: 'C:/tmp/research/reports/exp-2/morning_report.html',
        sections: 15,
        formats: 'json,csv,html',
      };
      list.unshift(record);
      await route.fulfill({
        json: {
          export: record,
          section_count: 15,
          sections: Array.from({ length: 15 }, (_, index) => ({
            order: index + 1,
            section_id: `section-${index + 1}`,
            title: `Section ${index + 1}`,
            status: 'available',
            summary: 'simulated PAPER evidence',
          })),
          downloads: {
            json: `/api/strategy-research/reports/${record.export_id}/download/json`,
            csv: `/api/strategy-research/reports/${record.export_id}/download/csv`,
            html: `/api/strategy-research/reports/${record.export_id}/download/html`,
          },
        },
      });
      return;
    }
    const downloadMatch = path.match(/^\/api\/strategy-research\/reports\/([^/]+)\/download\/(json|csv|html)$/);
    if (downloadMatch && method === 'GET') {
      const [, exportId, format] = downloadMatch;
      downloadRequests.push(`${exportId}/${format}`);
      const content = format === 'json'
        ? JSON.stringify({
            section_count: 15,
            paper_only: true,
            live_auto_enabled: false,
            investment_recommendations: [],
            no_investment_recommendations: true,
            sections: Array.from({ length: 15 }, (_, index) => ({ order: index + 1 })),
          })
        : format === 'csv'
          ? 'order,section_id\n1,report_metadata\n'
          : '<html><body>PAPER only: yes; No investment recommendations.</body></html>';
      const contentType = format === 'json'
        ? 'application/json; charset=utf-8'
        : format === 'csv'
          ? 'text/csv; charset=utf-8'
          : 'text/html; charset=utf-8';
      await route.fulfill({
        status: 200,
        headers: {
          'content-type': contentType,
          'content-disposition': `attachment; filename="strategy-research-${exportId}.${format}"`,
        },
        body: content,
      });
      return;
    }
    unexpectedRequests.push(`${method} ${path}`);
    await route.fulfill({ status: 404, json: { detail: `Unexpected request ${method} ${path}` } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Strategy Research' }).click();
  await expect(page.getByRole('heading', { name: 'STRATEGY RESEARCH' })).toBeVisible();
  const shadowRegion = page.getByRole('region', { name: 'Entry Validation Shadow' });
  await expect(shadowRegion.getByRole('row', { name: /baseline/i })).toContainText('-₹50.00');
  await expect(shadowRegion.getByRole('row', { name: /scan age over 60s/ })).toContainText('₹0.00');
  await shadowRegion.getByLabel('Comparison period').selectOption('2026-12-15');
  await shadowRegion.getByText(/ICICIBANK · vwap/).click();
  await expect(shadowRegion).toContainText('120.000 s');
  await expect(shadowRegion).toContainText('stop at or above ask');

  const configRegion = page.getByRole('region', { name: 'Session configuration' });
  const monitor = page.getByRole('region', { name: 'Live strategy monitor' });
  const comparisonRegion = page.getByRole('region', { name: 'Side-by-side comparison' });
  const analyticsRegion = page.getByRole('region', { name: 'Visual analytics' });
  const tradeExplorer = page.getByRole('region', { name: 'Trade explorer' });
  const whyRegion = page.getByRole('region', { name: 'Why this trade?' });
  const sessionsRegion = page.getByRole('region', { name: 'Historical session explorer' });
  const detailRegion = page.getByRole('region', { name: 'Selected session detail and morning report' });
  const marketRegion = page.getByRole('region', { name: 'Market data health' });

  // 1. Session configuration: strategies, independent sleeves, validation and save.
  await expect(configRegion).toContainText('Source: dashboard_setup');
  await expect(configRegion).toContainText('Saved setup: yes');
  await expect(configRegion).toContainText('Default evaluation mode: shared');
  await expect(configRegion.getByLabel('Evaluation mode')).toHaveValue('independent');
  await expect(configRegion.getByLabel('Signal mode')).toHaveValue('historical');
  await expect(configRegion.locator('.research-config-card')).toHaveCount(3);
  await expect(configRegion.getByRole('checkbox', { name: /VWAP reversion/ })).toBeChecked();
  await configRegion.getByRole('checkbox', { name: /VWAP reversion/ }).uncheck();
  await expect(configRegion.locator('.research-config-card')).toHaveCount(2);
  await configRegion.getByRole('checkbox', { name: /VWAP reversion/ }).check();
  await expect(configRegion.locator('.research-config-card')).toHaveCount(3);
  await configRegion.getByLabel('Evaluation mode').selectOption('shared');
  await expect(configRegion.locator('.research-config-card')).toHaveCount(0);
  await expect(configRegion).toContainText('Shared mode preserves the existing single PAPER simulation book.');
  await configRegion.getByLabel('Evaluation mode').selectOption('independent');
  const momentumConfig = configRegion.locator('.research-config-card', { hasText: 'Momentum (EMA/RSI)' });
  await momentumConfig.getByLabel('Starting capital (INR)').fill('125000');
  await momentumConfig.getByLabel('Max entries/day').fill('0');
  await configRegion.getByRole('button', { name: 'Save strategy configuration' }).click();
  await expect(configRegion.getByRole('alert'))
    .toContainText('Momentum (EMA/RSI): Max entries/day must be an integer between 1 and 100.');
  expect(configPosts).toHaveLength(0);
  await momentumConfig.getByLabel('Max entries/day').fill('4');
  await configRegion.getByRole('button', { name: 'Save strategy configuration' }).click();
  await expect(configRegion.getByRole('status'))
    .toContainText('Strategy configuration saved. Independent PAPER portfolios use isolated sleeves.');
  expect(configPosts).toHaveLength(1);
  expect(configPosts[0].enabled).toBe(true);
  expect(configPosts[0].strategies).toEqual(['opening_range', 'momentum', 'vwap']);
  expect(configPosts[0].evaluation_mode).toBe('independent');
  expect(configPosts[0].signal_mode).toBe('historical');
  expect(configPosts[0].portfolios.momentum.starting_capital_inr).toBe(125000);
  expect(configPosts[0].portfolios.momentum.max_entries_per_day).toBe(4);
  expect(configPosts[0].portfolios.opening_range.starting_capital_inr).toBe(100000);
  expect(configPosts[0].portfolios.vwap.max_concurrent_positions).toBe(2);
  expect(configPosts[0].live_auto_enabled).toBeUndefined();
  await expect(momentumConfig.getByLabel('Starting capital (INR)')).toHaveValue('125000');
  await expect(configRegion).toContainText('PAPER is the default execution mode; LIVE_AUTO remains disabled.');

  // 2. Live strategy monitor: three isolated portfolio books.
  await expect(monitor).toContainText('State: running');
  await expect(monitor).toContainText('Live controller: running');
  await expect(monitor).toContainText('Evaluation mode: independent');
  await expect(monitor).toContainText('Signal mode: historical');
  await expect(monitor).toContainText('Session: sess-live-1');
  await expect(monitor).toContainText('Latest recorded session: sess-complete-1');
  await expect(monitor).toContainText('Journal sessions: 2');
  await expect(monitor).toContainText('Data source: synthetic_cache');
  await expect(monitor).toContainText('Quote source: synthetic_quotes');
  await expect(monitor).toContainText('Rejections recorded: 2');
  await expect(monitor).toContainText('Outcome: running — Strategy scan complete.');
  await expect(monitor).toContainText('Each portfolio is accounted separately in paise; virtual accounts are never pooled.');
  await expect(monitor).toContainText('PAPER only; no real broker orders are submitted.');
  const orbMonitor = monitor.getByRole('region', { name: 'opening_range portfolio monitor' });
  const momentumMonitor = monitor.getByRole('region', { name: 'momentum portfolio monitor' });
  const vwapMonitor = monitor.getByRole('region', { name: 'vwap portfolio monitor' });
  await expect(orbMonitor).toContainText('Opening range (ORB)');
  await expect(orbMonitor).toContainText('live PAPER controller');
  await expect(orbMonitor).toContainText('Simulated cash');
  await expect(orbMonitor).toContainText('100.0%');
  await expect(orbMonitor).toContainText('97.80');
  await expect(orbMonitor).toContainText('Unavailable');
  await expect(momentumMonitor).toContainText('Momentum (EMA/RSI)');
  await expect(momentumMonitor).toContainText('Closed trades');
  await expect(vwapMonitor).toContainText('VWAP reversion');
  await expect(vwapMonitor).toContainText('Insufficient closed-trade evidence for comparative metrics (none).');

  // 3. Side-by-side comparison with withheld ranking and insufficient evidence.
  await expect(comparisonRegion).toContainText('Comparison status: partial_insufficient_evidence');
  await expect(comparisonRegion).toContainText('Minimum trades for evidence: 1');
  await expect(comparisonRegion).toContainText('Promotion: research_only_not_promoted · Auto-promoted: no');
  await expect(comparisonRegion).toContainText(
    'Ranking withheld until every portfolio has sufficient closed-trade evidence.',
  );
  await expect(comparisonRegion).toContainText('Insufficient evidence portfolios: vwap');
  const vwapComparisonRow = comparisonRegion.locator('tr', { hasText: 'VWAP reversion' });
  await expect(vwapComparisonRow).toContainText('Insufficient evidence: No closed trades.');
  await expect(vwapComparisonRow).toContainText('Unavailable');
  const orbComparisonRow = comparisonRegion.locator('tr', { hasText: 'Opening range (ORB)' });
  await expect(orbComparisonRow).toContainText('Available');
  await expect(orbComparisonRow).toContainText('100.0%');
  await expect(orbComparisonRow).toContainText('0.10%');
  await expect(comparisonRegion).toContainText(
    'Each portfolio is compared independently; virtual accounts are never combined or offset.',
  );

  // 4. Visual analytics: SVG equity curve, net P&L bars, explicit unavailable metrics.
  const systemHealth = page.getByRole('region', { name: 'System Health' });
  await expect(systemHealth).toContainText('RECOVERING');
  await expect(systemHealth).toContainText('kotak_sfeed_depth_and_rest');
  await expect(systemHealth).toContainText('HDFCBANK-EQ');
  await expect(systemHealth).toContainText('6.500 s');
  await expect(systemHealth).toContainText('1.543 s');
  await systemHealth.getByText('Streaming quote ages by symbol').click();
  await expect(systemHealth.getByText('0.981 s')).toBeVisible();
  const equityChart = page.getByRole('img', { name: 'Equity curve chart for each PAPER strategy portfolio' });
  await expect(equityChart.getByText('10:00 IST')).toBeVisible();
  await expect(equityChart.getByText('10:31 IST')).toBeVisible();
  await expect(analyticsRegion.getByRole('img', {
    name: 'Equity curve chart for each PAPER strategy portfolio',
  })).toBeVisible();
  await expect(analyticsRegion.getByRole('img', {
    name: 'Bar chart of net realized P and L per PAPER strategy portfolio',
  })).toBeVisible();
  await expect(analyticsRegion.locator('figure.research-chart')).toHaveCount(2);
  await expect(analyticsRegion).toContainText('Equity curve per isolated portfolio (INR)');
  await expect(analyticsRegion).toContainText('Net realized P&L by portfolio (INR, fees included once)');
  await expect(analyticsRegion).toContainText('Opening range (ORB)');
  await expect(analyticsRegion).toContainText('Explicit unavailable metrics');
  await expect(analyticsRegion).toContainText('opening_range · profit_factor: No losing closed trades.');
  await expect(analyticsRegion).toContainText('vwap · win_rate: No closed trades.');
  await expect(analyticsRegion).toContainText(
    'Closed round trips are the unit of realized performance; entry and exit fees are counted once.',
  );
  const performanceTable = analyticsRegion.getByRole('table').filter({
    has: page.getByRole('columnheader', { name: 'Win rate', exact: true }),
  });
  const analyticsOrbRow = performanceTable.locator('tr', { hasText: 'Opening range (ORB)' });
  await expect(analyticsOrbRow).toContainText('100.0%');
  await expect(analyticsOrbRow).toContainText('97.80');
  await expect(performanceTable.locator('tr', { hasText: 'VWAP reversion' }))
    .toContainText('Insufficient evidence (none)');

  // 5. Trade explorer: filters round-trip through the API and reset.
  await expect(tradeExplorer).toContainText('Showing 2 of 2 persisted simulated trade(s).');
  await expect(tradeExplorer.locator('tr', { hasText: 'TEST-EQ' })).toContainText('target');
  await expect(tradeExplorer.locator('tr', { hasText: 'MOM-EQ' })).toContainText('mis_cutoff');
  await tradeExplorer.getByLabel('Strategy filter').selectOption('opening_range');
  await expect(tradeExplorer).toContainText('Showing 1 of 1 persisted simulated trade(s).');
  await expect(tradeExplorer.locator('tr', { hasText: 'TEST-EQ' })).toBeVisible();
  await expect(tradeExplorer.locator('tr', { hasText: 'MOM-EQ' })).toHaveCount(0);
  await tradeExplorer.getByRole('button', { name: 'Reset filters' }).click();
  await expect(tradeExplorer).toContainText('Showing 2 of 2 persisted simulated trade(s).');
  await tradeExplorer.getByLabel('Symbol filter').fill('mom-eq');
  await expect(tradeExplorer).toContainText('Showing 1 of 1 persisted simulated trade(s).');
  await expect(tradeExplorer.locator('tr', { hasText: 'MOM-EQ' })).toBeVisible();
  await tradeExplorer.getByRole('button', { name: 'Reset filters' }).click();
  await expect(tradeExplorer).toContainText('Showing 2 of 2 persisted simulated trade(s).');
  await tradeExplorer.getByLabel('Exit reason filter').selectOption('target');
  await expect(tradeExplorer).toContainText('Showing 1 of 1 persisted simulated trade(s).');
  await expect(tradeExplorer.locator('tr', { hasText: 'TEST-EQ' })).toBeVisible();
  await tradeExplorer.getByRole('button', { name: 'Reset filters' }).click();
  await expect(tradeExplorer).toContainText('Showing 2 of 2 persisted simulated trade(s).');
  expect(tradeRequestUrls.some(url => url.includes('strategy=opening_range'))).toBe(true);
  expect(tradeRequestUrls.some(url => url.includes('symbol=MOM-EQ'))).toBe(true);
  expect(tradeRequestUrls.some(url => url.includes('exit_reason=target'))).toBe(true);
  expect(tradeRequestUrls.every(url => url.includes('limit=200'))).toBe(true);

  // 6. Why this trade? decision transparency.
  await expect(whyRegion).toContainText('Select a trade in the Trade explorer to inspect why the PAPER engine acted.');
  await tradeExplorer.getByRole('button', { name: 'Explain trade' }).first().click();
  await expect(whyRegion).toContainText('Trade key: trade-orb-1');
  await expect(whyRegion).toContainText(
    'opening_range opened a simulated BUY position in TEST-EQ for 10 share(s) at INR 100.00.',
  );
  await expect(whyRegion).toContainText('Breakout above opening range high.');
  await expect(whyRegion).toContainText('Simulated target exit triggered when the bid reached the position target level.');
  await expect(whyRegion).toContainText('Confidence: 0.78');
  await expect(whyRegion).toContainText('Source: historical_cache');
  await expect(whyRegion).toContainText('Total modeled fees');
  await expect(whyRegion).toContainText('1.10');
  await expect(whyRegion).toContainText('Modeled slippage embedded in fill prices: yes');
  await expect(whyRegion).toContainText('Charges estimated (not reconciled): yes');
  await expect(whyRegion).toContainText('Slippage double counted: no');
  await expect(whyRegion.locator('tr', { hasText: 'BUY' })).toContainText('100.00');
  await expect(whyRegion.locator('tr', { hasText: 'SELL' })).toContainText('105.00');
  await expect(whyRegion).toContainText('risk: Max daily entries reached.');
  await expect(whyRegion).toContainText('Paper only: yes');
  await expect(whyRegion).toContainText('LIVE_AUTO enabled: no');
  await expect(whyRegion).toContainText('Real orders submitted: 0');
  await expect(whyRegion).toContainText('not investment advice');
  await expect(tradeExplorer.locator('tr.research-selected-row', { hasText: 'TEST-EQ' })).toBeVisible();

  // 7. Historical session explorer, selected session detail and morning report exports.
  await expect(sessionsRegion).toContainText('Synthetic PAPER');
  await expect(sessionsRegion).toContainText('synthetic');
  await expect(sessionsRegion).toContainText('Historical cache PAPER');
  await expect(sessionsRegion).toContainText('incomplete (incomplete)');
  await expect(sessionsRegion).toContainText('opening_range, momentum, vwap');
  const sessionSelect = page.getByLabel('Research session');
  await expect(sessionSelect.locator('option')).toHaveCount(3);
  await expect(sessionSelect).toHaveValue('');
  await expect(detailRegion).toContainText('Session sess-complete-1');
  await expect(detailRegion).toContainText('Classification: Synthetic PAPER');
  await expect(detailRegion).toContainText('Completion: complete');
  await expect(detailRegion).toContainText('Evaluation mode: independent');
  await expect(detailRegion).toContainText('Signal mode: historical');
  await expect(detailRegion).toContainText('Data label: synthetic');
  await expect(detailRegion).toContainText(
    'Outcome: complete — Reached the configured close; end-of-session performance report saved.',
  );
  await expect(detailRegion).toContainText('Report SHA-256:');
  await expect(detailRegion).toContainText('Provenance: report_source: paper_report');
  await expect(detailRegion).toContainText('Recorded rejections: 2');
  await expect(detailRegion.locator('tr', { hasText: 'Opening range (ORB)' })).toContainText('2');
  await expect(detailRegion).toContainText('Morning report exports (15 sections)');
  const firstExportRow = detailRegion.locator('tr', { hasText: 'exp-1' });
  await expect(firstExportRow).toContainText('Synthetic PAPER');
  await expect(firstExportRow).toContainText('15');
  await expect(firstExportRow.getByRole('button', { name: 'JSON' })).toBeVisible();
  await expect(firstExportRow.getByRole('button', { name: 'CSV' })).toBeVisible();
  await expect(firstExportRow.getByRole('button', { name: 'HTML' })).toBeVisible();

  await detailRegion.getByRole('button', { name: 'Export 15-section morning report' }).click();
  await expect(detailRegion.getByRole('status')).toContainText(
    'Morning report exported with 15 documented sections in JSON, CSV and HTML. Prior exports were preserved.',
  );
  expect(exportPosts).toHaveLength(1);
  expect(exportPosts[0]).toEqual({ session_id: mainSessionId, include_report: false });
  await expect(detailRegion.locator('tr', { hasText: 'exp-2' })).toContainText('15');
  await expect(detailRegion.locator('tr', { hasText: 'exp-1' })).toBeVisible();

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    firstExportRow.getByRole('button', { name: 'JSON' }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(`strategy-research-${mainSessionId}-exp-1.json`);
  await expect(detailRegion.getByRole('status').filter({ hasText: 'Downloaded JSON morning report export exp-1.' }))
    .toBeVisible();
  expect(downloadRequests).toContain('exp-1/json');

  // Selecting the incomplete historical session updates every panel explicitly.
  await detailRegion.locator('tr', { hasText: 'exp-1' }).waitFor();
  await sessionsRegion.locator('tr', { hasText: incompleteSessionId })
    .getByRole('button', { name: 'View session' }).click();
  await expect(sessionSelect).toHaveValue(incompleteSessionId);
  await expect(detailRegion).toContainText('Session sess-incomplete-2');
  await expect(detailRegion).toContainText('Classification: Historical cache PAPER');
  await expect(detailRegion).toContainText(
    'Completion: incomplete — incomplete session evidence',
  );
  await expect(detailRegion).toContainText(
    'Outcome: incomplete — Open PAPER position remained at configured close.',
  );
  await expect(detailRegion).toContainText(
    'No morning report exports have been saved for this session yet.',
  );
  await expect(detailRegion.locator('tr', { hasText: 'Opening range (ORB)' })).toContainText('1');
  await expect(tradeExplorer).toContainText('Showing 0 of 0 persisted simulated trade(s).');
  await expect(tradeExplorer).toContainText(
    'No simulated closed trades recorded for this session and filter.',
  );
  await expect(whyRegion).toContainText('Select a trade in the Trade explorer to inspect why the PAPER engine acted.');
  expect(detailRequests).toContain(mainSessionId);
  expect(detailRequests).toContain(incompleteSessionId);

  await sessionSelect.selectOption(mainSessionId);
  await expect(detailRegion).toContainText('Session sess-complete-1');
  await expect(detailRegion).toContainText('Completion: complete');

  // 8. Market data health: completed bars and explicit rejection reasons.
  await marketRegion.scrollIntoViewIfNeeded();
  await expect(marketRegion).toContainText('Session:');
  await expect(marketRegion).toContainText(mainSessionId);
  await expect(marketRegion).toContainText('Signal mode: historical');
  await expect(marketRegion).toContainText('Evaluation mode: independent');
  await expect(marketRegion).toContainText('Data source: historical_cache');
  await expect(marketRegion).toContainText('Quote source: synthetic_quotes');
  await expect(marketRegion).toContainText('Symbols tracked');
  await expect(marketRegion).toContainText('Symbols with bars');
  await expect(marketRegion).toContainText('Symbols with errors');
  await expect(marketRegion).toContainText('Cache written');
  await expect(marketRegion).toContainText('Holdout touched');
  await expect(marketRegion.locator('tr', { hasText: 'TEST-EQ' })).toContainText('375');
  await expect(marketRegion.locator('tr', { hasText: 'TEST-EQ' })).toContainText('Accepted');
  await expect(marketRegion.locator('tr', { hasText: 'STALE-EQ' })).toContainText('Stale quote');
  await expect(marketRegion).toContainText(
    'Completed candles only; no fabricated candles or look-ahead values are used.',
  );
  await expect(marketRegion).toContainText(
    'The research holdout is never touched by PAPER decisions.',
  );

  expect(invalidHeaders).toEqual([]);
  expect(unexpectedRequests).toEqual([]);
});

test('strategy research empty configuration and missing evidence remain explicit', async ({ page }) => {
  await mockShell(page);
  const invalidHeaders: string[] = [];
  const metrics = metricsFixture();
  const emptyProviderMetrics = {
    opening_range: zeroMetrics(),
    momentum: zeroMetrics(),
    vwap: zeroMetrics(),
  };
  const comparison = {
    session_id: null,
    comparison_status: 'no_portfolios',
    comparison_note: 'No strategy portfolios were supplied.',
    insufficient_portfolios: [],
    min_trades_for_evidence: 1,
    portfolios: [],
    ranking: [],
    ranking_withheld: true,
    promotion: 'research_only_not_promoted',
    auto_promoted: false,
    disclosures: ['No strategy is automatically promoted to live or to another portfolio.'],
  };
  const config = baseConfig({
    enabled: false,
    saved: false,
    source: 'defaults',
    evaluation_mode: 'shared',
    portfolios_active: false,
    portfolio_overrides: {},
    disclosures: ['Shared mode is preserved as the default evaluation mode for existing setups.'],
  });
  const status = {
    enabled: false,
    state: 'idle',
    paused: false,
    error: null,
    evaluation_mode: 'shared',
    signal_mode: 'historical',
    session_id: null,
    strategies: ['opening_range', 'momentum', 'vwap'],
    live: false,
    outcome: {},
    scan: null,
    scan_error: null,
    quote_source: null,
    data_source: null,
    rejections_count: 0,
    portfolios: ['opening_range', 'momentum', 'vwap'].map(name => ({
      strategy: name,
      portfolio: name,
      session_id: null,
      source: 'configuration',
      live: false,
      settings: settings(name),
      starting_capital_inr: 100000,
      cash_inr: 100000,
      equity_inr: 100000,
      realized_pnl_inr: 0,
      unrealized_pnl_inr: 0,
      fees_paid_inr: 0,
      open_positions: 0,
      closed_trades: 0,
      metrics: emptyProviderMetrics[name as keyof typeof emptyProviderMetrics],
      updated_at: null,
    })),
    latest_session_id: null,
    journal_session_count: 0,
    accounting_note: null,
    disclosures: ['PAPER is the default execution mode; LIVE_AUTO remains disabled.'],
  };
  await page.route('**/api/strategy-research/**', async route => {
    if (route.request().headers()['x-night-trader-dashboard'] !== '1') {
      invalidHeaders.push(`${route.request().method()} ${route.request().url()}`);
    }
    const url = new URL(route.request().url());
    if (url.pathname === '/api/strategy-research/config') {
      await route.fulfill({ json: config });
      return;
    }
    if (url.pathname === '/api/strategy-research/status') {
      await route.fulfill({ json: status });
      return;
    }
    if (url.pathname === '/api/strategy-research/sessions') {
      await route.fulfill({ json: { count: 0, sessions: [] } });
      return;
    }
    if (url.pathname === '/api/strategy-research/comparison') {
      await route.fulfill({ json: comparison });
      return;
    }
    if (url.pathname === '/api/strategy-research/metrics') {
      await route.fulfill({
        json: {
          session_id: null,
          metrics: {},
          comparison,
          accounting: 'decimal_paise',
          notes: ['No research session has been recorded yet; metrics are unavailable.'],
        },
      });
      return;
    }
    if (url.pathname === '/api/strategy-research/equity-history') {
      await route.fulfill({ json: { session_id: null, portfolios: {} } });
      return;
    }
    if (url.pathname === '/api/strategy-research/trades') {
      await route.fulfill({ json: { session_id: null, count: 0, trades: [] } });
      return;
    }
    if (url.pathname === '/api/strategy-research/market-data') {
      await route.fulfill({
        json: {
          session_id: null,
          symbols: [],
          counts: {
            symbols: 0,
            with_bars: 0,
            with_errors: 0,
            cache_written: false,
            holdout_touched: false,
          },
          disclosures: ['No market-data health rows have been recorded yet.'],
        },
      });
      return;
    }
    if (url.pathname === '/api/strategy-research/reports') {
      await route.fulfill({ json: { count: 0, exports: [] } });
      return;
    }
    await route.fulfill({ status: 404, json: { detail: `Unexpected request ${url.pathname}` } });
  });
  // Keep an unused reference so fixture helpers remain in sync with backend shapes.
  expect(metrics.opening_range.total_trades).toBe(2);

  await page.goto('/');
  await page.getByRole('button', { name: 'Strategy Research' }).click();
  await expect(page.getByRole('heading', { name: 'STRATEGY RESEARCH' })).toBeVisible();
  await expect(page.getByText('0 persisted research session(s)')).toBeVisible();

  const configRegion = page.getByRole('region', { name: 'Session configuration' });
  await expect(configRegion).toContainText('Source: defaults');
  await expect(configRegion).toContainText('Saved setup: no');
  await expect(configRegion).toContainText('Default evaluation mode: shared');
  await expect(configRegion).toContainText(
    'Save a Paper Session Setup first before changing strategy configuration.',
  );
  await expect(configRegion).toContainText(
    'Shared mode preserves the existing single PAPER simulation book.',
  );
  await expect(configRegion.getByRole('button', { name: 'Save strategy configuration' })).toBeDisabled();
  await configRegion.getByLabel('Evaluation mode').selectOption('independent');
  await expect(configRegion.locator('.research-config-card')).toHaveCount(3);
  await expect(configRegion).toContainText(
    'Each portfolio below has isolated simulated cash, positions, risk limits, entry counters and drawdown.',
  );
  await expect(configRegion.getByLabel('Evaluation mode').locator('option')).toHaveCount(2);
  await expect(configRegion.getByRole('button', { name: 'Save strategy configuration' })).toBeDisabled();

  const monitor = page.getByRole('region', { name: 'Live strategy monitor' });
  await expect(monitor).toContainText('State: idle');
  await expect(monitor).toContainText('Live controller: not running');
  await expect(monitor).toContainText('Evaluation mode: shared');
  await expect(monitor).toContainText('Session: pending');
  await expect(monitor).toContainText('Latest recorded session: none');
  await expect(monitor).toContainText('Journal sessions: 0');
  await expect(monitor).toContainText('Data source: unavailable');
  await expect(monitor).toContainText('Quote source: unavailable');
  await expect(monitor.getByRole('region', { name: 'opening_range portfolio monitor' }))
    .toContainText('Insufficient closed-trade evidence for comparative metrics (none).');
  await expect(monitor).toContainText('PAPER is the default execution mode; LIVE_AUTO remains disabled.');

  const comparisonRegion = page.getByRole('region', { name: 'Side-by-side comparison' });
  await expect(comparisonRegion).toContainText('Comparison status: no_portfolios');
  await expect(comparisonRegion).toContainText('No portfolio comparison records are available for this session.');
  await expect(comparisonRegion).toContainText('Ranking withheld until every portfolio has sufficient closed-trade evidence.');

  const analyticsRegion = page.getByRole('region', { name: 'Visual analytics' });
  await expect(analyticsRegion).toContainText('No equity history has been recorded for this session yet.');
  await expect(analyticsRegion).toContainText('No portfolio metrics are available for charting yet.');
  await expect(analyticsRegion).toContainText(
    'No research session has been recorded yet; metrics are unavailable.',
  );

  const tradeExplorer = page.getByRole('region', { name: 'Trade explorer' });
  await expect(tradeExplorer).toContainText('Showing 0 of 0 persisted simulated trade(s).');
  await expect(tradeExplorer).toContainText(
    'No simulated closed trades recorded for this session and filter.',
  );
  await expect(page.getByRole('region', { name: 'Why this trade?' }))
    .toContainText('Select a trade in the Trade explorer to inspect why the PAPER engine acted.');

  const sessionsRegion = page.getByRole('region', { name: 'Historical session explorer' });
  await expect(sessionsRegion).toContainText('No research sessions have been persisted yet.');
  await expect(page.getByRole('region', { name: 'Selected session detail and morning report' })).toHaveCount(0);

  const marketRegion = page.getByRole('region', { name: 'Market data health' });
  await expect(marketRegion).toContainText('Session: latest / none');
  await expect(marketRegion).toContainText('Signal mode: Unavailable');
  await expect(marketRegion).toContainText('Evaluation mode: Unavailable');
  await expect(marketRegion).toContainText('Data source: Unavailable');
  await expect(marketRegion).toContainText('Cache written');
  await expect(marketRegion).toContainText('Holdout touched');
  await expect(marketRegion).toContainText('No per-symbol market-data provenance rows have been recorded yet.');
  await expect(marketRegion).toContainText('No market-data health rows have been recorded yet.');
  expect(invalidHeaders).toEqual([]);
});

test('strategy research panels surface backend errors without fabricating data', async ({ page }) => {
  await mockShell(page);
  await page.route('**/api/strategy-research/**', route => route.fulfill({
    status: 503,
    json: { detail: 'Research journal is temporarily unavailable.' },
  }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Strategy Research' }).click();
  await expect(page.getByRole('heading', { name: 'STRATEGY RESEARCH' })).toBeVisible();

  for (const name of [
    'Session configuration',
    'Live strategy monitor',
    'Side-by-side comparison',
    'Visual analytics',
    'Trade explorer',
    'Historical session explorer',
    'Market data health',
  ]) {
    const region = page.getByRole('region', { name });
    await expect(region.getByRole('alert')).toContainText('Research journal is temporarily unavailable.');
  }
  await expect(page.getByRole('region', { name: 'Why this trade?' }))
    .toContainText('Select a trade in the Trade explorer to inspect why the PAPER engine acted.');
  await expect(page.getByText('0 persisted research session(s)')).toBeVisible();
});
