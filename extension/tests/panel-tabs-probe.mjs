// Manual probe: the side panel must keep its open state per tab, not follow the learner.
// Real Brave, real side panel, real cross-tab switching. Node script, not part of the suite.
//   node tests/panel-tabs-probe.mjs
// Or with KEDU_BROWSER="Google Chrome" to probe a different build.
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { chromium } from '@playwright/test'
import { stubApi } from './harness.js'

const EXT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..')
const BROWSER = process.env.KEDU_BROWSER || 'Brave Browser'
const EXEC = process.env.KEDU_EXEC || `/Applications/${BROWSER}.app/Contents/MacOS/${BROWSER}`
const WATCH = 'https://www.youtube.com/watch?v=kCc8FmEb1nY'
const OTHER = 'https://example.com/'

const results = []
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const check = (name, ok, detail = '') => {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`)
}

const stub = await stubApi()
const profile = path.join(os.tmpdir(), `kedu-panel-tabs-${Date.now()}`)
fs.mkdirSync(profile, { recursive: true })

const context = await chromium.launchPersistentContext(profile, {
  executablePath: EXEC,
  headless: false,
  args: [
    `--disable-extensions-except=${EXT}`,
    `--load-extension=${EXT}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--window-size=1280,900',
  ],
})

try {
  let [worker] = context.serviceWorkers()
  if (!worker) worker = await context.waitForEvent('serviceworker', { timeout: 15000 })
  const extId = worker.url().split('/')[2]
  await worker.evaluate((settings) => chrome.storage.local.set(settings), {
    api: stub.origin,
    app: stub.origin,
    panelOnClick: false,
  })

  // The lecture fixture the content script needs to announce a video, so the worker arms the
  // tab with its own tab-specific panel.
  await context.route('https://www.youtube.com/watch*', (route) => route.fulfill({
    contentType: 'text/html',
    body: `<!doctype html><meta charset="utf-8"><body style="margin:0">
      <div id="movie_player" class="html5-video-player">
        <video class="html5-main-video" muted></video>
      </div>
      <div id="below"><div id="owner">probe channel</div><div id="title">probe lecture</div></div>
      <script>
        const canvas = document.createElement('canvas')
        canvas.width = 640; canvas.height = 360
        const ctx = canvas.getContext('2d')
        setInterval(() => {
          ctx.fillStyle = '#1e1e1e'; ctx.fillRect(0, 0, 640, 360)
          ctx.fillStyle = '#d4d4d4'; ctx.font = '20px monospace'
          ctx.fillText('probe frame', 40, 180)
        }, 100)
        const video = document.querySelector('video')
        video.srcObject = canvas.captureStream(10)
        video.play()
        document.querySelector('#movie_player').getPlayerResponse = () => ({
          videoDetails: { videoId: 'kCc8FmEb1nY', title: 'probe', author: 'probe', lengthSeconds: '6720' },
          captions: { playerCaptionsTracklistRenderer: { captionTracks: [] } },
        })
      </script>
    </body>`,
  }))

  const activeTab = () => worker.evaluate(() => chrome.tabs.query({ active: true, lastFocusedWindow: true }).then(([t]) => t?.id))
  const openTab = async (url) => {
    const page = await context.newPage()
    await page.goto(url)
    await page.bringToFront()
    await sleep(500)
    return page
  }

  await openTab(WATCH)
  const tabA = await activeTab()
  await openTab(WATCH)
  const tabC = await activeTab()
  await openTab(OTHER)
  const tabB = await activeTab()
  const opener = await openTab(`chrome-extension://${extId}/src/popup.html`)
  const tabO = await activeTab()

  const options = (tabId) => worker.evaluate((id) => chrome.sidePanel.getOptions({ tabId: id }), tabId)
  const storage = () => worker.evaluate(() => chrome.storage.session.get(['panelVisible', 'panelBeatAt', 'panelTab', 'panelOpenTabs']))
  const openTabs = async () => (await storage()).panelOpenTabs || []
  const activate = async (tabId) => {
    await worker.evaluate((id) => chrome.tabs.update(id, { active: true }), tabId)
    await sleep(1000)
  }
  const visible = async () => (await storage()).panelVisible === true
  const settle = async (want, timeout = 4000) => {
    const started = Date.now()
    while (Date.now() - started < timeout) {
      if ((await visible()) === want) return true
      await sleep(200)
    }
    return false
  }

  const armed = async (tabId, timeout = 8000) => {
    const started = Date.now()
    while (Date.now() - started < timeout) {
      if ((await options(tabId))?.enabled === true) return true
      await sleep(250)
    }
    return false
  }

  check('the lecture tab is armed by the extension', await armed(tabA), JSON.stringify(await options(tabA)))
  check('a second lecture tab is armed too', await armed(tabC), JSON.stringify(await options(tabC)))
  check('the non-lecture tab is not armed', (await options(tabB))?.enabled !== true,
    JSON.stringify(await options(tabB)))

  const injectOpener = () => opener.evaluate(() => {
    document.body.querySelector('#probe-open')?.remove()
    const button = document.createElement('button')
    button.id = 'probe-open'
    button.textContent = 'open'
    button.style.cssText = 'position:fixed;top:0;left:0;z-index:2147483647;width:100px;height:40px'
    button.addEventListener('click', async () => {
      try {
        await chrome.sidePanel.open({ tabId: Number(document.body.dataset.target) })
        document.body.dataset.result = 'opened'
      } catch (error) {
        document.body.dataset.result = `failed: ${error?.message || error}`
      }
    })
    document.body.appendChild(button)
  })

  await injectOpener()
  const openOn = async (tabId) => {
    await opener.bringToFront()
    await injectOpener()
    await opener.evaluate((id) => { document.body.dataset.target = String(id); document.body.dataset.result = '' }, tabId)
    await opener.click('#probe-open')
    await sleep(500)
    const result = await opener.evaluate(() => document.body.dataset.result)
    await activate(tabId)
    return result
  }
  const toggleViaWorker = (tabId) => opener.evaluate(async (id) => {
    const reply = await chrome.runtime.sendMessage({ kind: 'panel', toggle: true, tabId: id })
    return reply?.result ?? reply
  }, tabId)

  check('tabs are distinct', new Set([tabA, tabB, tabC, tabO]).size === 4, `${tabA} ${tabB} ${tabC} ${tabO}`)

  check('opening uses a real gesture', (await openOn(tabA)) === 'opened')
  check('the panel is visible on the lecture tab', await settle(true), JSON.stringify(await storage()))
  check('the open tab is recorded', (await openTabs()).includes(tabA), JSON.stringify(await openTabs()))

  await activate(tabB)
  check('a non-lecture tab hides the panel', await settle(false), JSON.stringify(await storage()))
  check('the lecture tab stays open in the background', (await openTabs()).includes(tabA), JSON.stringify(await openTabs()))
  await activate(tabA)
  check('returning to the lecture tab restores it', await settle(true), JSON.stringify(await storage()))

  check('the close toggle reaches the worker', (await toggleViaWorker(tabA))?.closed === true)
  check('closing hides the panel', await settle(false), JSON.stringify(await storage()))
  check('the closed tab is forgotten', !(await openTabs()).includes(tabA), JSON.stringify(await openTabs()))
  await activate(tabB)
  await activate(tabA)
  check('a closed tab stays closed when you return', !(await visible()), JSON.stringify(await storage()))

  check('the panel reopens on the same tab', (await openOn(tabA)) === 'opened' && await settle(true),
    JSON.stringify(await storage()))
  check('a second lecture tab gets its own panel', (await openOn(tabC)) === 'opened' && await settle(true),
    JSON.stringify(await storage()))
  check('both tabs are recorded open',
    (await openTabs()).sort((a, b) => a - b).join() === [tabA, tabC].sort((a, b) => a - b).join(),
    JSON.stringify(await openTabs()))

  check('closing one tab reaches the worker', (await toggleViaWorker(tabC))?.closed === true)
  check('only the other tab stays recorded open',
    (await openTabs()).join() === String(tabA), JSON.stringify(await openTabs()))
  await activate(tabA)
  check('the other tab restores its own panel', await settle(true), JSON.stringify(await storage()))
  await activate(tabC)
  check('the closed tab stays closed', !(await openTabs()).includes(tabC), JSON.stringify(await openTabs()))
  await activate(tabA)
  check('the open tab survives the round trip', await settle(true), JSON.stringify(await storage()))

  console.log(`\nfinal state: ${JSON.stringify(await storage())}`)
  fs.rmSync(profile, { recursive: true, force: true })
} finally {
  await context.close()
  stub.close()
  const failed = results.filter((r) => !r.ok)
  console.log(failed.length ? `\n${failed.length} failed` : '\nall steps passed')
  process.exitCode = failed.length ? 1 : 0
}
