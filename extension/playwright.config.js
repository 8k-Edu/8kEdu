import { defineConfig } from '@playwright/test'

// Extensions only load in a persistent context, and only in headed or Chrome's new headless —
// so every spec builds its own context rather than using Playwright's `browser` fixture.
export default defineConfig({
  testDir: './tests',
  // Fonts render differently on macOS and Linux, so the same PNG cannot be a baseline for both.
  // See .github/workflows/visual.yml for how the linux set is produced.
  snapshotPathTemplate: '{testDir}/__screenshots__/{platform}/{arg}{ext}',
  timeout: 60000,
  expect: {
    timeout: 15000,
    toHaveScreenshot: { animations: 'disabled', caret: 'hide', maxDiffPixelRatio: 0.002 },
  },
  fullyParallel: true,
  workers: process.env.CI ? 2 : 1,
  retries: 0,
  reporter: [['list'], ['junit', { outputFile: 'test-results/junit.xml' }]],
  use: {
    viewport: { width: 600, height: 900 },
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
})
