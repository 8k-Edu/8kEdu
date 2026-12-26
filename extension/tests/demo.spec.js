import { expect, test } from '@playwright/test'
import { startPanelServer } from './panel-server.js'

// The preview's /demo mode is where the per-tab panel UX is agreed. It is not the extension:
// two tabs, each with its own open/closed decision, and the panel body is the real panel.html.
let panel

test.beforeAll(async () => {
  panel = await startPanelServer()
})

test.afterAll(async () => {
  await panel?.stop()
})

test('the demo remembers the panel per tab', async ({ page }) => {
  // Hermetic: the demo's panel talks to the real stack in normal use, but the tab decision is
  // local. Keep every external request off the network.
  await page.route('**/__api/**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }))
  await page.route('https://www.youtube.com/**', (route) => route.fulfill({ status: 200, contentType: 'text/html', body: '' }))
  await page.route('https://i.ytimg.com/**', (route) => route.fulfill({ status: 204, body: '' }))

  await page.goto(`${panel.origin}/demo`)
  const frame = page.locator('#panel')
  const lectureTab = page.locator('.tab[data-tab="lecture"]')
  const docsTab = page.locator('.tab[data-tab="docs"]')

  await expect(frame).toBeVisible()
  await expect(lectureTab).toHaveAttribute('data-panel', 'open')

  await docsTab.click()
  await expect(frame).toBeHidden()
  await expect(page.locator('#side-empty')).toBeVisible()
  await expect(page.locator('#side-title')).toHaveText('No lecture panel here')
  await expect(page.locator('#url')).toHaveText('https://example.com/')

  await lectureTab.click()
  await expect(frame).toBeVisible()

  // The panel's own close link, not a demo-only button.
  await page.frameLocator('#panel').locator('#closePanel').click()
  await expect(frame).toBeHidden()
  await expect(lectureTab).toHaveAttribute('data-panel', 'closed')

  await docsTab.click()
  await lectureTab.click()
  await expect(frame).toBeHidden()
  await expect(lectureTab).toHaveAttribute('data-panel', 'closed')

  await page.click('#side-open')
  await expect(frame).toBeVisible()
  await expect(lectureTab).toHaveAttribute('data-panel', 'open')
})
