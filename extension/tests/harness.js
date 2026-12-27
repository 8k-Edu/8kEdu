// @ts-check
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from '@playwright/test'
import { hideChromiumFromDock } from '../scripts/dockless-chromium.mjs'
import { watchConsole } from './console.js'

/**
 * @typedef {Record<string, unknown>} StubBody
 * @typedef {{
 *   path: string,
 *   search: string,
 *   method: string | undefined,
 *   headers: import('node:http').IncomingHttpHeaders,
 *   body: StubBody | null,
 * }} ReceivedCall
 * @typedef {{
 *   engines?: unknown,
 *   keys?: unknown,
 *   models?: Record<string, unknown>,
 *   status?: unknown,
 *   statusAfter?: unknown,
 *   start?: unknown,
 *   me?: unknown,
 *   prefs?: unknown,
 *   [key: string]: unknown,
 * }} StubOptions
 * @typedef {{ origin: string, received: ReceivedCall[], close: () => void }} StubServer
 * @typedef {{
 *   context: import('@playwright/test').BrowserContext,
 *   worker: import('@playwright/test').Worker,
 * }} Launched
 */

export const EXTENSION = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

export const SPEC = {
  has_concept: true,
  widget: 'matrix_mul',
  title: 'Language Model Head Projection',
  explanation: 'Projects x into logits by multiplying with W.',
  params: { a: [[0.8, -1.3, 2.1], [-0.5, 1.7, 0.4]], b: [[1.2, 0.9], [-0.7, 2.4], [0.3, -1.1]] },
}

// A canvas captureStream gives the <video> real decoded pixels, so videoWidth/videoHeight are
// truthful and drawImage produces an untainted frame — the same conditions as a real lecture.
const FIXTURE = `<!doctype html><meta charset="utf-8"><title>Fixture — YouTube</title>
<body style="margin:0;background:#111">
<div id="page">
  <!-- YouTube's real shape: the player sits inside an ABSOLUTELY positioned container, which is
       why a bar inserted beside the player overlaps the title instead of pushing it down. -->
  <div id="player-full-bleed-container" style="position:relative;height:360px">
    <div id="player-container" style="position:absolute;inset:0">
      <ytd-player id="ytd-player"><div id="container">
        <div id="movie_player" class="html5-video-player" style="position:relative;width:640px;height:360px">
          <video class="html5-main-video" style="width:100%;height:100%"></video>
        </div>
      </div></ytd-player>
    </div>
  </div>
  <!-- As YouTube nests them: #above-the-fold lives inside #below, so a bar inserted as the
       first row of #below lands under the player and above the title either way. -->
  <div id="below">
    <ytd-watch-metadata>
      <div id="above-the-fold">
        <h1 id="fixture-title" style="margin:0;color:#fff">When the Bubble Bursts</h1>
      </div>
    </ytd-watch-metadata>
    <div id="owner">Channel</div><div id="title">A lecture</div>
  </div>
</div>
<script>
  const canvas = document.createElement('canvas')
  canvas.width = 640; canvas.height = 360
  const ctx = canvas.getContext('2d')
  let n = 0
  setInterval(() => {
    ctx.fillStyle = '#1e1e1e'; ctx.fillRect(0, 0, 640, 360)
    ctx.fillStyle = '#d4d4d4'; ctx.font = '20px monospace'
    ctx.fillText('logits = x @ W  ' + (n++), 40, 180)
  }, 100)
  const video = document.querySelector('video')
  video.srcObject = canvas.captureStream(10)
  video.muted = true
  video.play()

  const player = document.querySelector('#movie_player')
  player.getPlayerResponse = () => ({
    videoDetails: { videoId: 'kCc8FmEb1nY', title: "Let's build GPT", author: 'Andrej Karpathy', lengthSeconds: '6720' },
    captions: { playerCaptionsTracklistRenderer: { captionTracks: [
      { languageCode: 'en', baseUrl: 'https://www.youtube.com/api/timedtext?v=kCc8FmEb1nY&lang=en' },
    ] } },
  })
  player.seekTo = (t) => { window.__seeked = t }
  window.__showAd = () => document.body.classList.add('ad-showing')
</script>
</body>`

/** @param {StubOptions} [siwc] @returns {Promise<StubServer>} */
export async function stubApi(siwc = {}) {
  /** @type {ReceivedCall[]} */
  const received = []
  let started = false
  const server = http.createServer((req, res) => {
    let body = ''
    req.on('data', (c) => { body += c })
    req.on('end', () => {
      const url = new URL(req.url ?? '/', 'http://localhost')
      received.push({
        path: url.pathname, search: url.search, method: req.method, headers: req.headers,
        body: body ? JSON.parse(body) : null,
      })
      res.setHeader('Access-Control-Allow-Origin', '*')
      res.setHeader('Content-Type', 'application/json')
      if (url.pathname === '/api/frame-widget') {
        res.end(JSON.stringify({ ...SPEC, time: 3537.0, user_made: true, source: 'extension', id: 'x1', saved: true }))
      } else if (url.pathname === '/api/transcript') {
        res.end(JSON.stringify({ video: 'kCc8FmEb1nY', cues: [
          { start: 1, end: 4, text: 'the language model head' },
          { start: 5, end: 8, text: 'projects back to vocabulary size' },
          { start: 900, end: 903, text: 'a passage from far away in the lecture' },
        ] }))
      } else if (url.pathname === '/api/engines') {
        // engine_catalogue() always sends `available`; a stub that omits it reads as offline
        // to the panel, which tags and disables anything not explicitly available.
        res.end(JSON.stringify(siwc.engines ?? { engines: [
          { id: 'default', label: 'server default · stub', model: 'stub-model', models: [], available: true },
          { id: 'lmstudio', label: 'LM Studio · on this machine', model: 'local-model', models: ['local-model'], available: true },
          { id: 'ollama', label: 'Ollama · on this machine', model: '', models: [], available: false },
          { id: 'byok:openai', label: 'your OpenAI key', model: 'gpt-5', models: [], available: true },
          { id: 'openrouter', label: 'OpenRouter · metered', model: 'nvidia/nemotron-3.5-super-vl:free', models: [], metered: true, available: true },
        ] }))
      } else if (url.pathname === '/api/keys') {
        res.end(JSON.stringify(req.method === 'POST' ? { ok: true, held: ['openai'] } : (siwc.keys ?? {
          held: [], providers: [{
            id: 'openai', label: 'OpenAI', prefix: 'sk-', vision: true,
            docs: 'https://platform.openai.com/api-keys', default_model: 'gpt-5',
            models: [], held: false,
          }],
        })))
      } else if (url.pathname === '/api/keys/models') {
        const provider = url.searchParams.get('provider')
        const discovered = provider === null ? undefined : siwc.models?.[provider]
        res.end(JSON.stringify(discovered ?? { ok: true, provider, models: [], discovered: false }))
      } else if (url.pathname.startsWith('/api/siwc/')) {
        // No entry means a server built before BYOS existed, which 404s these. Status and start
        // answer anyway: a failing fetch is a console error, and every current server has them.
        const leaf = url.pathname.split('/').pop() ?? ''
        if (leaf === 'signout') { res.end('{"ok":true}'); return }
        if (leaf === 'start') started = true
        const reply = leaf === 'status'
          ? (started && siwc.statusAfter ? siwc.statusAfter : (siwc.status ?? { enabled: false, signed_in: false }))
          : leaf === 'start'
            ? (siwc.start ?? { ok: false, error: 'ChatGPT sign-in is off on this server' })
            : siwc[leaf]
        if (reply) { res.end(JSON.stringify(reply)) } else { res.statusCode = 404; res.end('{}') }
      } else if (url.pathname === '/api/info') {
        res.end(JSON.stringify({ backend: 'stub', model: 'stub-model', mode: 'local', cloud: false }))
      } else if (url.pathname === '/api/me') {
        // A real server answers this; the popup probes it for the account role.
        res.end(JSON.stringify(siwc.me ?? { signed_in: false }))
      } else if (url.pathname === '/api/prefs') {
        // Shared source/engine prefs. Both surfaces GET this and POST their choice back.
        res.end(JSON.stringify(siwc.prefs ?? {}))
      } else if (url.pathname === '/api/engines') {
        res.end(JSON.stringify(siwc.engines ?? { engines: [
          { id: 'default', label: 'server default · stub', model: 'stub-model', models: ['stub-model'], metered: false, auth: false, available: true },
          { id: 'openrouter', label: 'OpenRouter · metered', model: 'stub/vision', models: ['stub/vision-a', 'stub/vision-b'], metered: true, auth: true, available: true },
        ] }))
      } else if (url.pathname === '/api/billing') {
        res.end(JSON.stringify({ credits: 12 }))
      } else if (url.pathname === '/') {
        // launch() seeds this origin as ownApp, so it stands in for the dashboard as well as
        // the API. The worker probes the dashboard root to find which address is actually
        // serving; a 404 here would send every "open the dashboard" link to the hosted site.
        res.setHeader('Content-Type', 'text/html')
        res.end('<!doctype html><title>8kEdu stub dashboard</title>')
      } else {
        res.statusCode = 404
        res.end('{}')
      }
    })
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(undefined)))
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('stub server did not bind a port')
  return { origin: `http://127.0.0.1:${address.port}`, received, close: () => server.close() }
}

// Stable Chrome dropped --load-extension, and the headless shell cannot run extensions at all.
// Full Chromium under the new headless mode is the one combination that loads one.
/** @param {string} api @returns {Promise<Launched>} */
export async function launch(api) {
  hideChromiumFromDock(chromium.executablePath())
  const context = await chromium.launchPersistentContext('', {
    channel: 'chromium',
    headless: !process.env.KEDU_HEADED,
    args: [`--disable-extensions-except=${EXTENSION}`, `--load-extension=${EXTENSION}`],
  })
  let worker = context.serviceWorkers()[0]
  if (!worker) worker = await context.waitForEvent('serviceworker')
  // ownApi is where the account, keys and prefs live — seeded too, or those calls escape the
  // stub and hit a real server on localhost:8756.
  await worker.evaluate(
    (settings) => chrome.storage.local.set(settings),
    { api, app: api, ownApi: api, ownApp: api },
  )
  await context.route('https://www.youtube.com/watch*', (route) =>
    route.fulfill({ contentType: 'text/html', body: FIXTURE }))
  return { context, worker }
}

/**
 * @param {import('@playwright/test').BrowserContext} context
 * @returns {Promise<import('@playwright/test').Page>}
 */
export async function newPage(context) {
  const page = await context.newPage()
  watchConsole(page)
  return page
}

/**
 * @param {import('@playwright/test').Worker} worker
 * @returns {Promise<{ spec?: KeduWidgetSpec | null, video?: string }>}
 */
export const storedSpec = (worker) =>
  worker.evaluate(() => chrome.storage.local.get(['spec', 'video']))
