import { randomUUID } from 'node:crypto';
import { dirname, join } from 'node:path';
import { defineConfig } from '@playwright/test';
import { python, repoRoot, reportPath } from './e2e/paths';

const testState = join(dirname(reportPath), 'runs', randomUUID());
const apiPort = Number(process.env.E2E_API_PORT || 18100);
const dashboardPort = Number(process.env.E2E_DASHBOARD_PORT || 15173);
const api = `http://127.0.0.1:${apiPort}`;
const dashboard = `http://127.0.0.1:${dashboardPort}`;

export default defineConfig({
  testDir: './e2e',
  workers: 2,
  metadata: { researchRoot: join(testState, 'research') },
  outputDir: './test-results/playwright',
  use: {
    baseURL: dashboard,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `"${python}" -B -m dashboard.e2e.fixtures.market_data_backend ${apiPort}`,
      cwd: repoRoot,
      env: {
        NIGHT_TRADER_REPORT: reportPath,
        NIGHT_TRADER_DASHBOARD_ROOT: join(testState, 'dashboard'),
        NIGHT_TRADER_RESEARCH_ROOT: join(testState, 'research'),
        NIGHT_TRADER_NEWS_ROOT: join(testState, 'news'),
        NIGHT_TRADER_MARKET_DATA_PILOT_DB: join(testState, 'market-data', 'pilot.sqlite3'),
        NIGHT_TRADER_NEWS_PROVIDERS: 'none',
        NIGHT_TRADER_LIVE_ROOT: join(testState, 'broker'),
        NIGHT_TRADER_ENABLE_LIVE_TEST: '',
      },
      url: `${api}/openapi.json`,
    },
    {
      command: `node ./node_modules/vite/bin/vite.js --configLoader runner --port ${dashboardPort} --strictPort`,
      env: { NIGHT_TRADER_API_URL: api },
      url: dashboard,
    },
  ],
});
