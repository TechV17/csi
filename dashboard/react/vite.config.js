import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev server proxies to the REAL security layer:
//     python scripts/run_server.py     (127.0.0.1:8000)
//     npm run dev                      (127.0.0.1:3000)
//
// There is no mock backend in this path. If the security layer is not running,
// the dashboard shows a disconnected state rather than inventing data.
const BACKEND = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/agent': BACKEND,
      '/audit': BACKEND,
      '/verdicts': BACKEND,
      '/risk': BACKEND,
      '/complaint': BACKEND,
      '/complaints': BACKEND,
      '/holds': BACKEND,
      '/alerts': BACKEND,
      '/transactions': BACKEND,
      '/memory': BACKEND,
      '/demo': BACKEND,
      '/dev': BACKEND,
      '/healthz': BACKEND,
      '/events': { target: BACKEND, changeOrigin: true },
    }
  }
})
