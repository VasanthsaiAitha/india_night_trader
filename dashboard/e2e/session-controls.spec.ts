import { expect, test } from '@playwright/test';

test('paper session controls dispatch one start and follow watcher state', async ({ page }) => {
  let state = 'idle';
  let paused = false;
  const actions: string[] = [];

  await page.route('**/api/session**', async route => {
    const action = new URL(route.request().url()).pathname.split('/').at(-1);
    if (route.request().method() === 'POST' && action) {
      expect(route.request().headers()['x-paper-control']).toBe('1');
      actions.push(action);
      if (action === 'start') {
        await new Promise(resolve => setTimeout(resolve, 100));
        state = 'running';
      } else if (action === 'pause') {
        paused = true;
      } else if (action === 'resume') {
        paused = false;
      } else if (action === 'stop') {
        state = 'stopped';
      }
    }
    await route.fulfill({ json: { enabled: true, state, paused, error: null } });
  });
  await page.goto('/');
  const card = page.getByRole('region', { name: 'Paper session controls' });
  const start = card.getByRole('button', { name: 'Start Paper Session' });
  await expect(start).toBeEnabled();
  await start.evaluate(button => {
    button.click();
    button.click();
  });
  await expect(card.getByRole('status')).toHaveText('Watching for paper quotes');
  await card.getByRole('button', { name: 'Pause New Entries' }).click();
  await expect(card.getByRole('status')).toContainText('New entries paused');
  await card.getByRole('button', { name: 'Resume New Entries' }).click();
  await expect(card.getByRole('status')).not.toContainText('New entries paused');
  await card.getByRole('button', { name: 'Stop Session' }).click();
  await expect(card.getByRole('status')).toHaveText('Stopped');
  expect(actions).toEqual(['start', 'pause', 'resume', 'stop']);
});
