import { expect, test } from '@playwright/test';

test('dashboard submits one Kotak code, refreshes without it and saves an allocation', async ({ page }) => {
  const requests: string[] = [];
  let active = false;
  let budget = '200';
  await page.route('**/api/dashboard/kotak**', async route => {
    const request = route.request();
    if (request.method() === 'POST') {
      expect(request.headers()['x-night-trader-dashboard']).toBe('1');
      const action = new URL(request.url()).pathname.split('/').at(-1)!;
      requests.push(action);
      if (action === 'signin') {
        expect(request.postDataJSON()).toEqual({ totp: '123456' });
        active = true;
      }
      if (action === 'refresh') expect(request.postData()).toBeNull();
      if (action === 'budget') budget = request.postDataJSON().budget;
    }
    await route.fulfill({ json: {
      available_cash: '600', net_funds: '800', funds_as_of: '2026-12-08T05:01:00Z',
      connected_here: active, session: { state: active ? 'ACTIVE' : 'CLOSED', expires_at: '2026-12-08T10:01:00Z' },
      capital: { allocated: budget, deployed: '17.61', reserved: '0', remaining: budget === '500' ? '482.39' : '182.39' },
    } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Live Execution Test' }).click();
  const panel = page.getByRole('region', { name: 'Kotak connection and live-test budget' });
  await panel.getByLabel('Current Kotak TOTP').fill('123456');
  await panel.getByRole('button', { name: 'Sign in to Kotak' }).click();
  await expect(panel.getByText('Connection: active')).toBeVisible();
  await expect(panel.getByText('Session expires:', { exact: false })).toBeVisible();
  await panel.getByRole('button', { name: 'Refresh broker data' }).click();
  await panel.getByLabel('Daily live-test budget (₹)').fill('500');
  await panel.getByRole('button', { name: 'Save live-test budget' }).click();
  await expect(panel.getByText('Live-test budget saved.')).toBeVisible();
  await expect(panel.getByText('₹482.39')).toBeVisible();
  expect(requests).toEqual(['signin', 'refresh', 'budget']);
});

test('paper setup saves a budget and enables the existing website controls', async ({ page }) => {
  let configured = false;
  let state = 'idle';
  await page.route('**/api/dashboard/paper', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { config: null } });
      return;
    }
    const data = route.request().postDataJSON();
    expect(data.mode).toBe('paper');
    expect(data.starting_cash_inr).toBe(100);
    expect(data.rules.DEMO).toEqual({ buy_limit: 20, stop: 19, target: 22 });
    configured = true;
    await route.fulfill({ json: data });
  });
  await page.route('**/api/session**', async route => {
    if (route.request().method() === 'POST') state = 'running';
    await route.fulfill({ json: { enabled: configured, state, paused: false, error: null } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Paper Session Setup' }).click();
  await page.getByLabel('Starting paper balance (₹)').fill('100');
  await page.getByLabel('Stock 1 symbol').fill('DEMO');
  await page.getByLabel('Buy limit').fill('20');
  await page.getByLabel('Stop', { exact: true }).fill('19');
  await page.getByLabel('Target').fill('22');
  await page.getByRole('button', { name: 'Save paper session' }).click();
  await expect(page.getByText('Paper session settings saved.')).toBeVisible();
  await page.getByRole('button', { name: 'Start Paper Session' }).click();
  await expect(page.getByText('Watching for paper quotes')).toBeVisible();
});
