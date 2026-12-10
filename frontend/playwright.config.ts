import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from '@playwright/test'

const frontend = fileURLToPath(new URL('.', import.meta.url))
const backend = resolve(frontend, '../backend')
const python = resolve(backend, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
const apiOrigin = 'http://127.0.0.1:18190'
const frontendOrigin = 'http://127.0.0.1:15190'

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.e2e.ts',
  forbidOnly: true,
  retries: 0,
  workers: 2,
  fullyParallel: true,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  outputDir: '.review/playwright-results',
  reporter: [['list'], ['html', { outputFolder: '.review/playwright-report', open: 'never' }]],
  use: {
    browserName: 'chromium',
    baseURL: frontendOrigin,
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      name: 'FastAPI test instance',
      command: `"${python}" -m tests.e2e_server`,
      cwd: backend,
      url: `${apiOrigin}/api/discussions`,
      env: { DEEPSEEK_API_KEY: '' },
      reuseExistingServer: false,
    },
    {
      name: 'Vite HTTP mode',
      command: 'npm run dev -- --port 15190 --strictPort',
      cwd: frontend,
      url: frontendOrigin,
      env: { VITE_DATA_SOURCE: 'http', API_PROXY_TARGET: apiOrigin },
      reuseExistingServer: false,
    },
  ],
})
