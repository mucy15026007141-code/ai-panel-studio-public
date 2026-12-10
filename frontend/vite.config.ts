import tailwind from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const { API_PROXY_TARGET = 'http://127.0.0.1:8000' } = loadEnv(mode, process.cwd(), 'API_')
  return {
    plugins: [react(), tailwind()],
    server: {
      host: '127.0.0.1',
      proxy: { '/api': { target: API_PROXY_TARGET } },
    },
    preview: { host: '127.0.0.1' },
  }
})
