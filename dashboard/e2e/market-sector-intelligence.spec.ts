import { expect, test } from '@playwright/test';

const api = '/api/dashboard/market-sector-intelligence';
const modes = ['baseline', 'market_only', 'sector_only', 'combined'];
const index = { available: true, close_inr: 100, trend: 'up', candle_count: 40, fresh: true };
const cases = [
  { condition: 'Bullish', volatility: 'Normal', nifty: true },
  { condition: 'Bearish', volatility: 'High', nifty: true },
  { condition: 'Insufficient evidence', volatility: 'Extreme', nifty: false },
];

for (const scenario of cases) {
  test(`renders ${scenario.condition} research and an empty four-mode scan`, async ({ page }) => {
    const as_of = '2026-12-03';
    const missing = scenario.nifty ? ['Dated sector membership unavailable.'] :
      ['NIFTY 50 missing.', 'Dated sector membership unavailable.'];
    await page.route(`**${api}/run`, async route => {
      expect(route.request().postDataJSON()).toMatchObject({ research_only_confirmed: true });
      await route.fulfill({ json: {
        as_of, missing_evidence: missing, market: { condition: scenario.condition, volatility_class: scenario.volatility,
          nifty: { ...index, available: scenario.nifty }, banknifty: index, vix: { available: false },
          breadth: { available: false }, components: {}, missing_evidence: missing },
        strategies: { market_condition: scenario.condition, volatility_class: scenario.volatility,
          strategies: {}, recommended: [], unsuitable: [], unknown: [], outcome: 'NO SUITABLE STRATEGY' },
      } });
    });
    await page.route(`**${api}/scan`, route => route.fulfill({ json: {
      as_of, modes: Object.fromEntries(modes.map(mode => [mode, {
        mode, available: true, selected_count: 0, selected_symbols: [], rejected_count: 0, no_suitable_stocks: true,
      }])), comparisons: {}, promotions: [], displacements: [], ranking_changes: [],
      missing_evidence_summary: {}, disclosures: [],
    } }));
    await page.goto('/');
    await page.getByRole('button', { name: 'Market Intelligence', exact: true }).click();
    const run = page.getByRole('button', { name: 'Run market & sector intelligence' });
    await expect(run).toBeDisabled();
    await page.getByRole('checkbox', { name: /I confirm this is a PAPER research run/ }).check();
    await run.click();
    await expect(page.getByText(scenario.condition, { exact: true }).first()).toBeVisible();
    await expect(page.getByText(scenario.volatility, { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Dated sector membership unavailable.').first()).toBeVisible();
    await expect(page.getByText('NO SUITABLE STRATEGY', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Compare four scan modes' }).click();
    for (const mode of modes) {
      await expect(page.getByRole('row').filter({ hasText: mode }).first()).toBeVisible();
    }
  });
}

test('reports a status API failure', async ({ page }) => {
  await page.route(`**${api}`, route => route.fulfill({ status: 503, json: { detail: 'Research unavailable' } }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Market Intelligence', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Research unavailable' })).toBeVisible();
});

