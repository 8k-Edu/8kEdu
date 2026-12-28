// @ts-check
import { test } from '@playwright/test'
import { launch, newPage, stubApi } from './harness.js'

// A design tool, not an assertion: run it with SHOT_DIR=/some/dir to re-render the popup's
// states when the layout changes. Skipped otherwise so a plain test run stays about behaviour.
const OUT = process.env.SHOT_DIR
test.skip(!OUT, 'set SHOT_DIR to render popup screenshots')

/** @param {string} name @param {import('./harness.js').StubOptions} siwc */
const shot = async (name, siwc) => {
  const api = await stubApi(siwc)
  const { context, worker } = await launch(api.origin)
  const popup = await newPage(context)
  await popup.setViewportSize({ width: 312, height: 980 })
  await popup.goto(`chrome-extension://${worker.url().split('/')[2]}/src/popup.html`)
  if (siwc.__tab) await popup.click(`#sources button[data-source="${siwc.__tab}"]`)
  await popup.waitForTimeout(900)
  await popup.screenshot({ path: `${OUT}/${name}.png`, fullPage: true })
  await context.close()
  api.close()
}

// The real server only lists a BYOK engine once a key is connected, so a signed-out shot must
// show an empty catalogue or it would not be the empty state at all.
const BASE = { status: { enabled: false, signed_in: false } }
const NOTHING = { ...BASE, engines: { engines: [] } }
const CONNECTED = {
  keys: { held: ['openai'], providers: [{ id: 'openai', label: 'your OpenAI key' }] },
}

test('local', async () => shot('1-local', { ...BASE, __tab: 'local' }))
test('cloud empty', async () => shot('2-cloud-empty', { ...NOTHING, __tab: 'cloud' }))
test('cloud connected', async () => shot('3-cloud-connected', { ...CONNECTED, __tab: 'cloud' }))
test('kedu', async () => shot('4-kedu', { ...BASE, __tab: 'kedu' }))
test('local empty', async () => shot('5-local-empty', { ...BASE, engines: { engines: [] }, __tab: 'local' }))

// The video page header, which the extension popup has to stay consistent with.
test('video header', async () => {
  const { chromium } = await import('@playwright/test')
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1280, height: 520 } })
  await page.goto('http://localhost:5174/?v=kCc8FmEb1nY&t=5')
  await page.waitForTimeout(3500)
  await page.screenshot({ path: `${OUT}/6-video-header.png`, clip: { x: 0, y: 0, width: 1280, height: 64 } })

  await page.locator('button', { hasText: '▾' }).last().click()
  await page.waitForTimeout(600)
  await page.screenshot({ path: `${OUT}/7-video-engine-panel.png`, clip: { x: 0, y: 0, width: 1280, height: 480 } })
  await browser.close()
})

test('video moments tab', async () => {
  const { chromium } = await import('@playwright/test')
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1280, height: 760 } })
  await page.goto('http://localhost:5174/?v=kCc8FmEb1nY&t=5')
  await page.waitForTimeout(4000)
  await page.getByRole('button', { name: /^Moments/ }).first().click()
  await page.waitForTimeout(800)
  await page.screenshot({ path: `${OUT}/8-moments.png`, clip: { x: 880, y: 0, width: 400, height: 620 } })
  await page.getByRole('button', { name: /^Yours/ }).click()
  await page.waitForTimeout(400)
  await page.screenshot({ path: `${OUT}/9-moments-yours.png`, clip: { x: 880, y: 0, width: 400, height: 420 } })
  await browser.close()
})

test('panel settings', async () => {
  const api = await stubApi({ status: { enabled: false, signed_in: false } })
  const { context, worker } = await launch(api.origin)
  const panel = await newPage(context)
  await panel.setViewportSize({ width: 400, height: 760 })
  await panel.goto(`chrome-extension://${worker.url().split('/')[2]}/src/panel.html`)
  await panel.waitForTimeout(900)
  await panel.click('#settings')
  await panel.waitForTimeout(700)
  await panel.screenshot({ path: `${OUT}/11-panel-settings.png`, fullPage: true })
  await context.close()
  api.close()
})
