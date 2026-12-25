import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';
import { python, repoRoot } from './paths';

test('synthetic controller fills appear in the real research API, dashboard and export', async ({
  page, request,
}, testInfo) => {
  test.slow();
  const fixture = JSON.parse(execFileSync(python, [
    '-B', '-m', 'dashboard.e2e.fixtures.research_replay',
    testInfo.config.metadata.researchRoot, testInfo.outputPath('research-replay'),
  ], { cwd: repoRoot, encoding: 'utf8', timeout: 20000 }));
  const headers = { 'X-Night-Trader-Dashboard': '1' };
  const response = await request.get('/api/strategy-research/sessions/' + fixture.sessionId, { headers });
  expect(response.ok()).toBe(true);
  const detail = await response.json();
  expect(detail.classification).toBe('synthetic_paper');
  expect(detail.completion_status).toBe('complete');
  expect(detail.portfolios).toHaveLength(fixture.portfolioCount);
  expect(detail.portfolios.reduce(
    (total: number, portfolio: { closed_trades: number }) => total + portfolio.closed_trades, 0,
  )).toBe(fixture.tradeCount);

  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByRole('button', { name: 'Strategy Research' }).click();
  await expect(page.getByLabel('Research session').locator('option', { hasText: 'synthetic_paper' })).toHaveCount(1);
  await page.getByLabel('Research session').selectOption(fixture.sessionId);
  const panel = page.getByRole('region', { name: 'Selected session detail and morning report' });
  await expect(panel.getByText(fixture.sessionId, { exact: true })).toBeVisible();
  const displayInr = new Intl.NumberFormat('en-IN', { currency: 'INR', style: 'currency' });
  for (const portfolio of detail.portfolios) {
    await expect(panel.getByText(displayInr.format(portfolio.cash_inr), { exact: true }).first()).toBeVisible();
  }
  const exported = page.waitForResponse(item =>
    item.url().endsWith('/api/strategy-research/reports/export') && item.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Export 15-section morning report' }).click();
  const result = await exported;
  expect(result.ok()).toBe(true);
  const report = await result.json();
  expect(new Set(report.sections.map((section: { section_id: string }) => section.section_id)).size).toBe(15);
  for (const format of ['json', 'csv', 'html']) {
    const download = await request.get(report.downloads[format], { headers });
    expect(download.ok()).toBe(true);
    const body = await download.text();
    expect(body).toContain(fixture.sessionId);
    if (format === 'json') expect(JSON.parse(body).sections).toHaveLength(15);
  }
  for (const width of [1440, 768, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByRole('heading', { name: 'STRATEGY RESEARCH', exact: true })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`research-${width}.png`), fullPage: true });
  }
  expect(errors).toEqual([]);
});
