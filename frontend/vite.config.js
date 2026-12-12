import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const api = process.env.VITE_PROXY_TARGET || 'http://localhost:8000'
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: api, changeOrigin: true },
      '/ws': { target: api.replace('http', 'ws'), ws: true },
    },
  },
  build: { chunkSizeWarningLimit: 6000 },
  test: { environment: 'node' },
})
