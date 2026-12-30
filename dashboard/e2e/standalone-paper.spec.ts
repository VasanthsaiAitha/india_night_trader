import { test, expect } from '@playwright/test';

test('standalone monitor makes only the read-only snapshot request', async ({page}) => {
  const requests: string[] = [];
  await page.route('**/api/**', async route => {
    requests.push(route.request().method() + ' ' + new URL(route.request().url()).pathname);
    await route.fulfill({json: {state: 'running', at: '2026-12-30T10:00:00+05:30', stale: true,
      portfolios: {}, health: {}, manifest_available: false}});
  });
  await page.goto('/standalone-paper');
  await expect(page.getByText(/Stale heartbeat/)).toBeVisible();
  await expect(page.getByRole('button')).toHaveCount(0);
  expect(requests).toEqual(['GET /api/standalone-paper']);
});
