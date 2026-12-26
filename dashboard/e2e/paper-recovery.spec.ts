import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { createServer } from 'vite';
import { python, repoRoot } from './paths';

async function launch(root: string) {
  const child = spawn(python, ['-B', '-m', 'dashboard.e2e.fixtures.recovery_backend', root], {
    cwd: repoRoot, stdio: ['ignore', 'pipe', 'inherit'],
  });
  const exited = once(child, 'exit');
  let frontend: Awaited<ReturnType<typeof createServer>> | undefined;
  async function close() {
    try {
      if (child.exitCode === null && child.signalCode === null) child.kill();
      await exited;
    } finally {
      await frontend?.close();
    }
  }
  try {
    const [chunk] = await Promise.race([
      once(child.stdout, 'data'),
      exited.then(() => { throw new Error('PAPER backend exited before announcing its port'); }),
    ]);
    const port = Number(String(chunk).trim());
    expect(port).toBeGreaterThan(0);
    const backend = 'http://127.0.0.1:' + port;
    await expect.poll(async () => {
      try {
        return (await fetch(backend + '/openapi.json')).status;
      } catch {
        return 0;
      }
    }, { timeout: 30_000 }).toBe(200);
    frontend = await createServer({
      root: join(repoRoot, 'dashboard'),
      server: { host: '127.0.0.1', port: 0, proxy: { '/api': { target: backend, changeOrigin: false } } },
    });
    await frontend.listen();
    const address = frontend.httpServer?.address();
    if (!address || typeof address === 'string') throw new Error('Vite has no TCP address');
    return { url: 'http://127.0.0.1:' + address.port, close };
  } catch (error) {
    await close();
    throw error;
  }
}

test('dashboard restores open independent PAPER positions after a backend process restart', async ({
  page, request,
}, testInfo) => {
  test.slow();
  const root = testInfo.outputPath('checkpoint-restart');
  await mkdir(root, { recursive: true });
  const feed = join(root, 'feed.json');
  async function publish(at: string, bid: string, ask: string) {
    await writeFile(feed + '.pending', JSON.stringify({ at, bid, ask }));
    await rename(feed + '.pending', feed);
  }
  const initialTime = '2026-12-15T10:00:00+05:30';
  await publish(initialTime, '10.49', '10.50');
  type Fill = { side: string; pnl: number };
  async function report(url: string) {
    const response = await request.get(url + '/api/report');
    return response.ok() ? await response.json() : undefined;
  }
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const first = await launch(root);
  let original;
  try {
    const config = JSON.parse(await readFile(join(root, 'config-template.json'), 'utf8'));
    const saved = await request.post(first.url + '/api/dashboard/paper', {
      data: config, headers: { 'X-Night-Trader-Dashboard': '1', Origin: first.url },
    });
    expect(saved.ok(), await saved.text()).toBe(true);
    await page.goto(first.url);
    await page.getByRole('button', { name: 'Paper Session Setup' }).click();
    await page.getByRole('button', { name: 'Start Paper Session' }).click();
    await expect.poll(async () => (await report(first.url))?.fills.length).toBe(2);
    original = await report(first.url);
    expect(Object.keys(original.state.positions)).toHaveLength(2);
    expect(original.state.daily.entries).toBe(2);
  } finally {
    await first.close();
  }

  await publish(initialTime, '8.00', '8.01');
  const restarted = await launch(root);
  try {
    await page.goto(restarted.url);
    await page.getByRole('button', { name: 'Paper Session Setup' }).click();
    await page.getByRole('button', { name: 'Start Paper Session' }).click();
    await expect(page.getByRole('button', { name: 'Resume New Entries' })).toBeVisible();
    await expect.poll(async () => (await report(restarted.url))?.state.last_health)
      .toContain('already processed');
    const restored = await report(restarted.url);
    expect(restored.fills).toEqual(original.fills);
    expect(restored.state.positions).toEqual(original.state.positions);
    expect(restored.state.daily).toEqual(original.state.daily);
    expect(restored.strategy.session_id).toBe(original.strategy.session_id);

    await publish('2026-12-15T10:02:00+05:30', '8.00', '8.01');
    await expect.poll(async () => (await report(restarted.url))?.fills.length).toBe(4);
    const closed = await report(restarted.url);
    expect(closed.fills.map((fill: Fill) => fill.side)).toEqual(['BUY', 'BUY', 'SELL', 'SELL']);
    expect(closed.state.positions).toEqual({});
    expect(closed.state.daily.entries).toBe(2);
    expect(closed.strategy.portfolios.momentum.status.daily_halted).toBe(true);
    expect(closed.state.cash).toBe(closed.starting_cash +
      closed.fills.reduce((sum: number, fill: Fill) => sum + fill.pnl, 0));
    await page.getByRole('button', { name: 'Resume New Entries' }).click();
    await expect(page.getByRole('button', { name: 'Pause New Entries' })).toBeVisible();
    await page.getByRole('button', { name: 'Stop Session' }).click();
    await expect.poll(async () => (await report(restarted.url))?.state.session_outcome.status)
      .toBe('incomplete');
    expect((await report(restarted.url)).fills).toEqual(closed.fills);
    const metricsResponse = await request.get(restarted.url + '/api/strategy-research/metrics', {
      headers: { 'X-Night-Trader-Dashboard': '1' },
    });
    expect(metricsResponse.ok()).toBe(true);
    const momentum = (await metricsResponse.json()).metrics.momentum;
    expect(momentum.average_holding_seconds).toBe(120);
    expect(momentum.max_consecutive_losses).toBe(1);
    expect(momentum.capital_utilization_pct).toBe(0);
    expect(momentum.daily_loss_limit_utilization_pct).toBeGreaterThan(100);
    const trade = closed.strategy.portfolios.momentum.closed_trades[0];
    expect(momentum.average_realized_r).toBeCloseTo(trade.net_pnl_paise / trade.planned_risk_paise, 4);
    await page.getByRole('button', { name: 'Strategy Research' }).click();
    const analytics = page.getByRole('region', { name: 'Visual analytics' });
    await expect(analytics.getByRole('columnheader', { name: 'Mean realized R' })).toBeVisible();
    const row = analytics.getByRole('row').filter({ hasText: 'Momentum (EMA/RSI)' })
      .filter({ has: page.getByRole('cell', { name: momentum.average_realized_r.toFixed(4), exact: true }) });
    await expect(row).toContainText('120');

    expect(errors).toEqual([]);
  } finally {
    await restarted.close();
  }
});
