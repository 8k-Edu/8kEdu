// @ts-check
import { expect, test } from '@playwright/test'
import { launch, storedSpec } from './harness.js'

// The hermetic suite proves the extension's own logic against a stub. This one proves the whole
// chain — content script → service worker → serve.py → the vision model — so it needs a running
// stack and real inference, and is opt-in for that reason.
const API = process.env.KEDU_API || 'http://localhost:8756'

/** @param {unknown} value @returns {number} */
const keyCount = (value) => (value && typeof value === 'object' ? Object.keys(value).length : 0)

test.skip(!process.env.KEDU_LIVE, 'set KEDU_LIVE=1 (and run ./run.sh) to exercise the real stack')

test.describe('against the live stack', () => {
  test.setTimeout(600000)

  test('a captured frame comes back as a spec the widget kit can render', async () => {
    const { context, worker } = await launch(API)
    try {
      const page = await context.newPage()
      await page.goto('https://www.youtube.com/watch?v=kCc8FmEb1nY')
      await page.waitForFunction(() => (document.querySelector('video')?.videoWidth ?? 0) > 0)

      await expect(page.locator('#kedu-bar')).toBeVisible()
      await page.click('#kedu-make')
      await expect(page.locator('#kedu-status')).toContainText(/is ready|answered/, { timeout: 540000 })

      const { spec } = await storedSpec(worker)
      expect(spec).toBeTruthy()
      if (!spec) throw new Error('no spec stored')
      expect(typeof spec.title).toBe('string')
      expect(keyCount(spec.params)).toBeGreaterThan(0)
      console.log(`  live spec → ${spec.widget}: ${spec.title}`)
    } finally {
      await context.close()
    }
  })
})
