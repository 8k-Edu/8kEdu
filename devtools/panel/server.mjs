import { createReadStream, promises as fs, watch } from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..', '..', 'extension')
const dataRoot = path.resolve(here, '..', '..', 'data')
const port = Number(process.env.PANEL_PORT || 8790)
const video = process.env.PANEL_VIDEO || 'kCc8FmEb1nY'

const DEFAULT_TITLE = "Let's build GPT: from scratch, in code, spelled out."
const DEFAULT_CHANNEL = 'Andrej Karpathy'

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
}

async function readJson(file, fallback) {
  try {
    return JSON.parse(await fs.readFile(file, 'utf8'))
  } catch {
    return fallback
  }
}

async function conceptsOf(id) {
  if (!/^[\w-]+$/.test(id)) return []
  return readJson(path.join(dataRoot, id, 'concepts.json'), [])
}

const oembed = new Map()

// Real titles beat "Lecture kCc8FmEb1nY" in both the demo chrome and the panel, and the request
// is cheap and cached; a failure just falls back to the fixture text.
async function youtubeMeta(id) {
  if (oembed.has(id)) return oembed.get(id)
  const meta = await fetch(`https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v=${id}&format=json`, {
    signal: AbortSignal.timeout(4000),
  })
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null)
  const value = { title: meta?.title, channel: meta?.author ?? meta?.author_name }
  oembed.set(id, value)
  return value
}

async function lectureInfo(id = video, at = 0) {
  const cues = await readJson(path.join(dataRoot, id, 'transcript.json'), [])
  const meta = await youtubeMeta(id)
  return {
    video: id,
    title: meta.title || (id === 'kCc8FmEb1nY' ? DEFAULT_TITLE : `Lecture ${id}`),
    channel: meta.channel || (id === 'kCc8FmEb1nY' ? DEFAULT_CHANNEL : 'YouTube'),
    time: Number(at) || 0,
    duration: Math.round(cues.at(-1)?.end || 0),
  }
}

// The panel's frame capture reads the player, which a cross-origin embed cannot give us. A
// processed lecture already has keyframes on disk; otherwise the video's own thumbnail is a
// truthful still, which is enough to exercise the real /api/frame-widget path end to end.
async function frameFor(id, at) {
  const dir = path.join(dataRoot, id, 'frames')
  const files = await fs.readdir(dir).catch(() => [])
  const jpgs = files.filter((f) => /\.jpe?g$/i.test(f))
  if (jpgs.length) {
    const wanted = Number(at) || 0
    const nearest = jpgs
      .map((f) => ({ f, t: Number(f.match(/(\d+(?:\.\d+)?)/)?.[1] || 0) }))
      .sort((a, b) => Math.abs(a.t - wanted) - Math.abs(b.t - wanted))[0]
    return fs.readFile(path.join(dir, nearest.f))
  }
  if (!/^[\w-]{11}$/.test(id)) return null
  return fetch(`https://i.ytimg.com/vi/${id}/hqdefault.jpg`, { signal: AbortSignal.timeout(5000) })
    .then((r) => (r.ok ? r.arrayBuffer().then((b) => Buffer.from(b)) : null))
    .catch(() => null)
}

const softmax = (time = 58.2) => ({
  has_concept: true,
  widget: 'softmax',
  title: 'Probabilistic Text Generation via Softmax',
  explanation:
    "Adjusting the temperature of the softmax function changes how deterministic or creative the model's next-token predictions are.",
  params: { logits: [2.5, 1.8, 0.2, -1.0, 0.5], temperature: 1.0 },
  time,
})

const THUMB = `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">
  <rect width="320" height="180" fill="#24301f"/>
  <circle cx="160" cy="82" r="26" fill="#9ccf70"/>
  <path d="M153 68 L176 82 L153 96 Z" fill="#24301f"/>
  <text x="160" y="140" fill="#cfe6bc" font-family="system-ui, sans-serif" font-size="14" text-anchor="middle">8kEdu panel</text>
</svg>`

const shimPath = path.join(here, 'chrome-stub.js')

const liveApi = process.env.PREVIEW_API || 'http://localhost:8756'
const liveApp = process.env.PREVIEW_APP || 'http://localhost:5174'

async function panelDocument(query) {
  const html = await fs.readFile(path.join(root, 'src', 'panel.html'), 'utf8')
  const live = query.get('live') === '1'
  const id = query.get('v') || video
  const info = {
    ...(await lectureInfo(id, query.get('t'))),
    live,
    ...(live ? { api: liveApi, app: liveApp } : {}),
  }
  const cfg = JSON.stringify(info).replace(/</g, '\\u003c')
  const boot =
    `<script>window.__PANEL__=${cfg}</script>` +
    `<script src="/__shim.js"></script>` +
    `<script>new EventSource('/__events').addEventListener('reload',()=>location.reload())</script>`
  const first = html.search(/<script\b/i)
  return first < 0 ? html.replace(/<\/body>/i, `${boot}</body>`) : html.slice(0, first) + boot + html.slice(first)
}

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' })
  res.end(JSON.stringify(body))
}

const text = (res, body, status = 200) => {
  res.writeHead(status, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' })
  res.end(body)
}

async function readBody(req) {
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
  } catch {
    return {}
  }
}

function sendFile(res, file, method = 'GET') {
  const type = MIME[path.extname(file).toLowerCase()] || 'application/octet-stream'
  res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' })
  if (method === 'HEAD') return res.end()
  createReadStream(file).on('error', () => res.end()).pipe(res)
}

function resolveStatic(pathname) {
  const rel = pathname.replace(/^\/+/, '')
  const parts = rel.split('/')
  if (!rel || parts.some((p) => p === '' || p === '..' || p === 'node_modules' || p.startsWith('.'))) return null
  const target = path.resolve(root, rel)
  return target.startsWith(`${root}${path.sep}`) ? target : null
}

// The panel runs on this origin, which the real server does not trust to spend a learner's own
// key (see BYO_LOCAL_ORIGINS in serve.py). Proxying keeps those calls server-to-server so the
// dev panel exercises the same code path as the extension instead of being refused for its port.
const readRaw = async (req) => {
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  return Buffer.concat(chunks)
}

async function proxy(req, res, base, pathname, search) {
  const headers = { ...req.headers }
  for (const key of ['host', 'origin', 'referer', 'content-length', 'connection']) delete headers[key]
  const body = req.method === 'GET' || req.method === 'HEAD' ? undefined : await readRaw(req)
  try {
    const upstream = await fetch(base + pathname + search, { method: req.method, headers, body, redirect: 'manual' })
    res.writeHead(upstream.status, {
      'Content-Type': upstream.headers.get('content-type') || 'application/json',
      'Cache-Control': 'no-store',
    })
    res.end(Buffer.from(await upstream.arrayBuffer()))
  } catch (error) {
    text(res, `panel server: upstream ${base} failed — ${error.message}`, 502)
  }
}

const clients = new Set()

function openEvents(req, res) {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
  })
  res.write('retry: 500\n\n')
  clients.add(res)
  req.on('close', () => clients.delete(res))
}

const pushReload = () => {
  for (const client of clients) client.write('event: reload\ndata: 1\n\n')
}

// The extension only ever renders in Chrome's side panel, a narrow column; shown at window width
// the fluid layout reads as a different design. Frame it at that width instead of mocking a browser.
function shell(width) {
  const sizes = [320, 380, 440]
    .map((w) => `<a href="/?w=${w}"${w === width ? ' aria-current="page"' : ''}>${w}</a>`)
    .join('')
  return `<!doctype html>
<meta charset="utf-8">
<title>8kEdu panel server</title>
<style>
  html, body { height: 100%; margin: 0; background: #1b1d19; }
  body { display: grid; place-items: center; }
  .screen { width: ${width}px; height: 100%; background: #fff; box-shadow: 0 0 0 1px #0004, 0 18px 60px #0008; }
  iframe { display: block; width: 100%; height: 100%; border: 0; }
  .sizes { position: fixed; top: 8px; left: 50%; transform: translateX(-50%); display: flex; gap: 6px;
           font: 12px system-ui, sans-serif; color: #9aa38f; }
  .sizes a { color: inherit; text-decoration: none; padding: 2px 8px; border: 1px solid #ffffff22; border-radius: 99px; }
  .sizes a[aria-current] { background: #9ccf70; color: #1b1d19; border-color: transparent; }
</style>
<div class="sizes">${sizes}<a href="/demo">demo</a></div>
<div class="screen"><iframe src="/src/panel.html" title="8kEdu panel"></iframe></div>`
}

// Full-page context: the panel only makes sense next to the player it is describing, so this
// puts a real YouTube embed and the injected bar beside it at the same proportions as the browser.
function demoShell(info) {
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c])
  return `<!doctype html>
<meta charset="utf-8">
<title>${esc(info.title)} — 8kEdu panel</title>
<style>
  html, body { height: 100%; margin: 0; background: #0f1115; font: 14px system-ui, sans-serif; }
  [hidden] { display: none !important; }
  .frame { display: flex; height: 100%; }
  .browser { flex: 1; min-width: 0; display: flex; flex-direction: column; background: #fff; }
  .tabs { display: flex; gap: 6px; padding: 8px 10px 0; background: #dee1e6; }
  .tab { display: flex; align-items: center; gap: 6px; border: 0; background: #e8eaed;
         border-radius: 8px 8px 0 0; padding: 8px 14px; font-size: 12px; cursor: pointer;
         color: #3c4043; max-width: 340px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .tab.on { background: #fff; color: #0f0f0f; }
  .dot { width: 7px; height: 7px; margin-left: auto; border-radius: 50%; background: #c4c7c5; }
  .tab[data-panel="open"] .dot { background: #34a853; }
  .toolbar { display: flex; align-items: center; gap: 10px; padding: 8px 10px; background: #fff;
             border-bottom: 1px solid #e5e7eb; }
  .url { flex: 1; background: #f1f3f4; border-radius: 99px; padding: 6px 12px; font-size: 12px;
         color: #3c4043; overflow: hidden; white-space: nowrap; }
  .toolbar a { font-size: 12px; color: #1a73e8; text-decoration: none; }
  .pane { flex: 1; overflow: auto; background: #fff; color: #0f0f0f; }
  .ytbar { display: flex; align-items: center; gap: 10px; padding: 8px 16px; border-bottom: 1px solid #eee;
           font-weight: 700; }
  .ytbar .logo { color: #ff0033; }
  .player { background: #000; aspect-ratio: 16 / 9; max-height: 62vh; }
  .player iframe { display: block; width: 100%; height: 100%; border: 0; }
  .bar { display: flex; gap: 8px; align-items: center; padding: 8px 14px; background: #0f0f0f;
         color: #d7dbd2; font-size: 12px; }
  .bar b { color: #9ccf70; }
  .bar span { padding: 3px 10px; border: 1px solid #ffffff2e; border-radius: 99px; cursor: pointer; }
  .meta { padding: 12px 16px; }
  .meta h1 { margin: 0 0 4px; font-size: 16px; }
  .meta p { margin: 0; color: #606060; font-size: 12px; }
  .docs { padding: 26px 30px; max-width: 640px; line-height: 1.55; }
  .docs h1 { margin: 0 0 6px; font-size: 22px; }
  .docs p { color: #4a4f45; }
  .side { width: 380px; flex: none; background: #fff; border-left: 1px solid #0003; position: relative; }
  .side iframe { display: block; width: 100%; height: 100%; border: 0; }
  .side-empty { height: 100%; display: grid; place-content: center; gap: 8px; padding: 24px;
                text-align: center; color: #4a4f45; background: #f7f8f4; }
  .side-empty h2 { margin: 0; font-size: 15px; color: #1b1d19; }
  .side-empty p { margin: 0; font-size: 12px; max-width: 260px; }
  .side-empty button { justify-self: center; margin-top: 6px; padding: 7px 14px; border: 0;
                       border-radius: 99px; background: #1b1d19; color: #9ccf70; font: inherit;
                       font-size: 12px; cursor: pointer; }
</style>
<div class="frame">
  <div class="browser">
    <div class="tabs">
      <button class="tab" data-tab="lecture" data-panel="open"><span>${esc(info.title)} - YouTube</span><i class="dot" title="panel open"></i></button>
      <button class="tab" data-tab="docs"><span>example.com - Docs</span><i class="dot" title="panel closed"></i></button>
    </div>
    <div class="toolbar">
      <div class="url" id="url">https://www.youtube.com/watch?v=${esc(info.video)}</div>
      <a href="/?w=380">panel only</a>
    </div>
    <div class="pane" id="pane-lecture">
      <div class="ytbar"><span class="logo">▶</span> YouTube</div>
      <div class="player"><iframe src="https://www.youtube.com/embed/${esc(info.video)}"
        title="${esc(info.title)}" allow="accelerometer; autoplay; encrypted-media; picture-in-picture"
        allowfullscreen></iframe></div>
      <div class="bar"><b>8kEdu</b><span data-act="make">make a widget</span><span data-act="point">point at the screen</span><a href="http://localhost:5174/" target="_blank">dashboard</a></div>
      <div class="meta"><h1>${esc(info.title)}</h1><p>${esc(info.channel)}</p></div>
    </div>
    <div class="pane" id="pane-docs" hidden>
      <div class="docs">
        <h1>example.com</h1>
        <p>Not a lecture. The panel belongs to the lecture tab and is not shown here.</p>
        <p>Switch back to the lecture tab: its panel is still open, exactly where you left it.</p>
      </div>
    </div>
  </div>
  <div class="side" id="side">
    <iframe id="panel" src="/src/panel.html?live=1&v=${esc(info.video)}&t=${esc(info.time)}" title="8kEdu panel"></iframe>
    <div class="side-empty" id="side-empty" hidden>
      <h2 id="side-title">Panel closed on this tab</h2>
      <p id="side-copy">The lecture tab remembers whether you closed it.</p>
      <button id="side-open" type="button">Open the panel</button>
    </div>
  </div>
</div>
<script>
  const state = {
    tab: 'lecture',
    open: { lecture: true, docs: false },
    urls: { lecture: 'https://www.youtube.com/watch?v=${esc(info.video)}', docs: 'https://example.com/' },
  }
  const panel = document.querySelector('#panel')
  const empty = document.querySelector('#side-empty')
  const url = document.querySelector('#url')
  const tabs = [...document.querySelectorAll('.tab')]
  const panes = { lecture: document.querySelector('#pane-lecture'), docs: document.querySelector('#pane-docs') }

  function paint() {
    for (const tab of tabs) {
      tab.classList.toggle('on', tab.dataset.tab === state.tab)
      tab.dataset.panel = state.open[tab.dataset.tab] ? 'open' : 'closed'
    }
    for (const [name, pane] of Object.entries(panes)) pane.hidden = name !== state.tab
    url.textContent = state.urls[state.tab]
    const shown = state.open[state.tab] === true
    panel.hidden = !shown
    empty.hidden = shown
    document.querySelector('#side-title').textContent =
      state.tab === 'lecture' ? 'Panel closed on this tab' : 'No lecture panel here'
    document.querySelector('#side-copy').textContent = state.tab === 'lecture'
      ? 'The lecture tab remembers whether you closed it.'
      : 'The panel belongs to the lecture tab. Switching back restores it there.'
    document.querySelector('#side-open').hidden = state.tab !== 'lecture'
  }

  for (const tab of tabs) {
    tab.addEventListener('click', () => { state.tab = tab.dataset.tab; paint() })
  }
  document.querySelector('#side-open').addEventListener('click', () => { state.open[state.tab] = true; paint() })

  // The panel's own close link asks the worker to close it; in the demo the parent is the worker.
  window.__keduDemoPanel = (message) => {
    if (message?.toggle) state.open[state.tab] = false
    paint()
    return { closed: true }
  }

  document.querySelectorAll('.bar [data-act]').forEach((button) => {
    button.addEventListener('click', () => {
      if (state.tab !== 'lecture') return
      state.open.lecture = true
      paint()
      panel.contentDocument?.querySelector('[data-act="' + button.dataset.act + '"]')?.click()
    })
  })

  paint()
</script>`
}

async function route(req, res, pathname) {
  const method = req.method || 'GET'

  if (pathname === '/') {
    const asked = Number(new URL(req.url, `http://${req.headers.host || 'localhost'}`).searchParams.get('w'))
    const width = Number.isFinite(asked) && asked > 0 ? Math.min(Math.max(asked, 280), 720) : 380
    res.writeHead(200, { 'Content-Type': MIME['.html'], 'Cache-Control': 'no-store' })
    return res.end(shell(width))
  }
  if (pathname === '/demo') {
    const query = new URL(req.url, `http://${req.headers.host || 'localhost'}`).searchParams
    const html = demoShell(await lectureInfo(query.get('v') || video, query.get('t')))
    res.writeHead(200, { 'Content-Type': MIME['.html'], 'Cache-Control': 'no-store' })
    return res.end(html)
  }
  if (pathname === '/__frame') {
    const query = new URL(req.url, `http://${req.headers.host || 'localhost'}`).searchParams
    const image = await frameFor(query.get('video') || video, Number(query.get('time') || 0))
    if (!image) return text(res, 'no frame for this lecture', 404)
    res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'no-store' })
    return res.end(image)
  }
  if (pathname.startsWith('/__api/')) {
    return proxy(req, res, liveApi, pathname.slice('/__api'.length), new URL(req.url, 'http://x').search)
  }
  if (pathname.startsWith('/__app/')) {
    return proxy(req, res, liveApp, pathname.slice('/__app'.length), new URL(req.url, 'http://x').search)
  }
  if (pathname === '/__events') return openEvents(req, res)
  if (pathname === '/__shim.js') return sendFile(res, shimPath, method)
  if (pathname === '/__thumb.svg') {
    res.writeHead(200, { 'Content-Type': 'image/svg+xml', 'Cache-Control': 'no-store' })
    return res.end(THUMB)
  }
  if (pathname === '/src/panel.html') {
    const query = new URL(req.url, `http://${req.headers.host || 'localhost'}`).searchParams
    const html = await panelDocument(query)
    res.writeHead(200, { 'Content-Type': MIME['.html'], 'Cache-Control': 'no-store' })
    return res.end(html)
  }
  if (pathname === '/favicon.ico') return sendFile(res, path.join(root, 'icons', 'icon48.png'), method)

  if (pathname === '/api/info') {
    return json(res, { backend: 'stub', model: 'nvidia/nemotron-3.5-super-vl:free', engine: 'default' })
  }
  if (pathname === '/api/engines') {
    return json(res, {
      engines: [
        {
          id: 'default',
          label: 'Server default',
          available: true,
          model: 'nvidia/nemotron-3.5-super-vl:free',
          models: ['nvidia/nemotron-3.5-super-vl:free', 'anthropic/claude-sonnet-4'],
          metered: false,
        },
        {
          id: 'lmstudio',
          label: 'LM Studio',
          available: true,
          model: 'qwen/qwen2.5-vl-7b',
          models: ['qwen/qwen2.5-vl-7b', 'google/gemma-3-4b'],
          metered: false,
        },
        {
          id: 'byok:opencode',
          label: 'OpenCode Console · BYOK',
          available: true,
          model: 'deepseek-v4.1-flash',
          models: ['deepseek-v4.1-flash'],
          metered: false,
          auth: false,
        },
      ],
    })
  }
  if (pathname === '/api/billing') return json(res, { credits: 19, limit: 20, plan: 'uploaded' })
  if (pathname === '/api/prefs') return json(res, method === 'POST' ? { ok: true } : {})
  // The preview has no ChatGPT plan and no loopback listener; answer the way a server with the
  // flag off does, so the panel's sign-in row has something honest to show.
  if (pathname === '/api/siwc/status') return json(res, { enabled: false, signed_in: false })
  if (pathname === '/api/siwc/start') {
    return json(res, { ok: false, error: 'ChatGPT sign-in is off in the preview server' })
  }
  if (pathname === '/api/keys') {
    return json(res, method === 'POST'
      ? { ok: true }
      : { providers: [{ id: 'openai', label: 'OpenAI' }, { id: 'anthropic', label: 'Anthropic' }], held: [] })
  }
  if (pathname === '/api/saved-widgets') {
    const saved = (await conceptsOf(video))
      .filter((c) => c?.widget && c.widget !== 'none')
      .slice(0, 2)
      .map((c) => ({ ...c, user_made: true }))
    return json(res, saved)
  }
  if (pathname === '/api/transcript/have') return json(res, { have: true, cues: 214 })
  if (pathname === '/api/transcript') return json(res, { cues: [], have: true })
  if (pathname === '/api/widget' && method === 'POST') {
    const body = await readBody(req)
    return json(res, softmax(Number(body.time) || undefined))
  }

  const concepts = pathname.match(/^\/([\w-]+)\/concepts\.json$/)
  if (concepts) return json(res, await conceptsOf(concepts[1]))

  if (method !== 'GET' && method !== 'HEAD') return text(res, 'not found', 404)
  const file = resolveStatic(pathname)
  if (!file) return text(res, 'not found', 404)
  try {
    await fs.access(file)
  } catch {
    return text(res, 'not found', 404)
  }
  return sendFile(res, file, method)
}

const server = http.createServer(async (req, res) => {
  const pathname = decodeURIComponent(new URL(req.url, `http://${req.headers.host || '127.0.0.1'}`).pathname)
  try {
    await route(req, res, pathname)
  } catch (error) {
    // The stack is for the terminal this server was started from, never for the page: the
    // preview panel shows what it is told, and a thrown error can carry a path or a token.
    console.error(`panel-server: ${pathname} failed`, error)
    if (!res.headersSent) json(res, { error: 'panel server: request failed (see the terminal)' }, 500)
    else res.end()
  }
})

let pending = null
const scheduleReload = () => {
  clearTimeout(pending)
  pending = setTimeout(pushReload, 120)
}

for (const target of [path.join(root, 'src'), path.join(root, 'icons')]) {
  try {
    watch(target, { recursive: true }, scheduleReload)
  } catch (error) {
    console.warn(`panel-server: cannot watch ${target}: ${error.message}`)
  }
}
try {
  watch(path.join(root, 'manifest.json'), scheduleReload)
} catch { /* the manifest is optional for the panel server */ }

const heartbeat = setInterval(() => {
  for (const client of clients) client.write(': keepalive\n\n')
}, 25000)

server.on('error', (error) => {
  console.error(error.code === 'EADDRINUSE'
    ? `panel-server: port ${port} is taken — set PANEL_PORT to another one`
    : `panel-server: ${error.message}`)
  process.exit(1)
})

server.listen(port, '127.0.0.1', () => {
  console.log(`panel-server: http://127.0.0.1:${port}  (lecture ${video})`)
})

const shutdown = () => {
  clearInterval(heartbeat)
  for (const client of clients) client.end()
  server.close(() => process.exit(0))
  setTimeout(() => process.exit(0), 500).unref()
}
process.on('SIGINT', shutdown)
process.on('SIGTERM', shutdown)
