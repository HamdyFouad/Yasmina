import { fileURLToPath, URL } from 'node:url'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    watch: {
      // Playwright writes temporary transformed specs and reports under the
      // frontend workspace; ignoring them prevents full-page reloads mid-test.
      ignored: ['**/tests/**', '**/test-results/**', '**/playwright-report/**'],
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    // The dashboard is a single authenticated shell; keep the existing bundle
    // together and avoid warning noise for the ~680 kB gzip ~200 kB payload.
    chunkSizeWarningLimit: 800,
  },
})
