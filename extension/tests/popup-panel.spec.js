import { expect, test } from '@playwright/test'
import { assertCleanConsole } from './console.js'
import { launch, newPage, stubApi } from './harness.js'

let api
let context
let worker

test.beforeEach(async () => {
  api = await stubApi()
  ;({ context, worker } = await launch(api.origin))
})

test.afterEach(async ({}, testInfo) => {
  assertCleanConsole(testInfo)
  await context?.close()
  api?.close()
})

const openPopup = async (ctx, w) => {
  const popup = await newPage(ctx)
  await popup.goto(`chrome-extension://${w.url().split('/')[2]}/src/popup.html`)
  return popup
}

// The worker answers {ok, result}; the popup used to read opened/at/now straight off the
// envelope, so it always reported "opened here" and "no panel has ever been seen".
test('the popup reads the panel heartbeat out of the worker result', async () => {
  await worker.evaluate(() => chrome.storage.session.set({ panelBeatAt: Date.now() }))
  const popup = await openPopup(context, worker)

  await expect(popup.locator('#panelState')).toContainText('panel: live')
})

test('the popup trusts the worker result when the panel is already opened', async () => {
  const popup = await openPopup(context, worker)
  await expect(popup.locator('#status')).toContainText('stub')

  // The worker's own panel-state answer is held open so the branch text survives long enough
  // to read; window.close is stubbed for the same reason.
  await popup.evaluate(() => {
    window.close = () => {}
    window.__sidePanelOpens = 0
    const send = chrome.runtime.sendMessage.bind(chrome.runtime)
    chrome.runtime.sendMessage = (msg) => {
      if (msg?.kind === 'panel') return Promise.resolve({ ok: true, result: { opened: true } })
      if (msg?.kind === 'panel-state') return new Promise(() => {})
      return send(msg)
    }
    chrome.sidePanel.open = () => {
      window.__sidePanelOpens += 1
      return Promise.resolve()
    }
  })

  await popup.click('[data-act="panel"]')

  await expect(popup.locator('#panelState')).toHaveText('panel: opened by the worker')
  expect(await popup.evaluate(() => window.__sidePanelOpens)).toBe(0)
})
