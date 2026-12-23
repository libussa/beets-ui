import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:17925'
export default defineConfig({
  testDir: './tests',
  use: { baseURL, actionTimeout: 5000 },
  webServer: {
    cwd: '..',
    command: 'python -m uvicorn backend.app:app --host 127.0.0.1 --port 17925',
    env: { BEETS_UI_DEMO: '1' },
    url: baseURL,
  },
})
