import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/agent/status': 'http://127.0.0.1:8000',
      '/verdicts': 'http://127.0.0.1:8000',
      '/audit': 'http://127.0.0.1:8000',
      '/risk': 'http://127.0.0.1:8000',
      '/events': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true
      },
      '/dev': 'http://127.0.0.1:8000',
      '/complaint': 'http://127.0.0.1:8000',
      '/complaints': 'http://127.0.0.1:8000'
    }
  }
})

