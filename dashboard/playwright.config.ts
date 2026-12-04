import { defineConfig } from '@playwright/test';
import { python, repoRoot, reportPath } from './e2e/paths';

const api = 'http://127.0.0.1:18100';
const dashboard = 'http://127.0.0.1:15173';

export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results/playwright',
  use: {
    baseURL: dashboard,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `"${python}" -B -m uvicorn report_api:app --host 127.0.0.1 --port 18100`,
      cwd: repoRoot,
      env: { NIGHT_TRADER_REPORT: reportPath },
      url: `${api}/openapi.json`,
    },
    {
      command: 'npm run dev -- --port 15173 --strictPort',
      env: { NIGHT_TRADER_API_URL: api },
      url: dashboard,
    },
  ],
});
