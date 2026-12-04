import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const repoRoot = fileURLToPath(new URL('../../', import.meta.url));
const venvPython = fileURLToPath(new URL(
  process.platform === 'win32' ? '../../.venv/Scripts/python.exe' : '../../.venv/bin/python',
  import.meta.url,
));

export const python = process.env.E2E_PYTHON || (existsSync(venvPython) ? venvPython : 'python');
export const reportPath = fileURLToPath(new URL('../test-results/served-report.json', import.meta.url));
