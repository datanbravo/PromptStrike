import { defineConfig, devices } from '@playwright/test';

if (!process.env.PLAYWRIGHT_CRUD_ORIGIN) {
  throw new Error('Start live CRUD with tests/run_playwright_crud.py from the repository root');
}

export default defineConfig({
  testDir: './tests/browser-live',
  workers: 1,
  retries: 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report/live-crud' }]],
  outputDir: 'test-results/live-crud',
  use: {
    ...devices['Desktop Chrome'],
    baseURL: process.env.PLAYWRIGHT_CRUD_ORIGIN,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure'
  }
});
