import { execFileSync } from 'node:child_process';
import { copyFile, mkdir, rename, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { expect, test } from '@playwright/test';
import { python, repoRoot, reportPath } from './paths';

test('the dashboard picks up a real paper replay through FastAPI', async ({ page, request }, testInfo) => {
  test.slow();
  await rm(reportPath, { force: true });
  try {
    expect((await request.get('/api/report')).status()).toBe(503);
    await page.goto('/');
    await expect(page.getByRole('alert')).toContainText('No paper report available');

    const output = testInfo.outputPath('paper');
    execFileSync(python, [
      '-B', 'night_trader.py', 'replay', '--input', 'data/demo_quotes.jsonl',
      '--output', output, '--pause-file', join(output, 'test-pause-entries'),
    ], { cwd: repoRoot, timeout: 10000 });
    await mkdir(dirname(reportPath), { recursive: true });
    const stagedReport = `${reportPath}.pending`;
    await copyFile(join(output, 'report.json'), stagedReport);
    await rename(stagedReport, reportPath);

    const response = await request.get('/api/report');
    expect(response.ok()).toBe(true);
    const report = await response.json();
    expect(report.fills).toHaveLength(5);
    expect(report.state.positions).toEqual({});

    await expect(page.getByText('Synthetic demo', { exact: false })).toBeVisible({ timeout: 12000 });
    await expect(page.getByText('Simulated fills', { exact: true }).locator('+ dd')).toHaveText('5');
    await expect(page.getByText('No open paper positions.')).toBeVisible();
    const equity = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
    await expect(page.getByText('Paper equity', { exact: true }).locator('+ dd'))
      .toHaveText(equity.format(report.equity / 100));
    await expect(page.getByRole('alert')).toHaveCount(0);

    const journal = page.getByRole('region', { name: 'Simulated fills' });
    await journal.getByLabel('Side').selectOption('SELL');
    await expect(journal.locator('tbody tr')).toHaveCount(3);
    await expect(journal.getByRole('cell', { name: 'BUY', exact: true })).toHaveCount(0);

    const temporarilyUnavailable = `${reportPath}.unavailable`;
    await expect(async () => rename(reportPath, temporarilyUnavailable)).toPass({ timeout: 3000 });
    await expect(page.getByRole('alert')).toContainText('Showing the last loaded report.', { timeout: 12000 });
    await expect(journal.locator('tbody tr')).toHaveCount(3);
    await rename(temporarilyUnavailable, reportPath);
    await expect(page.getByRole('alert')).toHaveCount(0, { timeout: 12000 });
    await expect(journal.getByLabel('Side')).toHaveValue('SELL');
  } finally {
    await rm(`${reportPath}.pending`, { force: true });
    await rm(`${reportPath}.unavailable`, { force: true });
    await rm(reportPath, { force: true });
  }
});
