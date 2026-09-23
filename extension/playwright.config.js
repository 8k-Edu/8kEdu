import { defineConfig } from '@playwright/test'

// Extensions only load in a persistent context, and only in headed or Chrome's new headless —
// so every spec builds its own context rather than using Playwright's `browser` fixture.
export default defineConfig({
  testDir: './tests',
  timeout: 60000,
  expect: { timeout: 15000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
})
