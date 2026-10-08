// Manual probe: drives real Brave with the unpacked extension and exercises the full
// panel toggle loop in the real side-panel UI. Node script, not part of the suite.
//   node tests/brave-probe.mjs
// Or with KEDU_BROWSER="Google Chrome" to probe a different build.
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { chromium } from '@playwright/test'
import { stubApi } from './harness.js'

const EXT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..')
const BROWSER = process.env.KEDU_BROWSER || 'Brave Browser'
const EXEC = process.env.KEDU_EXEC || `/Applications/${BROWSER}.app/Contents/MacOS/${BROWSER}`

const results = []
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const check = (name, ok, detail = '') => {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`)
}

const stub = await stubApi()

const profile = path.join(os.tmpdir(), `kedu-brave-${Date.now()}`)
fs.mkdirSync(profile, { recursive: true })

const context = await chromium.launchPersistentContext(profile, {
  executablePath: EXEC,
  headless: false,
  args: [
    `--disable-extensions-except=${EXT}`,
    `--load-extension=${EXT}`,
    '--no-first-run',
    '--no-default-browser-check',
  ],
})

try {
  let [worker] = context.serviceWorkers()
  if (!worker) worker = await context.waitForEvent('serviceworker', { timeout: 15000 })
  const extId = worker.url().split('/')[2]
  check('service worker is live', Boolean(extId), extId)
  check('sidePanel.onClosed is available', (await worker.evaluate(() => typeof chrome.sidePanel.onClosed)) === 'object')
  await worker.evaluate((settings) => chrome.storage.local.set(settings), { api: stub.origin, app: stub.origin })

  let [panelPage] = context.pages().filter((p) => p.url().includes('panel.html'))
  const page = await context.newPage()
  await context.route('https://www.youtube.com/watch*', (route) => route.fulfill({
    contentType: 'text/html',
    body: `<!doctype html><meta charset="utf-8"><body style="margin:0;background:#111">
      <div id="movie_player" class="html5-video-player" style="position:relative;width:640px;height:360px">
        <video class="html5-main-video" style="width:100%;height:100%"></video>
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
        video.muted = true
        video.play()
        const player = document.querySelector('#movie_player')
        player.getPlayerResponse = () => ({
          videoDetails: { videoId: 'kCc8FmEb1nY', title: 'probe', author: 'probe', lengthSeconds: '6720' },
          captions: { playerCaptionsTracklistRenderer: { captionTracks: [] } },
        })
      </script><body>`,
  }))
  await page.goto('https://www.youtube.com/watch?v=kCc8FmEb1nY')
  await page.waitForFunction(() => document.querySelector('video')?.videoWidth > 0)
  await expectBar(page)

  // Stand-ins for the two elements page.js's theater logic needs; the button toggles the
  // attribute the way the real player binding does.
  await page.evaluate(() => {
    const watch = document.createElement('ytd-watch-flexy')
    document.body.appendChild(watch)
    const btn = document.createElement('button')
    btn.className = 'ytp-size-button'
    document.body.appendChild(btn)
    btn.addEventListener('click', () => watch.toggleAttribute('theater'))
  })

  // page.js talks over window.postMessage; poke it the same way content.js does. Only used to
  // isolate a failed step — running it early would pre-set the learner-chosen layout the
  // panel deliberately refuses to claim.
  const theaterProbe = async (mode = 'in') => page.evaluate((mode) => new Promise((resolve) => {
    const onRes = (e) => {
      if (e.source !== window || e.data?.tag !== '8kedu' || e.data?.dir !== 'res' || e.data?.id !== 4242) return
      window.removeEventListener('message', onRes)
      resolve(e.data.payload)
    }
    window.addEventListener('message', onRes)
    window.postMessage({ tag: '8kedu', dir: 'req', id: 4242, kind: 'theater', mode }, '*')
    setTimeout(() => resolve('no-reply'), 2000)
  }), mode)

  // Real gesture on the page → mint. Content-script relays lose the user gesture on this
  // build, so expect the honest fallback note instead of an auto-opened panel.
  await page.click('#kedu-make')
  await page.waitForFunction(() => document.querySelector('#kedu-status')?.textContent.includes('open the panel'), null, { timeout: 15000 })
    .then(() => check('mint reports the panel honestly', true))
    .catch(() => check('mint reports the panel honestly', false, 'bar never showed the fallback note'))
  await page.waitForFunction(() => document.querySelector('#kedu-status')?.textContent.includes('ready'), null, { timeout: 15000 })
    .catch(() => check('mint completed', false, 'bar status never said ready'))

  // Close-loop check with a real panel document, run as a tab: boot it while the lecture tab
  // holds focus so its theater hand lands there, then toggle it shut from the worker. The
  // boot is the only theater sender — sending another would look like the learner's choice.
  panelPage = await context.newPage()
  await panelPage.goto(`chrome-extension://${extId}/src/panel.html`)
  await page.bringToFront()
  await page.waitForFunction(() => document.querySelector('ytd-watch-flexy')?.hasAttribute('theater'), null, { timeout: 12000 })
    .then(() => check('theater engaged on open', true))
    .catch(() => check('theater engaged on open', false, 'ytd-watch-flexy never gained [theater]'))

  await worker.evaluate(() => {
    self.__tabsLog = []
    self.__sessLog = []
    const origSend = chrome.tabs.sendMessage.bind(chrome.tabs)
    chrome.tabs.sendMessage = (tabId, msg, ...rest) => {
      self.__tabsLog.push(`${tabId} ${JSON.stringify(msg)}`)
      const p = origSend(tabId, msg, ...rest)
      p?.catch?.((e) => self.__tabsLog.push(`err: ${e?.message || e}`))
      return p
    }
    const origSet = chrome.storage.session.set.bind(chrome.storage.session)
    chrome.storage.session.set = (o) => {
      self.__sessLog.push(JSON.stringify(o))
      return origSet(o)
    }
  })

  // The toggle closes the panel page out from under this call — tolerate its death. Poll the
  // layout tightly: this is where the restore latency shows up.
  const toggleAt = Date.now()
  await panelPage.evaluate(() => chrome.runtime.sendMessage({ kind: 'panel', toggle: true })).catch(() => {})
  let clearMs = null
  for (let i = 0; i < 120 && clearMs === null; i++) {
    await sleep(50)
    if (!(await page.evaluate(() => document.querySelector('ytd-watch-flexy')?.hasAttribute('theater')))) clearMs = Date.now() - toggleAt
  }
  await page.waitForTimeout(1200)
  check('theater released on close', clearMs !== null, clearMs ? `${clearMs}ms` : 'never inside 6s')
  if (clearMs !== null) check('theater restore is prompt', clearMs < 500, `${clearMs}ms`)
  const sessLog = await worker.evaluate(() => self.__sessLog)
  check('panel session writes seen', sessLog.length > 0, sessLog.join(' | ') || 'no session writes at all')
  const sess = await worker.evaluate(() => chrome.storage.session.get(['panelBeatAt', 'panelTab', 'lectureTab']))
  check('panel recorded gone', sess.panelBeatAt === 0, JSON.stringify(sess))
  const fixture = await worker.evaluate(() => chrome.tabs.query({}).then((list) => list.find((t) => t.url?.includes('youtube.com/watch'))?.id))
  check('panel tab is the lecture tab', sess.panelTab === fixture, `panelTab=${sess.panelTab} fixture=${fixture}`)
  await page.waitForFunction(() => !document.querySelector('ytd-watch-flexy')?.hasAttribute('theater'), null, { timeout: 1000 })
    .then(() => check('theater released on close', true))
    .catch(() => {
      check('theater released on close', false, 'ytd-watch-flexy still has [theater]')
    })
  check('panel closed', panelPage.isClosed())

  // Native-close path, the one icon clicks share semantics with: the panel document is
  // destroyed with no close command at all, so only its own pagehide hand (or the worker's
  // panel-watch alarm, within ~30s) can restore the layout.
  panelPage = await context.newPage()
  await panelPage.goto(`chrome-extension://${extId}/src/panel.html`)
  await page.bringToFront()
  await page.waitForFunction(() => document.querySelector('ytd-watch-flexy')?.hasAttribute('theater'), null, { timeout: 12000 })
    .then(() => check('theater engaged again', true))
    .catch(() => check('theater engaged again', false, 'never arrived'))
  const started = Date.now()
  await panelPage.close()
  let released = null
  for (let i = 0; i < 48 && released === null; i++) {
    await sleep(1000)
    if (!(await page.evaluate(() => document.querySelector('ytd-watch-flexy')?.hasAttribute('theater')))) released = Date.now() - started
  }
  check('native close restores layout', released !== null, released ? `${Math.round(released / 1000)}s` : 'no handback within 48s')

  fs.rmSync(profile, { recursive: true, force: true })
} finally {
  await context.close()
  stub.close()
  const failed = results.filter((r) => !r.ok)
  console.log(failed.length ? `\n${failed.length} failed` : '\nall steps passed')
}

async function expectBar(page) {
  await page.waitForSelector('#kedu-bar', { timeout: 10000 })
    .then(() => check('bar mounted', true))
    .catch(() => check('bar mounted', false, 'content script never mounted the bar'))
  const host = await page.evaluate(() => document.querySelector('#kedu-bar')?.parentElement?.id)
  check('bar sits in the title flow, not over the player', host === 'below', `parent #${host}`)
}
