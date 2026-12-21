import { expect, test } from '@playwright/test';

test('historical panel sends coverage policy and shows selection, rejection and reconciliation context', async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  const result = {
    status: 'partial', completed: 2, total: 2, daily_only: true, sample_size: 1, master_size: 2435,
    through: '2026-12-03', coverage_target: 17, covered_symbols: 0, coverage_target_met: false,
    max_requests: 33, requests_made: 1, batch_size: 17,
    selection: [{
      symbol: 'AAA-EQ', token: '1', score: 82.5, cached_bars: 59, price_inr: 12.5,
      average_volume: 120000, reason: 'Eligible from cached liquidity and budget evidence',
    }],
    candidate_rejections: [{
      symbol: 'BBB-EQ', token: '2', stage: 'pre_retrieval', reason: 'Price above budget INR 25',
      cached_bars: 59, price_inr: 30, average_volume: 90000,
    }],
    failures: [{ symbol: 'AAA-EQ', interval: 'D', reason: 'Missing expected historical timestamps.' }],
    minute_reconciliation_failures: [{
      symbol: '20MICRONS-EQ', trade_date: '2026-11-27', unresolved_minutes: 142,
      reason: 'Minute low 177.25 differs from daily 176.00', minute_volume: 27398,
      daily_volume: 28814, volume_difference_pct: -4.914,
    }],
    coverage: [{
      symbol: 'AAA-EQ', interval: 'D', present: 40, expected: 59, reused: 40, stored: 0,
      latest: '2026-12-03T00:00:00+00:00', expected_latest: '2026-12-03T00:00:00+00:00',
      fresh: false, skipped: 0, confirmed_absent: 0, unresolved_missing: 19,
      coverage_ratio: 0.6779, target_met: false, requested_ranges: [['2026-09-05', '2026-12-03']],
    }],
    attempts: [{
      symbol: 'AAA-EQ', requested_interval: 'D', http_status: 429, broker_codes: { code: '429' },
      retry_after: '60', retry_at: '2026-12-21T12:00:00+05:30',
      from_date: '2026-09-05', to_date: '2026-12-03',
    }],
    paused_reason: 'Kotak rate limit. Retry later to resume.',
    cooldown_until: '2026-12-21T12:00:00+05:30',
  };
  await page.route('**/api/dashboard/historical-data', async route => {
    if (route.request().method() === 'POST') {
      submitted = route.request().postDataJSON();
      await route.fulfill({ status: 202, json: result });
      return;
    }
    await route.fulfill({ json: submitted ? result : { status: 'idle' } });
  });
  await page.route('**/api/dashboard/strategy-intelligence', route => route.fulfill({
    status: 503, json: { detail: 'unavailable' },
  }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Strategy Intelligence' }).click();
  await expect(page.getByRole('heading', { name: 'Historical Data' })).toBeVisible();
  await page.getByText('Kotak sign-in and historical-data permission').click();
  await expect(page.getByText(/never scrapes NSE/)).toBeVisible();
  await page.getByLabel(/Coverage target/).fill('17');
  await page.getByLabel(/Max price per share/).fill('25');
  await page.getByLabel(/Min average daily volume/).fill('50000');
  await page.getByLabel(/Max broker requests per run/).fill('33');
  await page.getByLabel(/My Kotak data terms permit/).check();
  await page.getByRole('button', { name: 'Fetch Daily Data' }).click();
  await expect.poll(() => submitted).toBeTruthy();
  expect(submitted).toEqual({
    permission_confirmed: true, daily_only: true, max_price_inr: 25,
    min_average_volume: 50000, target_size: 17, max_requests: 33,
  });
  await expect(page.getByRole('status').filter({ hasText: 'Coverage target 0/17 stocks' })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: 'Requests 1/33' })).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: 'Kotak rate limit. Retry later to resume.' })).toBeVisible();
  await page.getByText('Pre-fetch priority selection (1)').click();
  await expect(page.getByText(/Eligible from cached liquidity/)).toBeVisible();
  await page.getByText('Skipped before fetch (1)').click();
  await expect(page.getByText(/Price above budget INR 25/)).toBeVisible();
  await page.getByText('Unresolved minute/daily reconciliation sessions (1)').click();
  await expect(page.getByText(/Minute low 177.25 differs from daily 176.00/)).toBeVisible();
  await page.getByText('Coverage and latest timestamps (IST)').click();
  await expect(page.getByText(/40\/59 present/)).toBeVisible();
  await expect(page.getByText(/Requested 2026-09-05\.\.2026-12-03/)).toBeVisible();
});
