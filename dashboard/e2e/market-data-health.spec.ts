import { expect, test } from '@playwright/test';

test('renders historical watchlist coverage from the protected FastAPI routes', async ({ page, request }) => {
  const api = '/api/market-data';
  const headers = { 'X-Night-Trader-Dashboard': '1' };
  const paths = ['health', 'providers', 'coverage', 'providers/tejhq/health', 'circuit-breakers', 'budgets'];
  for (const path of paths) {
    expect((await request.get(`${api}/${path}`)).status()).toBe(403);
    const response = await request.get(`${api}/${path}`, { headers });
    expect(response.status()).toBe(200);
    expect(response.headers()['cache-control']).toBe('no-store');
  }

  await page.goto('/');
  await page.getByRole('button', { name: 'Market Data', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Market Data Health' })).toBeVisible();
  await expect(page.getByText('169 / 1260', { exact: true })).toBeVisible();
  await expect(page.getByText('2 / 14', { exact: true })).toBeVisible();
  await expect(page.getByText('Research only. Current-market evidence is unavailable.')).toBeVisible();
  const table = page.getByRole('table', { name: 'Historical watchlist coverage' });
  await expect(table.getByRole('row', { name: /RELIANCE/ })).toContainText('90 / 90');
  await expect(table.getByRole('row', { name: /HDFCBANK/ })).toContainText('79 / 90');
  await expect(page.getByText(/TejHQ collection is disabled/)).toBeVisible();
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await expect(table.getByRole('row', { name: /RELIANCE/ })).toContainText('2026-12-03');
});
