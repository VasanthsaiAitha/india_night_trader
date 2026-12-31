import { test, expect } from '@playwright/test';

test('opens a local shadow comparison in News Intelligence', async ({page}) => {
  await page.goto('/');
  await page.getByRole('button', {name: 'News Intelligence', exact: true}).click();
  const panel = page.getByRole('region', {name: 'News Shadow Evaluation'});
  const sample = {baseline: {executed: 1, net_paise: -110}, shadow: {executed: 0, net_paise: 0}, skipped: 1};
  await panel.getByLabel('Open local evaluation report').setInputFiles({
    name: 'shadow.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify({daily: {'2026-12-30': sample}, cumulative: sample, entries: [], method: 'Paired'})),
  });
  await expect(panel.getByRole('row', {name: /Cumulative/})).toContainText('-1.10');
});
