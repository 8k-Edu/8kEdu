import { expect, test } from '@playwright/test'
import { launch, storedSpec, stubApi } from './harness.js'

const WATCH = 'https://www.youtube.com/watch?v=kCc8FmEb1nY'

let api
let context
let worker
let page

test.beforeEach(async () => {
  api = await stubApi()
  ;({ context, worker } = await launch(api.origin))
  page = await context.newPage()
  await page.goto(WATCH)
  await page.waitForFunction(() => document.querySelector('video')?.videoWidth > 0)
})

test.afterEach(async () => {
  await context?.close()
  api?.close()
})

test('the bar mounts under the player', async () => {
  await expect(page.locator('#kedu-bar')).toBeVisible()
  // In the title's own flow, not inside the absolutely-positioned player container.
  await expect(page.locator('#below > #kedu-bar')).toHaveCount(1)
  await expect(page.locator('#kedu-make')).toHaveText('make a widget')
  await expect(page.locator('#kedu-point')).toBeVisible()
})

test('make a widget sends the captured frame and keeps the spec', async () => {
  const playing = await page.evaluate(() => document.querySelector('video').currentTime)
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const call = api.received.find((r) => r.path === '/api/frame-widget')
  expect(call.body.video).toBe('kCc8FmEb1nY')
  expect(call.body.time).toBeGreaterThanOrEqual(playing)
  expect(call.body.image.startsWith('data:image/jpeg;base64,')).toBe(true)
  expect(call.body.image.length).toBeGreaterThan(2000)

  const { spec, video } = await storedSpec(worker)
  expect(spec.widget).toBe('matrix_mul')
  expect(video).toBe('kCc8FmEb1nY')
})

test('the panel is shown the exact frame that was attached', async () => {
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const { stage, capture, captureRegion } = await worker.evaluate(
    () => chrome.storage.local.get(['stage', 'capture', 'captureRegion']))
  expect(stage).toBe('reading')
  expect(capture.startsWith('data:image/jpeg;base64,')).toBe(true)
  expect(capture.length).toBeGreaterThan(500)
  expect(captureRegion).toBe(false)
})

test('a drawn region is previewed cropped, not as the whole frame', async () => {
  await page.click('#kedu-point')
  const box = await page.locator('#kedu-drag').boundingBox()
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 6 })
  await page.mouse.up()
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const { capture, captureRegion } = await worker.evaluate(
    () => chrome.storage.local.get(['capture', 'captureRegion']))
  expect(captureRegion).toBe(true)
  const size = await page.evaluate((src) => new Promise((resolve) => {
    const i = new Image()
    i.onload = () => resolve({ w: i.naturalWidth, h: i.naturalHeight })
    i.src = src
  }), capture)
  const video = await page.evaluate(() => {
    const v = document.querySelector('video')
    return { w: v.videoWidth, h: v.videoHeight }
  })
  expect(size.w).toBeLessThan(video.w)
})

test('only the transcript around the captured moment is sent as context', async () => {
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  expect(api.received.some((r) => r.path === '/api/transcript' && r.method === 'GET')).toBe(true)
  const call = api.received.find((r) => r.path === '/api/frame-widget')
  expect(call.body.text).toContain('language model head')
  expect(call.body.text).not.toContain('far away')
})

test('pointing at the screen sends a normalized region', async () => {
  await page.click('#kedu-point')
  await expect(page.locator('#kedu-drag')).toBeVisible()

  const box = await page.locator('#kedu-drag').boundingBox()
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.7, { steps: 8 })
  await page.mouse.up()

  await expect(page.locator('#kedu-status')).toContainText('is ready')
  const call = api.received.find((r) => r.path === '/api/frame-widget')
  expect(call.body.x).toBeCloseTo(0.2, 1)
  expect(call.body.y).toBeCloseTo(0.2, 1)
  expect(call.body.w).toBeCloseTo(0.4, 1)
  expect(call.body.h).toBeCloseTo(0.5, 1)
})

test('an ad blocks capture instead of sending the advert as a lecture frame', async () => {
  await page.evaluate(() => window.__showAd())
  await page.click('#kedu-make')

  await expect(page.locator('#kedu-status')).toContainText('an ad is playing')
  expect(api.received.some((r) => r.path === '/api/frame-widget')).toBe(false)
})

test('a tiny drag is rejected rather than sent as a region', async () => {
  await page.click('#kedu-point')
  const box = await page.locator('#kedu-drag').boundingBox()
  await page.mouse.move(box.x + 20, box.y + 20)
  await page.mouse.down()
  await page.mouse.move(box.x + 24, box.y + 24, { steps: 2 })
  await page.mouse.up()

  await expect(page.locator('#kedu-status')).toContainText('too small')
  expect(api.received.some((r) => r.path === '/api/frame-widget')).toBe(false)
})

test('the popup reports the backend it can reach', async () => {
  const popup = await context.newPage()
  const id = worker.url().split('/')[2]
  await popup.goto(`chrome-extension://${id}/src/popup.html`)

  await expect(popup.locator('#status')).toContainText('stub')
  await expect(popup.locator('#modes button.on')).toHaveText('local')
})

test('toggle closes a panel through its own channel', async () => {
  const id = worker.url().split('/')[2]
  const panel = await context.newPage()
  await panel.goto(`chrome-extension://${id}/src/panel.html`)
  await panel.waitForFunction(() => new Promise((r) => setTimeout(r, 300)))
  await expect(panel.locator('header .brand')).toContainText('8kEdu')

  const closed = new Promise((resolve) => panel.on('close', resolve))
  // The toggle can close the page before the evaluate call resolves.
  await panel.evaluate(() => chrome.runtime.sendMessage({ kind: 'panel', toggle: true })).catch(() => {})
  await closed
})

test('the panel carries the toolbar settings', async () => {
  const id = worker.url().split('/')[2]
  const panel = await context.newPage()
  await panel.goto(`chrome-extension://${id}/src/panel.html`)
  await panel.click('#tabs button[data-tab="settings"]')

  await expect(panel.locator('#pane-settings')).toBeVisible()
  await expect(panel.locator('#status')).toContainText('stub')
  await expect(panel.locator('#api')).toHaveValue(api.origin)
  await expect(panel.locator('#modes button.on')).toHaveText('local')
  await expect(panel.locator('#engine option').first()).toHaveText('server default · stub')
  await expect(panel.locator('#engine')).toHaveValue('default')
  await expect(panel.locator('#model option').first()).toHaveText('stub-model')
  await expect(panel.locator('[data-link="/?view=explore"]')).toHaveText('Explore lectures')
  await expect(panel.locator('[data-link="/?view=graph"]')).toHaveText('Concept graph')
  await expect(panel.locator('[data-link="/?view=community"]')).toHaveText('Community remixes')
  await expect(panel.locator('#panelState')).toContainText('panel:')
  await expect(panel.locator('#closePanel')).toBeVisible()
})
