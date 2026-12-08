import { expect, test } from '@playwright/test';

test('live test shows broker evidence and only records local control requests', async ({ page }) => {
  const actions: string[] = [];
  let halted = false;
  let cancelRequested = false;
  let state = 'RECEIVED';
  let sessionState = 'ACTIVE';
  await page.route('**/api/dashboard/kotak', route => route.fulfill({
    json: { available_cash: null, net_funds: null, funds_as_of: null, capital: null,
      session: null, connected_here: false },
  }));
  await page.route('**/api/live-test**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') {
      expect(route.request().headers()['x-live-test-control']).toBe('1');
      actions.push(path);
      if (path.endsWith('/request-cancel')) cancelRequested = true;
      else if (path.endsWith('/halt')) halted = true;
      else throw new Error('Unexpected dashboard write');
      await route.fulfill({ json: { requested: cancelRequested, halted } });
      return;
    }
    await route.fulfill({ json: {
      mode: 'LIVE_TEST', halted, positions_as_of: '2026-12-07T04:31:00+00:00',
      session: {
        state: sessionState, last_successful_request_at: '2026-12-07T04:31:00+00:00',
        positions_require_attention: sessionState === 'EXPIRED',
      },
      positions: [{ token: '123', symbol: 'TST-EQ', net_quantity: 1, timestamp: '10:01 IST' }],
      orders: [{
        tag: 'INTTEST', broker_id: '12345', symbol: 'TST-EQ', side: 'B', state,
        broker_state: null, limit_price: '20.00', submitted_at: '2026-12-07T04:30:00+00:00',
        broker_timestamp: null, cancel_requested: Number(cancelRequested), executed_quantity: 0, fills: [],
      }],
    } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Live Execution Test' }).click();
  await expect(page.getByText('12345', { exact: false })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'RECEIVED' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '0 / 1' })).toBeVisible();
  await expect(page.getByText('No executions confirmed by the trade book.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Broker NSE cash delivery positions' })).toBeVisible();
  await expect(page.getByText('Kotak session: active')).toBeVisible();
  await expect(page.getByText('Last successful broker request:', { exact: false })).toBeVisible();

  state = 'PENDING';
  sessionState = 'EXPIRED';
  await page.getByRole('button', { name: 'Flag for cancellation' }).click();
  await expect(page.getByText('Kotak session: expired')).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: 'Check Kotak for positions or unconfirmed orders.' })).toBeVisible();
  await expect(page.getByText('Cancellation flagged.', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: 'Emergency Stop' }).click();
  await expect(page.getByText('Emergency stop active.', { exact: false })).toBeVisible();
  expect(actions).toEqual(['/api/live-test/orders/12345/request-cancel', '/api/live-test/halt']);
});
