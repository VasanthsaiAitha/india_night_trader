import { expect, test } from '@playwright/test';

test('live test shows capital split, external order change history and estimated versus actual charges', async ({ page }) => {
  const writes: string[] = [];
  await page.route('**/api/dashboard/kotak', route => route.fulfill({ json: {
    connected_here: true, session: { state: 'ACTIVE' }, available_cash: '217.60',
    net_funds: '217.60', funds_as_of: '2026-12-21T04:00:00+00:00',
    capital: {
      allocated: '100.00', reserved: '0', deployed: '0', deployed_mis: '0',
      remaining: '99.96', reusable_capital: '99.96', realized_pnl: '-0.04',
      gross_realized_pnl: '-0.04', estimated_charges: '0.01', estimated_net_pnl: '-0.05',
      actual_charges: null, net_pnl: null, cumulative_daily_spending: '18.53',
      mis_entries_today: 1, mis_daily_limit: 1,
    },
  } }));
  await page.route('**/api/live-test**', async route => {
    if (route.request().method() !== 'GET') {
      writes.push(new URL(route.request().url()).pathname);
      await route.fulfill({ status: 403, json: { detail: 'unexpected write' } });
      return;
    }
    await route.fulfill({ json: {
      mode: 'LIVE_TEST', writes_enabled: false, halted: false,
      session: { state: 'ACTIVE' }, positions: [], positions_as_of: null,
      mis_positions: [], mis_positions_as_of: null,
      mis_orders: [{
        tag: 'INTFIXTURE', broker_id: '99999', symbol: 'YESBANK-EQ', side: 'B',
        state: 'PENDING', broker_state: 'PENDING', limit_price: '18.60',
        original_limit_price: '18.53', submitted_at: '2026-12-21T04:05:00+00:00',
        broker_timestamp: '21-Dec-2026 09:35:08', cancel_requested: 0,
        executed_quantity: 0, fills: [], externally_modified: true,
        events: [{
          kind: 'EXTERNAL_MODIFY', source: 'kotak_order_book', original_price: '18.53',
          current_price: '18.60', broker_state: 'PENDING',
          broker_timestamp: '21-Dec-2026 09:36:00', reported_qty: 1, executed_qty: 0,
          recorded_at: '2026-12-21T04:06:00+00:00',
        }],
      }],
      mis_results: [{
        trade_date: '2026-12-21', symbol: 'YESBANK-EQ', gross_pnl: '-0.04',
        estimated_charges: '0.01', estimated_net_pnl: '-0.05',
        actual_charges: null, net_pnl: null,
      }],
    } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Live Execution Test' }).click();
  await expect(page.getByText(/External broker change recorded/)).toBeVisible();
  await expect(page.getByText(/external modify · ₹18\.53 → ₹18\.60/)).toBeVisible();
  await expect(page.getByText(/Original ₹18\.53/)).toBeVisible();
  const capital = page.locator('dl').filter({ hasText: 'Reusable capital' });
  await expect(capital).toContainText('₹99.96');
  await expect(capital).toContainText('Pending contract notes');
  await expect(capital).toContainText('Cumulative daily spending');
  await expect(capital).toContainText('₹18.53');
  await expect(capital).toContainText('1 / 1');
  await expect(page.getByText(/Estimated charges ₹0\.01/)).toBeVisible();
  await expect(page.getByText(/Estimated net ₹-0\.05/)).toBeVisible();
  await expect(page.getByText(/Actual charges pending/)).toBeVisible();
  await expect(page.getByText(/Actual net pending/)).toBeVisible();
  expect(writes).toEqual([]);
});
