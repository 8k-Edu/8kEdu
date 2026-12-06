// @ts-check
const TAG = '8kedu'
const CONTEXT_S = 30

/**
 * @typedef {{ start: number, text: string }} Cue
 * @typedef {{ x: number, y: number, w: number, h: number }} Region
 * @typedef {{ ok?: boolean, error?: string, result?: unknown }} Reply
 * @typedef {{ error: string }} CaptureError
 * @typedef {{ image: string, time: number, canvas: HTMLCanvasElement }} CaptureOk
 * @typedef {{ opened?: boolean, closed?: boolean }} PanelResult
 * @typedef {{ error?: string, widget?: string, title?: string }} WidgetSpec
 * @typedef {{ kind: 'invoke', act?: string }
 *   | { kind: 'theater', mode?: string }
 *   | { kind: 'seek', time: number }
 *   | { kind: 'state' }} PanelMessage
 */

let seq = 0
/** @type {Cue[] | null} */
let cues = null
let cuesFor = ''
/** @type {{ x0: number, y0: number } | null} */
let dragging = null

/**
 * @param {Record<string, unknown>} msg
 * @returns {Promise<Reply | undefined>}
 */
const send = (msg) => chrome.runtime.sendMessage(msg)
/** @returns {HTMLVideoElement | null} */
const videoEl = () => document.querySelector('.html5-main-video') || document.querySelector('video')
const playerEl = () => document.querySelector('.html5-video-player')
const adShowing = () =>
  !!document.querySelector('.ad-showing, .ytp-ad-player-overlay, .ytp-ad-player-overlay-layout')

/**
 * @overload
 * @param {'details'} kind
 * @returns {Promise<KeduDetails | null>}
 */
/**
 * @overload
 * @param {'seek'} kind
 * @param {{ time: number }} extra
 * @returns {Promise<boolean | null>}
 */
/**
 * @overload
 * @param {'theater'} kind
 * @param {{ mode: string }} extra
 * @returns {Promise<boolean | null>}
 */
/**
 * @param {string} kind
 * @param {Record<string, unknown>} [extra]
 * @returns {Promise<unknown>}
 */
function askPage(kind, extra = {}) {
  const id = ++seq
  return new Promise((resolve) => {
    /** @param {MessageEvent} e */
    const onMessage = (e) => {
      const data = /** @type {KeduPageResponse | null} */ (e.data)
      if (e.source !== window || !data || data.tag !== TAG || data.dir !== 'res' || data.id !== id) return
      window.removeEventListener('message', onMessage)
      resolve(data.payload)
    }
    window.addEventListener('message', onMessage)
    window.postMessage({ tag: TAG, dir: 'req', id, kind, ...extra }, '*')
    setTimeout(() => {
      window.removeEventListener('message', onMessage)
      resolve(null)
    }, 4000)
  })
}

// currentTime jumps the instant a seek is issued, but the decoder can still be holding the
// previous frame. Capturing then pairs an old image with a new timestamp — and that mismatch
// gets cached under the new moment's key, so every later learner inherits it.
/**
 * @param {HTMLVideoElement} video
 * @returns {Promise<void>}
 */
function presentedFrame(video) {
  if (!video.requestVideoFrameCallback) return Promise.resolve()
  return new Promise((resolve) => {
    let settled = false
    const done = () => { if (!settled) { settled = true; resolve() } }
    video.requestVideoFrameCallback(done)
    setTimeout(done, 600)
  })
}

/** @returns {Promise<CaptureOk | CaptureError>} */
async function capture() {
  const video = videoEl()
  if (!video || !video.videoWidth) return { error: 'the player is still loading' }
  if (adShowing()) return { error: 'an ad is playing — skip it, then try again' }
  if (video.seeking) await presentedFrame(video)
  const canvas = document.createElement('canvas')
  canvas.width = video.videoWidth
  canvas.height = video.videoHeight
  const ctx = /** @type {CanvasRenderingContext2D} */ (canvas.getContext('2d'))
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
  try {
    return { image: canvas.toDataURL('image/jpeg', 0.92), time: video.currentTime, canvas }
  } catch {
    return { error: "this video's frames are protected and can't be read" }
  }
}

// What the panel shows while it waits: the exact pixels the model is about to be given,
// cropped the same way the server will crop them.
/**
 * @param {HTMLCanvasElement} canvas
 * @param {Region | null} region
 * @param {number} [max]
 * @returns {string}
 */
function previewOf(canvas, region, max = 360) {
  const sx = region ? Math.round(region.x * canvas.width) : 0
  const sy = region ? Math.round(region.y * canvas.height) : 0
  const sw = region ? Math.max(1, Math.round(region.w * canvas.width)) : canvas.width
  const sh = region ? Math.max(1, Math.round(region.h * canvas.height)) : canvas.height
  const scale = Math.min(1, max / sw)
  const out = document.createElement('canvas')
  out.width = Math.max(1, Math.round(sw * scale))
  out.height = Math.max(1, Math.round(sh * scale))
  const ctx = /** @type {CanvasRenderingContext2D} */ (out.getContext('2d'))
  ctx.drawImage(canvas, sx, sy, sw, sh, 0, 0, out.width, out.height)
  try {
    return out.toDataURL('image/jpeg', 0.7)
  } catch {
    return ''
  }
}

/**
 * @param {KeduDetails} details
 * @returns {Promise<Cue[]>}
 */
async function transcriptFor(details) {
  if (cuesFor === details.video && cues) return cues
  const english = details.tracks.find((t) => t.lang === 'en' && !t.asr)
    || details.tracks.find((t) => t.lang.startsWith('en'))
    || details.tracks[0]
  const reply = await send({ kind: 'transcript', url: english?.url || '', video: details.video })
  cues = reply?.ok ? /** @type {Cue[]} */ (reply.result) : []
  cuesFor = details.video
  return cues
}

/**
 * @param {Cue[]} list
 * @param {number} t
 * @returns {string}
 */
const windowAt = (list, t) =>
  list
    .filter((c) => c.start > t - CONTEXT_S && c.start < t + CONTEXT_S)
    .map((c) => c.text)
    .join(' ')
    .slice(0, 1000)

/** @param {Region | null} region */
async function mint(region) {
  // Chrome only opens a side panel while a user gesture is live, and the gesture is long gone
  // by the time inference returns — so attempt it before anything awaits.
  const panelReply = await send({ kind: 'panel' })
  const panel = /** @type {PanelResult | null} */ (panelReply?.result)
  const panelShown = Boolean(panel?.opened || panel?.closed)
  void send({ kind: 'progress', stage: 'capturing' })
  const shot = await capture()
  if ('error' in shot) {
    void send({ kind: 'progress', stage: 'error', error: shot.error })
    return showStatus(shot.error, true)
  }
  showStatus(region ? 'reading that region…' : 'reading this frame…')
  void send({ kind: 'progress', stage: 'reading', preview: previewOf(shot.canvas, region), region: Boolean(region) })
  const details = await askPage('details')
  if (!details?.video) {
    void send({ kind: 'progress', stage: 'error', error: 'could not identify this video' })
    return showStatus('could not identify this video', true)
  }
  const text = windowAt(await transcriptFor(details), shot.time)
  const reply = await send({
    kind: 'widget',
    payload: { video: details.video, time: shot.time, image: shot.image, text, ...(region || {}) },
  })
  if (!reply?.ok) return showStatus(reply?.error || 'the 8kEdu API is unreachable', true)
  const spec = /** @type {WidgetSpec} */ (reply.result)
  if (spec?.error) return showStatus(spec.error, true)
  showStatus(spec.widget
    ? `${spec.title || spec.widget} is ready${panelShown ? '' : ' — open the panel to see it'}`
    : 'answered')
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let statusTimer

/**
 * @param {string} text
 * @param {boolean} [bad]
 */
function showStatus(text, bad = false) {
  const el = document.querySelector('#kedu-status')
  if (!el) return
  el.textContent = text
  el.classList.toggle('kedu-bad', bad)
  clearTimeout(statusTimer)
  statusTimer = setTimeout(() => {
    if (el.textContent === text) el.textContent = ''
  }, 6000)
}

// theaterize replies false while the player is still building its controls, so retry briefly.
/**
 * @param {string} [mode]
 * @param {number} [n]
 */
function theaterize(mode = 'in', n = 4) {
  void askPage('theater', { mode }).then((done) => {
    if (!done && n > 1) setTimeout(() => theaterize(mode, n - 1), 700)
  })
}

function startPointing() {
  const player = playerEl()
  if (!player || document.querySelector('#kedu-drag')) return
  const layer = document.createElement('div')
  layer.id = 'kedu-drag'
  layer.innerHTML = '<div id="kedu-box"></div><div id="kedu-hint">drag a box around anything on screen</div>'
  player.appendChild(layer)
  const box = /** @type {HTMLElement} */ (layer.querySelector('#kedu-box'))

  const stop = () => {
    layer.remove()
    dragging = null
  }
  layer.addEventListener('mousedown', (e) => {
    const r = layer.getBoundingClientRect()
    dragging = { x0: e.clientX - r.left, y0: e.clientY - r.top }
    box.style.display = 'block'
    e.preventDefault()
  })
  layer.addEventListener('mousemove', (e) => {
    if (!dragging) return
    const r = layer.getBoundingClientRect()
    const x = e.clientX - r.left
    const y = e.clientY - r.top
    Object.assign(box.style, {
      left: `${Math.min(x, dragging.x0)}px`,
      top: `${Math.min(y, dragging.y0)}px`,
      width: `${Math.abs(x - dragging.x0)}px`,
      height: `${Math.abs(y - dragging.y0)}px`,
    })
  })
  layer.addEventListener('mouseup', (e) => {
    if (!dragging) return stop()
    const r = layer.getBoundingClientRect()
    const x = Math.min(e.clientX - r.left, dragging.x0)
    const y = Math.min(e.clientY - r.top, dragging.y0)
    const w = Math.abs(e.clientX - r.left - dragging.x0)
    const h = Math.abs(e.clientY - r.top - dragging.y0)
    stop()
    if (w < 12 || h < 12) return showStatus('that box was too small')
    void mint({ x: x / r.width, y: y / r.height, w: w / r.width, h: h / r.height })
  })
  layer.addEventListener('keydown', (e) => e.key === 'Escape' && stop())
  document.addEventListener('keydown', function esc(e) {
    if (e.key !== 'Escape') return
    document.removeEventListener('keydown', esc)
    stop()
  })
}

// The player's own ancestors are absolutely positioned (#player-container), so a bar inserted
// next to the player is laid out inside that box and overlaps the title beneath it. These hosts
// are in normal flow under the player, in both the default and theater layouts.
const BAR_HOSTS = ['#below', '#above-the-fold', 'ytd-watch-metadata', '#primary-inner']

function barHost() {
  for (const sel of BAR_HOSTS) {
    const host = document.querySelector(sel)
    if (host) return host
  }
  return null
}

function mountBar() {
  if (document.querySelector('#kedu-bar')) return
  // The player's own containers are absolutely positioned for the video alone, so a bar placed
  // beside the player paints over the metadata that follows it — the title. BAR_HOSTS are the
  // normal document flow the title lives in; the bar becomes the first row of whichever exists.
  const flow = barHost()
  const player = playerEl()
  const host = flow || player?.parentElement
  if (!host) return
  const bar = document.createElement('div')
  bar.id = 'kedu-bar'
  bar.innerHTML = `
    <span id="kedu-mark">8kEdu</span>
    <button id="kedu-make" type="button">make a widget</button>
    <button id="kedu-point" type="button">point at the screen</button>
    <button id="kedu-open" type="button">dashboard</button>
    <span id="kedu-status"></span>`
  if (flow) flow.insertBefore(bar, flow.firstChild)
  else host.insertBefore(bar, player?.nextSibling ?? null)
  const make = /** @type {HTMLElement} */ (bar.querySelector('#kedu-make'))
  const point = /** @type {HTMLElement} */ (bar.querySelector('#kedu-point'))
  const dash = /** @type {HTMLElement} */ (bar.querySelector('#kedu-open'))
  make.addEventListener('click', () => { void mint(null) })
  point.addEventListener('click', startPointing)
  // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
  dash.addEventListener('click', async () => {
    const details = await askPage('details')
    void send({ kind: 'open', path: `/?v=${details?.video || ''}` })
  })
}

function reset() {
  cues = null
  cuesFor = ''
  document.querySelector('#kedu-bar')?.remove()
  setTimeout(() => { mountBar(); void announce() }, 1200)
}

// The popup and the side panel are separate documents with no access to this page, so they ask
// the content script for lecture state and drive the player through it.
chrome.runtime.onMessage.addListener((raw, _sender, respond) => {
  /** @type {PanelMessage | null} */
  const msg = raw
  if (msg?.kind === 'invoke') {
    if (msg.act === 'point') startPointing()
    else void mint(null)
    respond(true)
    return false
  }
  if (msg?.kind === 'theater') {
    theaterize(msg.mode)
    respond(true)
    return false
  }
  if (msg?.kind === 'seek') {
    void askPage('seek', { time: msg.time })
    videoEl()?.play?.().catch(() => {})
    respond(true)
    return false
  }
  if (msg?.kind === 'state') {
    void askPage('details').then((d) => respond({
      video: d?.video || '',
      title: d?.title || '',
      channel: d?.author || '',
      duration: d?.duration || 0,
      time: videoEl()?.currentTime || 0,
    }))
    return true
  }
  return false
})

// Keep the panel pointed at whatever lecture is open, not just the last one a widget came from.
let announced = ''
async function announce() {
  const details = await askPage('details')
  if (!details?.video || details.video === announced) return
  announced = details.video
  chrome.runtime.sendMessage({ kind: 'lecture', video: details.video }).catch(() => {})
}

// YouTube mutates the document constantly, so coalesce into one check per frame.
let queued = false
function scheduleMount() {
  if (queued) return
  queued = true
  requestAnimationFrame(() => {
    queued = false
    mountBar()
  })
}

window.addEventListener('yt-navigate-finish', reset)
new MutationObserver(scheduleMount).observe(document.body || document.documentElement, {
  childList: true,
  subtree: true,
})
mountBar()
setTimeout(() => { void announce() }, 1500)
