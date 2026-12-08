import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    // Endpoint alias map shared with the backend (repo root), see alias_middleware.py.
    alias: {
      '@aliases': fileURLToPath(new URL('../api_aliases.json', import.meta.url)),
    },
  },
  server: {
    port: 3000,
    fs: {
      allow: ['..'],
    },
  },
})
