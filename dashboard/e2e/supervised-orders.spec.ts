import { expect, test } from '@playwright/test';

for (const action of ['buy', 'sell', 'modify', 'cancel']) {
  test('supervised MIS ' + action + ' needs exact one-use approval', async ({ page }) => {
    const requests: unknown[] = [];
    await page.route('**/api/dashboard/kotak', route => route.fulfill({ json: {
      connected_here: true, session: { state: 'ACTIVE' }, capital: null,
    } }));
    await page.route('**/api/live-test', route => route.fulfill({ json: {
      mode: 'LIVE_TEST', writes_enabled: true, halted: false, orders: [], positions: [],
      session: { state: 'ACTIVE' }, mis_positions: [], mis_risk: {
        level: 'urgent', quantity: 1, message: 'Check intraday exposure in Kotak.',
      }, mis_orders: [{ tag: 'fixture', broker_id: '12345', symbol: 'TST-EQ', side: 'B',
        state: 'PENDING', limit_price: '20', executed_quantity: 0, fills: [] }],
    } }));
    await page.route('**/api/dashboard/orders/*', async route => {
      const request = route.request();
      expect(request.headers()['x-night-trader-dashboard']).toBe('1');
      requests.push(request.postDataJSON());
      await route.fulfill({ json: request.url().endsWith('/preview') ? {
        preview_id: 'review', challenge: 'AUTHORIZE ABC12345',
        expires_at: new Date(Date.now() + 45000).toISOString(),
        summary: 'REAL MIS ' + action, details: { quantity: '1', estimated_charges: '0.02' },
      } : { message: 'Broker acknowledged test action.' } });
    });
    await page.goto('/');
    await page.getByRole('button', { name: 'Live Execution Test' }).click();
    await expect(page.getByText('Check intraday exposure in Kotak.', { exact: false })).toBeVisible();
    await page.getByRole('combobox', { name: /Product/ }).selectOption('MIS');
    await page.getByRole('combobox', { name: /Action/ }).selectOption(action);
    const body: Record<string,string> = { product: 'MIS', action };
    if (['modify','cancel'].includes(action)) {
      await page.getByRole('combobox', { name: /Existing order/ }).selectOption('12345');
      body.order_id = '12345';
    }
    if (action !== 'cancel') {
      await page.getByLabel(/Limit price/).fill('20.05');
      body.limit = '20.05';
    }
    await page.getByRole('button', { name: 'Preview ' + action }).click();
    const confirm = page.getByRole('button', { name: 'Confirm real ' + action });
    await expect(confirm).toBeDisabled();
    await page.getByLabel(/Type AUTHORIZE/).fill('wrong');
    await expect(confirm).toBeDisabled();
    expect(requests).toEqual([body]);
    await page.getByLabel(/Type AUTHORIZE/).fill('AUTHORIZE ABC12345');
    await confirm.click();
    await expect(page.getByText('Broker acknowledged test action.')).toBeVisible();
    expect(requests).toEqual([body, { preview_id: 'review', confirmation: 'AUTHORIZE ABC12345' }]);
  });
}

test('expired review clears the confirmation and sends no broker action', async ({ page }) => {
  await page.route('**/api/dashboard/kotak', route => route.fulfill({json: {
    connected_here: true, session: {state:'ACTIVE'}, capital: null,
  }}));
  await page.route('**/api/live-test', route => route.fulfill({json: {
    mode: 'LIVE_TEST', writes_enabled: true, halted: false, orders: [], positions: [],
    inventory: {message: 'Matched delivery sale awaiting settlement.', matched_quantity: 1,
      gross_pnl: '0.23', estimated_charges: '23.64', estimated_net_pnl: '-23.41',
      actual_charges: null, net_pnl: null},
  }}));
  const paths: string[] = [];
  await page.route('**/api/dashboard/orders/*', async route => {
    paths.push(new URL(route.request().url()).pathname);
    await route.fulfill({json: {preview_id:'expired', challenge:'AUTHORIZE EXPIRED',
      expires_at: new Date(0).toISOString(), summary:'Expired review', details:{}}});
  });
  await page.goto('/');
  await page.getByRole('button', {name:'Live Execution Test'}).click();
  await expect(page.getByText('Matched delivery sale awaiting settlement.')).toBeVisible();
  await page.getByLabel(/Limit price/).fill('20');
  await page.getByRole('button', {name:'Preview buy'}).click();
  await expect(page.getByText(/Preview expired/)).toBeVisible();
  await expect(page.getByRole('button', {name:'Confirm real buy'})).toHaveCount(0);
  expect(paths).toEqual(['/api/dashboard/orders/preview']);
});

test('read-only quote and matched MIS statements use dashboard endpoints', async ({ page }) => {
  await page.route('**/api/dashboard/kotak', route => route.fulfill({json: {
    connected_here: true, session: {state:'ACTIVE'}, capital: null,
  }}));
  await page.route('**/api/live-test', route => route.fulfill({json: {
    mode: 'PAPER', writes_enabled: false, orders: [], positions: [], mis_results: [
      {trade_date:'2026-12-10', gross_pnl:'0.20', actual_charges:null, net_pnl:null},
    ],
  }}));
  await page.route('**/api/dashboard/kotak/quote', route => route.fulfill({json: {
    symbol:'TST-EQ', bid:'20.00', ask:'20.05', quote_time:'2026-12-10T10:00:00+05:30',
  }}));
  await page.route('**/api/dashboard/statements', async route => {
    expect(route.request().postDataJSON()).toEqual({product:'MIS', trade_date:'2026-12-10',
      buy_fill:'101', sell_fill:'102', buy_note:'0', sell_note:'0.01', ledger_extra:'0', ledger_net:'0.19'});
    await route.fulfill({json:{message:'Matched test statements.'}});
  });
  await page.goto('/');
  await page.getByRole('button', {name:'Live Execution Test'}).click();
  await page.getByRole('button', {name:'Get fresh quote'}).click();
  await expect(page.getByText(/Bid ₹20.00/)).toBeVisible();
  await page.getByText(/Record actual charges/).click();
  await page.getByLabel('Statement product').selectOption('MIS');
  await page.getByLabel('India trade date').fill('2026-12-10');
  await page.getByLabel('Buy fill ID').fill('101');
  await page.getByLabel('Sell fill ID').fill('102');
  await page.getByLabel(/Buy note charges/).fill('0');
  await page.getByLabel(/Sell note charges/).fill('0.01');
  await page.getByLabel(/Additional ledger charges/).fill('0');
  await page.getByLabel(/Combined ledger net/).fill('0.19');
  await page.getByRole('button', {name:'Save matched charges'}).click();
  await expect(page.getByText('Matched test statements.')).toBeVisible();
});
