import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    host: '127.0.0.1',
    proxy: { '/api': process.env.NIGHT_TRADER_API_URL || 'http://127.0.0.1:8000' },
    fs: {
      allow: [
        fileURLToPath(new URL('.', import.meta.url)),
        fileURLToPath(new URL('../config.example.json', import.meta.url)),
      ],
    },
  },
});
