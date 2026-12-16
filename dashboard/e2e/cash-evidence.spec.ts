import { test, expect } from '@playwright/test';

const status = {
  connected_here: true,
  session: {state: 'ACTIVE'},
  net_funds: '112.45',
  available_cash: '0',
  reported_notional_cash: '0',
  reported_collateral: '112.45',
  funds_as_of: '2026-12-07T08:00:00Z',
  capital: null,
};

test('records operator evidence separately from Limits cash and validates ledger fields',async ({page})=>{
  let saved = false;
  await page.route('**/api/dashboard/kotak**', async route=>{
    if (route.request().method()==='POST') {
      expect(new URL(route.request().url()).pathname).toBe('/api/dashboard/kotak/cash-evidence');
      expect(route.request().headers()['x-night-trader-dashboard']).toBe('1');
      expect(route.request().postDataJSON()).toEqual({withdrawable:'112.45',ledger_balance:'112.45',ledger_as_of:'2026-12-07'});
      saved = true;
    }
    await route.fulfill({json:{...status,cash_reconciliation:saved ? {
      status:'amounts_match',withdrawable:'112.45',ledger_balance:'112.45',ledger_as_of:'2026-12-07',
      net_difference:'0',ledger_difference:'0',reported_at:'2026-12-07T08:03:00Z'
    } : {status:'awaiting_evidence'}}});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'Live Execution Test'}).click();
  const panel=page.getByRole('region',{name:'Kotak connection and live-test budget'});
  await panel.getByLabel('Withdrawable balance from Neo (₹)').fill('112.45');
  await panel.getByLabel('Ledger closing balance (₹, optional)').fill('112.45');
  await panel.getByRole('button',{name:'Record cash observation'}).click();
  await expect(panel.getByRole('alert')).toHaveText('Enter both the ledger closing balance and its statement date.');
  expect(saved).toBe(false);
  await panel.getByLabel('Ledger statement date').fill('2026-12-07');
  await panel.getByRole('button',{name:'Record cash observation'}).click();
  await expect(panel.getByText('Operator-reported withdrawable').locator('+ dd')).toHaveText('₹112.45');
  await expect(panel.getByText(/Effective available balance/)).toBeVisible();
  await expect(panel.getByText(/Broker buying power \(Net\) ₹112.45/)).toBeVisible();
});

test('displays a separate hypothetical broker margin and cash-only affordability', async ({page})=>{
  await page.route('**/api/dashboard/kotak', route=>route.fulfill({json:status}));
  let calls=0;
  await page.route('**/api/dashboard/mis-margin', async route=>{
    expect(route.request().method()).toBe('POST');
    const body=route.request().postDataJSON();
    expect(body.symbol).toBe('TEST-EQ');
    expect(body.budget).toBe('100');
    calls++;
    if (calls===1) {
      expect(body.limit).toBeUndefined();
      return route.fulfill({status:409,json:{detail:'Quote bid exceeds ask.'}});
    }
    expect(body.limit).toBe('22.50');
    return route.fulfill({json:{symbol:'TEST-EQ',budget:'100',limit:'22.50',price_source:'hypothetical_limit',
      avlCash:'112.45',ordMrgn:'5.00',insufFund:'0.00',stat:'Ok',stCode:200,rmsVldtd:'OK',
      rms_passed:true, quote_error:'Quote bid exceeds ask.', funded:false,
      net:'112.45',verified_cash:'0',estimated_purchase:'22.51',required_cash:'23.50',
      eligibility:'Check account and instrument eligibility separately.'}});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'Live Execution Test'}).click();
  const panel=page.getByRole('region',{name:'Read-only MIS margin preview'});
  await panel.getByLabel('NSE trading symbol').fill('test-eq');
  await panel.getByLabel('Preview budget (₹)').fill('100');
  await panel.getByRole('button',{name:'Check one-share MIS margin'}).click();
  await expect(panel.getByRole('alert')).toHaveText('Quote bid exceeds ask.');
  await panel.getByLabel('Hypothetical limit (₹, optional)').fill('22.50');
  await panel.getByRole('button',{name:'Check one-share MIS margin'}).click();
  await expect(panel.getByText(/Hypothetical price · Checked/)).toBeVisible();
  await expect(panel.getByText('Passed',{exact:true})).toBeVisible();
  await expect(panel.getByText('Ok / 200 / OK')).toBeVisible();
  await expect(panel.getByText('Insufficient or unverified')).toBeVisible();
  await panel.getByLabel('Hypothetical limit (₹, optional)').fill('22.55');
  await expect(panel.getByText('Passed',{exact:true})).toHaveCount(0);
});
