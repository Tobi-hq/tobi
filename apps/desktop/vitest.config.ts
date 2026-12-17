import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';
import { tobiYamlI18n } from './scripts/vite-plugin-i18n-yaml.mjs';

export default defineConfig({
  plugins: [react(), tobiYamlI18n()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  define: {
    __TOBI_APP_VERSION__: JSON.stringify('0.1.0-test'),
    __TOBI_APP_CHANNEL__: JSON.stringify('test'),
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
  },
});
