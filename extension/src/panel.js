// @ts-check
// tsc checks the extension's classic scripts in one global scope, and popup.js already owns
// these names — so everything here that shares one is prefixed.
const { MODES, OWN: PANEL_OWN, SOURCES: PANEL_SOURCES, CREDIT_FULL: PANEL_CREDIT_FULL,
        trim: PANEL_trim, read, write, info,
        engines: enginesCall, billing: billingCall, addressFor: PANEL_addressFor,
        enginesFor: PANEL_enginesFor, EMPTY_HINT,
        ownBase: PANEL_ownBaseOf, apiFor: PANEL_apiFor, siwcStatus: PANEL_siwcStatus,
        modeOf: PANEL_modeOf } = window.KeduConfig
/**
 * @typedef {KeduAddress & { ownApi?: string, ownApp?: string }} PanelConfig
 * @typedef {KeduWidgetSpec & { user_made?: boolean }} PanelMoment
 * @typedef {KeduEngine & { model_labels?: Record<string, string> }} PanelEngine
 * @typedef {{ providers?: { id: string, label: string }[], held?: string[] }} PanelKeys
 * @typedef {{ have?: boolean, cues?: number, error?: string }} PanelTranscriptHeld
 */
/** @type {(sel: string) => HTMLElement} */
const PANEL_$ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel))
/** @type {(sel: string) => HTMLInputElement} */
const PANEL_input = (sel) => /** @type {HTMLInputElement} */ (PANEL_$(sel))
/** @type {(sel: string) => HTMLSelectElement} */
const PANEL_select = (sel) => /** @type {HTMLSelectElement} */ (PANEL_$(sel))
/** @type {(sel: string) => HTMLButtonElement} */
const PANEL_button = (sel) => /** @type {HTMLButtonElement} */ (PANEL_$(sel))
const ARC = 157
const BUCKET = 60 // a minute of lecture counts as covered if any moment lands in it

/** @type {PanelConfig} */
let cfg = { ...MODES.cloud }
/** @type {KeduLectureState} */
let state = { video: '', title: '', channel: '', time: 0, duration: 0 }
/** @type {PanelMoment[]} */
let concepts = []
let engineModel = ''
/** @type {KeduWidgetSpec | null} */
let shownSpec = null

/** @param {number} s */
const clock = (s) => {
  const t = Math.max(0, Math.round(s))
  const m = Math.floor(t / 60)
  return `${m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : m}:${String(t % 60).padStart(2, '0')}`
}

/** @returns {Promise<number | undefined>} */
async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  return tab?.id
}

// The panel has no page of its own to read, so everything about the lecture comes back through
// the content script. The front tab answers first; when the front tab is not ours (the learner
// browsing something else, or an extension page instead of the panel), say the worker where the
// lecture last announced itself. lastTabId rides along to the worker so layout is restored on
// the tab that actually saw the panel, not wherever focus wandered.
/** @type {number | null} */
let lastTabId = null
/**
 * @overload
 * @param {{ kind: 'state' }} message
 * @returns {Promise<KeduLectureState | null>}
 */
/**
 * @overload
 * @param {Exclude<KeduContentMessage, { kind: 'state' }>} message
 * @returns {Promise<boolean | null>}
 */
/**
 * @param {KeduContentMessage} message
 * @returns {Promise<unknown>}
 */
async function tab(message) {
  const front = await activeTab()
  if (front !== undefined) {
    const reply = await chrome.tabs.sendMessage(front, message).catch(() => null)
    lastTabId = front
    if (reply !== null) {
      // Only a tab that verifiably answered is safe to hand theater back to later.
      chrome.storage.session.set({ panelTab: front }).catch(() => {})
      return reply
    }
  }
  /** @type {Partial<KeduWhereReply> | null} */
  const where = await chrome.runtime.sendMessage({ kind: 'where' }).catch(() => null)
  if (typeof where?.tabId !== 'number') return null
  lastTabId = where.tabId
  const fallback = await chrome.tabs.sendMessage(lastTabId, message).catch(() => null)
  if (fallback !== null) chrome.storage.session.set({ panelTab: lastTabId }).catch(() => {})
  return fallback
}

/**
 * @template T
 * @param {string} url
 * @param {RequestInit} [init]
 * @returns {Promise<T | null>}
 */
const json = (url, init) => fetch(url, init).then(r => (r.ok ? r.json() : null)).catch(() => null)

/** @returns {Promise<Record<string, string>>} */
async function authHeaders() {
  /** @type {Pick<KeduStorage, 'token'>} */
  const stored = await chrome.storage.local.get(['token'])
  const { token } = stored
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/** @param {{ source: string, engine: string, model: string }} body */
function savePrefs(body) {
  void authHeaders().then(headers => fetch(PANEL_ownBase() + '/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
  })).catch(() => {})
}

// Capturing reads the player element, which only exists where the content script runs. On any
// other tab the two frame actions cannot work, so say so rather than failing silently.
// The worker answers {ok, result}: `ok` is the bus saying the handler ran, not the handler
// saying it succeeded. Reading the envelope turns a failure into a silent success.
/**
 * @overload
 * @param {{ kind: 'reachable' }} message
 * @returns {Promise<Partial<KeduReachableReply> & { ok?: boolean, error?: string }>}
 */
/**
 * @overload
 * @param {{ kind: 'dashboard', source?: string }} message
 * @returns {Promise<Partial<KeduDashboardReply> & { ok?: boolean, error?: string }>}
 */
/**
 * @param {KeduWorkerMessage} message
 * @returns {Promise<unknown>}
 */
async function askWorker(message) {
  const reply = await chrome.runtime.sendMessage(message).catch(() => null)
  if (!reply?.ok) return { ok: false, error: reply?.error || 'the extension worker did not answer' }
  return reply.result
}

// Two different problems used to read the same way. A tab that is on YouTube but whose content
// script went away — which is what reloading the extension does to every open tab — is not the
// same as a tab that was never YouTube, and telling someone to open YouTube while they are
// looking at YouTube is worse than saying nothing.
/**
 * @param {boolean} ok
 * @param {boolean} [onYouTube]
 */
function setReachable(ok, onYouTube = false) {
  PANEL_$('#notice').hidden = ok
  for (const b of document.querySelectorAll('.act[data-act]')) if (b instanceof HTMLButtonElement) b.disabled = !ok
  if (ok) return
  PANEL_$('#noticeTitle').textContent = onYouTube ? 'This tab needs a reload.' : 'Not on a YouTube tab.'
  PANEL_$('#noticeBody').textContent = onYouTube
    ? 'The extension was updated after this tab was opened, so its player hook is gone.'
    : 'Capturing a frame reads the player directly, so the lecture has to be open on YouTube.'
  PANEL_$('#reloadTab').hidden = !onYouTube
  PANEL_$('#toYouTube').hidden = onYouTube
  PANEL_button('#toYouTube').disabled = !state.video
}

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
PANEL_$('#reloadTab').addEventListener('click', async () => {
  const id = await activeTab()
  if (id !== undefined) await chrome.tabs.reload(id)
  setTimeout(() => { void loadLecture() }, 1500)
})

/**
 * @param {unknown} value
 * @returns {value is PanelMoment}
 */
const isMoment = (value) => typeof value === 'object' && value !== null && 'widget' in value

async function loadLecture() {
  let live = await tab({ kind: 'state' })
  let onYouTube = false
  if (!live) {
    // The worker can see the tab's URL and re-inject, which the panel cannot do for itself.
    const probe = await askWorker({ kind: 'reachable' })
    onYouTube = Boolean(probe?.onYouTube)
    if (onYouTube) live = await tab({ kind: 'state' })
  }
  if (live?.video) state = { ...state, ...live }
  setReachable(Boolean(live), onYouTube)
  if (!state.video) return

  /** @type {HTMLImageElement} */ (PANEL_$('#thumb')).src = `https://i.ytimg.com/vi/${state.video}/mqdefault.jpg`
  PANEL_$('#title').textContent = state.title || `Lecture ${state.video}`
  PANEL_$('#channel').textContent = state.channel || ''

  const [pipeline, saved] = await Promise.all([
    json(`${cfg.app}/${state.video}/concepts.json`),
    json(`${cfg.api}/api/saved-widgets?video=${encodeURIComponent(state.video)}`),
  ])
  const mine = Array.isArray(saved) ? saved : []
  concepts = [...(Array.isArray(pipeline) ? pipeline : []), ...mine]
    .filter(isMoment)
    .filter(c => c.widget && c.widget !== 'none')
    .sort((a, b) => (a.time || 0) - (b.time || 0))

  const kinds = new Set(concepts.map(c => c.widget))
  PANEL_$('#tMoments').textContent = String(concepts.length)
  PANEL_$('#tKinds').textContent = String(kinds.size)
  PANEL_$('#tMine').textContent = String(mine.length)
  PANEL_$('#momentCount').textContent = String(concepts.length || '')

  const span = state.duration || (concepts.length ? (concepts[concepts.length - 1].time || 0) + BUCKET : 0)
  const covered = new Set(concepts.map(c => Math.floor((c.time || 0) / BUCKET))).size
  const pct = span ? Math.min(100, Math.round((covered / Math.ceil(span / BUCKET)) * 100)) : 0
  PANEL_$('#coverage').textContent = concepts.length ? `${pct}%` : '—'
  PANEL_$('#arc').style.strokeDashoffset = String(ARC - (ARC * pct) / 100)
  PANEL_$('#gnote').textContent = concepts.length
    ? `${covered} of ${Math.ceil(span / BUCKET)} minutes have a live moment`
    : 'nothing processed yet — make the first widget'

  renderMoments()
}

function renderMoments() {
  const box = PANEL_$('#moments')
  box.textContent = ''
  if (!concepts.length) {
    box.innerHTML = '<div class="empty"><p>No moments yet. Make a widget and it lands here.</p></div>'
    return
  }
  for (const c of concepts) {
    const b = document.createElement('button')
    b.className = 'moment'
    b.innerHTML = `<span class="stamp">${clock(c.time || 0)}</span>
      <span class="mt truncate"></span><span class="mk"></span>`
    const title = /** @type {HTMLElement} */ (b.querySelector('.mt'))
    const kind = /** @type {HTMLElement} */ (b.querySelector('.mk'))
    title.textContent = c.title || c.widget || ''
    kind.textContent = c.user_made ? `${c.widget} · yours` : c.widget || ''
    // Seeking needs the player; with no YouTube tab to seek, open the video page at that moment.
    // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
    b.addEventListener('click', async () => {
      if (!(await tab({ kind: 'seek', time: c.time || 0 }))) void openDashboard('video', c)
    })
    box.appendChild(b)
  }
}


// Answers come back as plain text with "- " list items on their own lines. textContent would
// collapse those into one run-on paragraph, and innerHTML would hand the model a way to put
// markup on the page — so the lines are built as elements.
/**
 * @param {HTMLElement} slot
 * @param {unknown} text
 */
function renderAnswer(slot, text) {
  slot.textContent = ''
  slot.classList.remove('mut')
  const lines = String(text).split(/\r?\n/).map(l => l.trim()).filter(Boolean)
  const items = lines.filter(l => /^[-•*]\s+/.test(l))
  if (items.length >= 2 && items.length === lines.length) {
    const ul = document.createElement('ul')
    ul.className = 'answer-list'
    for (const line of items) {
      const li = document.createElement('li')
      li.textContent = line.replace(/^[-•*]\s+/, '')
      ul.appendChild(li)
    }
    slot.appendChild(ul)
    return
  }
  for (const line of lines) {
    const row = document.createElement('p')
    row.className = /^[-•*]\s+/.test(line) ? 'answer-item' : 'answer-line'
    row.textContent = line.replace(/^[-•*]\s+/, '')
    slot.appendChild(row)
  }
}

/**
 * @param {string} question
 * @returns {HTMLElement}
 */
function turn(question) {
  const el = document.createElement('div')
  el.className = 'turn'
  el.innerHTML = '<div class="q"></div><div class="a mut">thinking…</div>'
  const q = /** @type {HTMLElement} */ (el.querySelector('.q'))
  q.textContent = question
  const thread = PANEL_$('#thread')
  thread.querySelector('.empty')?.remove()
  thread.appendChild(el)
  thread.scrollTop = thread.scrollHeight
  return /** @type {HTMLElement} */ (el.querySelector('.a'))
}


// What the assistant can actually see: which moment it is on, and whether this lecture's
// transcript is held. Without one it has nothing to ground an answer in, so say so and offer
// to fetch it rather than answering from nothing.
let haveTranscript = false

async function paintContext() {
  const state_ = await tab({ kind: 'state' })
  if (state_?.video) state = { ...state, ...state_ }
  const at = clock(state.time || 0)
  if (!state.video) {
    PANEL_$('#ctxState').textContent = 'no lecture in front'
    PANEL_$('#pullCtx').hidden = true
    return
  }
  /** @type {PanelTranscriptHeld | null} */
  const held = await json(`${cfg.api}/api/transcript/have?video=${encodeURIComponent(state.video)}`)
  haveTranscript = Boolean(held?.have)
  PANEL_$('#pullCtx').hidden = haveTranscript
  PANEL_$('#ctxState').textContent = haveTranscript
    ? `at ${at} · transcript ready (${held?.cues} lines)`
    : `at ${at} · no transcript yet — answers will be guesswork`
  PANEL_$('#ctxState').className = haveTranscript ? 'mut' : 'warn'
}

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
PANEL_$('#pullCtx').addEventListener('click', async () => {
  PANEL_button('#pullCtx').disabled = true
  PANEL_$('#ctxState').textContent = 'fetching the transcript…'
  PANEL_$('#ctxState').className = 'mut'
  // Read the body on a 404 too: it says why (no captions, a refused grabber key), and a bare
  // repaint back to "no transcript yet" made the button look like it did nothing.
  /** @type {PanelTranscriptHeld | null} */
  const res = await fetch(`${cfg.api}/api/transcript?video=${encodeURIComponent(state.video)}`)
    .then(r => r.json()).catch(() => null)
  PANEL_button('#pullCtx').disabled = false
  await paintContext()
  if (!haveTranscript) {
    PANEL_$('#ctxState').textContent = res?.error || 'the 8kEdu API is unreachable'
    PANEL_$('#ctxState').className = 'warn'
  }
})

/** @param {string} question */
async function ask(question) {
  const slot = turn(question)
  const live = await tab({ kind: 'state' })
  if (live?.video) state = { ...state, ...live }
  void paintContext()
  /** @type {KeduWidgetSpec | null} */
  const spec = await json(`${cfg.api}/api/widget`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // answer: a typed question wants prose from the transcript. Without it the server read it
    // as a widget request and, with no keyframes, blamed processing instead of the transcript.
    body: JSON.stringify({ video: state.video, time: state.time || 0, ask: question, text: '', answer: true }),
  })
  slot.classList.remove('mut')
  if (!spec) { slot.textContent = 'the 8kEdu API is unreachable'; return }
  if (spec.error) { slot.textContent = spec.error; return }
  if (spec.answer) { renderAnswer(slot, spec.answer); return }

  slot.textContent = `${spec.title || spec.widget} — `
  const stamp = document.createElement('button')
  stamp.className = 'stamp'
  stamp.textContent = clock(spec.time || state.time || 0)
  stamp.addEventListener('click', () => { void tab({ kind: 'seek', time: spec.time || 0 }) })
  slot.appendChild(stamp)
  await chrome.storage.local.set({ spec, video: state.video })
  void loadLecture()
}

/** @param {KeduWidgetSpec} spec */
const encode = (spec) => btoa(unescape(encodeURIComponent(JSON.stringify(spec))))

// The preview frame only ever points at the dashboard, so cfg.app (a setting, and a worker's
// answer) is parsed and scheme-checked rather than pasted in: a stored `javascript:` or `data:`
// address would otherwise run as the extension's own origin.
/**
 * @param {string} base
 * @param {KeduWidgetSpec} spec
 * @returns {string}
 */
function embedSrc(base, spec) {
  let url
  try { url = new URL(base) } catch { return '' }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return ''
  const path = url.pathname.replace(/\/+$/, '')
  return `${url.protocol}//${url.host}${path}/?view=embed#s=${encode(spec)}`
}

// Firing a mint from the panel used to leave the learner watching nothing: the progress text
// lives in the in-page bar, and the result had nowhere to land here.
/**
 * @param {string} label
 * @param {{ keepShot?: boolean }} [opts]
 */
function showBusy(label, { keepShot = false } = {}) {
  PANEL_$('#result').hidden = false
  PANEL_$('#rBusy').hidden = false
  PANEL_$('#rBusyText').textContent = label
  PANEL_$('#rFrame').hidden = true
  PANEL_$('#rKind').textContent = 'working'
  PANEL_$('#rTitle').textContent = ''
  PANEL_$('#rWhy').textContent = ''
  PANEL_$('#rOpen').hidden = true
  if (!keepShot) PANEL_$('#rShot').hidden = true
}

// The attached frame is the one thing that tells a learner whether the model is even looking at
// what they meant — so show the exact pixels, not a spinner alone.
/**
 * @param {string} dataUrl
 * @param {boolean | undefined} isRegion
 * @param {string} model
 */
function showAttachment(dataUrl, isRegion, model) {
  if (!dataUrl) return
  showBusy(`reading it with ${model || 'the model'}…`, { keepShot: true })
  PANEL_$('#rShot').hidden = false
  const shot = /** @type {HTMLImageElement} */ (PANEL_$('#rShotImg'))
  shot.src = dataUrl
  PANEL_$('#rShotCap').textContent = isRegion ? 'attached · the region you drew' : 'attached · this frame'
}

/** @param {string} message */
function showFailure(message) {
  PANEL_$('#result').hidden = false
  PANEL_$('#rBusy').hidden = true
  PANEL_$('#rFrame').hidden = true
  PANEL_$('#rOpen').hidden = true
  PANEL_$('#rKind').textContent = 'failed'
  PANEL_$('#rKind').className = 'chip bad'
  PANEL_$('#rTitle').textContent = 'Could not make a widget'
  PANEL_$('#rWhy').textContent = message
}

/** @param {KeduWidgetSpec | null} spec */
function showSpec(spec) {
  if (!spec) return
  shownSpec = spec
  PANEL_$('#result').hidden = false
  PANEL_$('#rBusy').hidden = true
  PANEL_$('#rShot').hidden = true
  PANEL_$('#rOpen').hidden = false
  PANEL_$('#rKind').className = 'chip good'
  PANEL_$('#rKind').textContent = spec.widget || 'answer'
  PANEL_$('#rTitle').textContent = spec.title || (spec.widget ? spec.widget : 'Answer')
  PANEL_$('#rWhy').textContent = String(spec.explanation || spec.answer || '')
  const frame = /** @type {HTMLIFrameElement} */ (PANEL_$('#rFrame'))
  const src = spec.widget ? embedSrc(cfg.app, spec) : ''
  if (src) {
    frame.hidden = false
    frame.src = src
  } else {
    frame.hidden = true
    frame.removeAttribute('src')
  }
}

// Where the dashboard is right now, asked of the worker rather than read from cfg: the dev
// server may have stopped, or the branch changed, since this panel opened — and when nothing
// is serving locally the answer is the hosted site, not a dead port.
const appBase = async () => (await askWorker({ kind: 'dashboard', source: PANEL_source }))?.url || cfg.app

// Opening the video page from a result should land on the frame the widget was made from, with that
// widget already selected — otherwise the learner arrives at the top of a two-hour lecture.
/**
 * @param {string} where
 * @param {KeduWidgetSpec | null} spec
 */
async function openDashboard(where, spec) {
  const base = await appBase()
  if (where === 'study') {
    void chrome.tabs.create({ url: `${base}/?view=study&v=${state.video}` })
    return
  }
  // A spec's own timestamp beats the live playhead: off a YouTube tab there is no playhead at
  // all, and the moment the learner cares about is the one the widget was made from.
  const at = Math.floor(Number(spec?.time) || state.time || 0)
  const query = `/?v=${state.video}${at > 0 ? `&t=${at}` : ''}`
  const hash = spec?.widget ? `#s=${encode(spec)}` : ''
  void chrome.tabs.create({ url: base + query + hash })
}

/** @param {string} name */
function showTab(name) {
  if (name === 'assistant') setTimeout(() => { void paintContext() }, 0)
  for (const x of document.querySelectorAll('#tabs button')) if (x instanceof HTMLElement) x.classList.toggle('on', x.dataset.tab === name)
  for (const p of document.querySelectorAll('.pane')) if (p instanceof HTMLElement) p.hidden = p.id !== `pane-${name}`
}

PANEL_$('#tabs').addEventListener('click', (e) => {
  const b = e.target instanceof Element ? e.target.closest('button[data-tab]') : null
  if (b instanceof HTMLElement && b.dataset.tab) showTab(b.dataset.tab)
})
PANEL_$('#gear').addEventListener('click', () => showTab('settings'))

document.addEventListener('click', (e) => {
  const target = /** @type {Element} */ (e.target)
  const act = target.closest('[data-act]')
  if (act instanceof HTMLElement) {
    showBusy(act.dataset.act === 'point' ? 'drag a box on the video…' : 'reading this frame…')
    void tab({ kind: 'invoke', act: act.dataset.act })
    return
  }
  const link = target.closest('[data-link]')
  if (link instanceof HTMLElement) {
    void appBase().then((base) => chrome.tabs.create({ url: base + (link.dataset.link || '') }))
    return
  }
  const open = target.closest('[data-open]')
  if (open instanceof HTMLElement) void openDashboard(open.dataset.open || '', shownSpec)
})

PANEL_$('#rClose').addEventListener('click', () => { PANEL_$('#result').hidden = true })
PANEL_$('#rOpen').addEventListener('click', () => { void openDashboard('video', shownSpec) })

PANEL_$('#toYouTube').addEventListener('click', () => {
  if (state.video) void chrome.tabs.create({ url: `https://www.youtube.com/watch?v=${state.video}` })
})

PANEL_$('#ask').addEventListener('submit', (e) => {
  e.preventDefault()
  const q = PANEL_input('#q').value.trim()
  if (!q) return
  PANEL_input('#q').value = ''
  void ask(q)
})

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
chrome.storage.onChanged.addListener(async (changes) => {
  if (changes.stage?.newValue === 'capturing') showBusy('capturing the frame…')
  if (changes.capture?.newValue) {
    /** @type {Pick<KeduStorage, 'captureRegion'>} */
    const stored = await chrome.storage.local.get(['captureRegion'])
    const { captureRegion } = stored
    showAttachment(String(changes.capture.newValue), captureRegion, engineModel)
  }
  if (changes.specError?.newValue) showFailure(String(changes.specError.newValue))
  else if (changes.spec?.newValue) showSpec(/** @type {KeduWidgetSpec} */ (changes.spec.newValue))
  // A new lecture taking over storage is a new tab announcing itself; hand THAT page the wide
  // layout, keeping the panel the single sender of theater.
  if (changes.video?.newValue && changes.video.newValue !== changes.video.oldValue) void tab({ kind: 'theater' })
  if (changes.spec || changes.video) void loadLecture()
})

// --- settings -------------------------------------------------------------------------------
// Everything the toolbar popup can do lives here too, on the same storage keys through
// KeduConfig: the panel is a first-class surface, not a viewer of the popup's choices.
/** @type {PanelEngine[]} */
let PANEL_catalogue = []
let serverModel = ''

// Where widgets are made, not which server you are pointed at: "local" and "your own" are the
// same machine. The account and credentials always live there — see config.js.
/** @type {KeduSource} */
let PANEL_source = 'local'
const ownAddress = () => ({ api: cfg.ownApi || PANEL_OWN.api, app: cfg.ownApp || PANEL_OWN.app })
const PANEL_ownBase = () => PANEL_ownBaseOf(ownAddress())

function paintMode() {
  for (const b of document.querySelectorAll('#sources button')) {
    if (!(b instanceof HTMLElement)) continue
    b.classList.toggle('on', b.dataset.source === PANEL_source)
  }
}

/** @param {boolean} online */
function paintEngineChip(online) {
  const shown = engineModel || (PANEL_source === 'local' ? serverModel : '') || 'ready'
  PANEL_$('#engineChip').textContent = online ? String(shown).replace(/^.*\//, '').slice(0, 20) : 'offline'
  PANEL_$('#engineChip').classList.toggle('good', online)
  PANEL_$('#engineChip').classList.toggle('bad', !online)
}

/** @param {Partial<KeduStorage>} s */
async function PANEL_paintAccount(s) {
  if (!s.token) return
  const who = s.handle ? s.handle.slice(0, 18) : 'your account'
  PANEL_$('#who').textContent = who
  PANEL_$('#whoSub').textContent = 'widgets save to your dashboard'
  PANEL_$('#avatar').textContent = who[0].toUpperCase()
  // Credits only mean anything on the metered cloud path; a self-hosted endpoint is unmetered
  // and a missing billing service is not an error worth showing.
  const { data } = await billingCall(s.api || cfg.api, s.token)
  if (typeof data?.credits !== 'number') return
  PANEL_$('#credits').hidden = false
  PANEL_$('#creditCount').textContent = `${data.credits} left`
  PANEL_$('#meterFill').style.width = `${Math.max(2, Math.min(100, (data.credits / PANEL_CREDIT_FULL) * 100))}%`
}

async function checkServer() {
  const status = PANEL_$('#status')
  status.textContent = 'checking…'
  status.className = 'mono faint'
  const { ok, status: code, data, error } = await info(cfg.api)
  if (!ok || !data) {
    status.textContent = `unreachable — ${error || `HTTP ${code}`}`
    status.className = 'mono bad'
    return paintEngineChip(false)
  }
  serverModel = data.model || ''
  // data.model is the backend this server runs on. Under "your own" or 8kEdu the engine is
  // something else entirely, so naming it here reads as if that source were running it.
  status.textContent = PANEL_source === 'local'
    ? String(data.model).replace(/^.*\//, '').slice(0, 28)
    : 'reachable'
  status.className = 'mono good'
  status.title = `${data.backend} · ${data.model}`
  paintEngineChip(true)
}

// Which engine answers is a per-request choice the server routes; the panel only ever sends an
// id from this list, never a url.
async function PANEL_loadEngines() {
  PANEL_$('#byoRow').hidden = PANEL_source !== 'cloud'
  if (PANEL_source === 'cloud') void PANEL_keysRefresh()
  const engine = PANEL_select('#engine')
  const model = PANEL_select('#model')
  const saved = await read()
  engine.innerHTML = '<option value="">loading…</option>'
  const { data } = await enginesCall(PANEL_apiFor(PANEL_source, ownAddress()), { headers: await authHeaders() })
  PANEL_catalogue = PANEL_enginesFor(PANEL_source, data?.engines || [])
  const selectable = PANEL_catalogue.filter(x => !x.needs_sign_in)
  // An older server has no /api/engines, so it can only answer with whatever it was started
  // on. Say that plainly rather than leaving an empty box that reads as broken.
  if (!selectable.length) {
    engine.innerHTML = `<option value="">${PANEL_source === 'local' ? 'server default (no picker)' : 'nothing connected'}</option>`
    engine.disabled = true
    // serverModel belongs to the local backend; showing it under "your own" or 8kEdu reads as
    // if that source were running it.
    model.innerHTML = `<option value="">${PANEL_source === 'local' ? (serverModel || 'unknown') : '—'}</option>`
    model.disabled = true
    PANEL_$('#engineNote').textContent = EMPTY_HINT[PANEL_source] || 'This server answers on one fixed model.'
    PANEL_$('#useLocal').hidden = PANEL_source !== 'kedu'
    void PANEL_paintSignIn()
    return
  }
  PANEL_$('#useLocal').hidden = true
  engine.disabled = false
  engine.innerHTML = ''
  for (const e of selectable) {
    const o = document.createElement('option')
    o.value = e.id
    // A gate the learner only discovers after a failed generation is a gate in the wrong place.
    const tags = [!e.available && 'offline', e.auth && !saved.token && 'sign-in required'].filter(Boolean)
    o.textContent = String(e.label) + (tags.length ? ` · ${tags.join(' · ')}` : '')
    o.disabled = !e.available
    engine.appendChild(o)
  }
  engine.value = selectable.some(x => x.id === saved.engine) ? saved.engine || '' : selectable[0].id
  PANEL_fillModels(saved.model)
  void PANEL_publishIfUnset()
  void PANEL_paintSignIn()
}

// The ChatGPT plan is discoverable before it exists: the server marks its engine entry
// needs_sign_in, and the explanation replaces the button when this server cannot offer it.
// Sign-in runs in the worker because opening the auth tab must not outlive this surface.
async function PANEL_paintSignIn() {
  const btn = PANEL_button('#siwcBtn')
  const note = PANEL_$('#siwcNote')
  const { ok, data } = await PANEL_siwcStatus(PANEL_ownBase())
  const local = PANEL_modeOf(PANEL_ownBase()) === 'local'
  note.className = 'faint'
  if (!ok) {
    btn.hidden = true
    note.textContent = local ? 'Could not reach your local 8kEdu server.' : 'Could not reach the 8kEdu server.'
    return
  }
  if (data?.enabled === false) {
    btn.hidden = true
    // The loopback redirect and the plan's tokens only ever live on the learner's machine; the
    // hosted server needs OpenAI's approval before it can offer this at all.
    note.textContent = local
      ? 'ChatGPT plan needs KEDU_SIWC=1 on your local server.'
      : 'ChatGPT sign-in only works with the local 8kEdu server.'
    return
  }
  const on = Boolean(data?.signed_in)
  btn.hidden = false
  btn.textContent = on ? 'ChatGPT connected — sign out' : 'Sign in with ChatGPT'
  btn.classList.toggle('on', on)
  note.textContent = on
    ? (data?.email || 'billed to your own account')
    : (data?.pending ? 'waiting for the ChatGPT tab…' : 'Billed to your ChatGPT plan.')
}

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
PANEL_button('#siwcBtn').addEventListener('click', async () => {
  const btn = PANEL_button('#siwcBtn')
  const note = PANEL_$('#siwcNote')
  if (btn.classList.contains('on')) {
    await fetch(PANEL_ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
    await PANEL_paintSignIn()
    void PANEL_loadEngines()
    return
  }
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  const reply = await chrome.runtime
    .sendMessage({ kind: 'siwcSignIn', returnTabId: tab?.id }).catch(() => null)
  const started = reply?.ok ? reply.result : null
  if (!started?.ok) {
    note.textContent = started?.error || reply?.error || 'could not start the sign-in'
    note.className = 'warnText'
    return
  }
  note.textContent = 'continue in the ChatGPT tab…'
  note.className = 'faint'
})

// The worker adopts the session when the loopback tab arrives, which is the only signal this
// surface gets that the picker now has a ChatGPT engine to offer.
// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local' || !changes.token?.newValue) return
  await PANEL_paintSignIn()
  void PANEL_loadEngines()
})

// The shared store is what the dashboard reads, and it forgets on a server restart while this
// surface still remembers. Publishing only when it is empty restores the choice after a restart
// and can never replace one somebody just made.
async function PANEL_publishIfUnset() {
  try {
    const shared = /** @type {{ source?: string }} */ (
      await (await fetch(PANEL_ownBase() + '/api/prefs', { headers: await authHeaders() })).json())
    if (shared.source) return
  } catch { return /* an older server has no shared prefs */ }
  const engine = PANEL_select('#engine').value
  if (!engine) return
  savePrefs({ source: PANEL_source, engine, model: PANEL_select('#model').value })
}

// `persist` is false while painting what was already chosen: boot echoing the stored choice
// back at the server is pointless, and two fire-and-forget POSTs in flight can arrive in
// either order — the boot one landing last would overwrite the choice just made.
/**
 * @param {string | undefined} preferred
 * @param {boolean} [persist]
 */
function PANEL_fillModels(preferred, persist = false) {
  const e = PANEL_catalogue.find(x => x.id === PANEL_select('#engine').value)
  const model = PANEL_select('#model')
  model.innerHTML = ''
  const list = e?.models || []
  if (!list.length) {
    model.innerHTML = `<option value="">${e?.model || 'server default'}</option>`
    model.disabled = true
  } else {
    model.disabled = false
    const labels = e?.model_labels || {}
    for (const id of list) {
      const o = document.createElement('option')
      o.value = id
      // A one-model-at-a-time router marks the resident one; everything else 409s on a swap.
      o.textContent = labels[id] || id
      model.appendChild(o)
    }
    const current = e?.model || ''
    model.value = preferred && list.includes(preferred) ? preferred : (current && list.includes(current) ? current : list[0])
  }
  const bits = []
  if (e?.auth) bits.push('needs sign-in — the server default does not')
  if (e?.metered) bits.push('spends credits per generation')
  if (e?.id === 'openrouter') bits.push('only models that accept images are listed')
  PANEL_$('#engineNote').textContent = bits.join(' · ')
  PANEL_$('#engineNote').className = e?.auth ? 'warnText' : 'faint'
  void write({ engine: PANEL_select('#engine').value, model: model.value })
  // Storage keeps the extension's own surfaces in step; the server is what the dashboard
  // reads, so a choice made here has to reach it too or the two disagree.
  if (persist) {
    savePrefs({ source: PANEL_source, engine: PANEL_select('#engine').value, model: model.value })
  }
  engineModel = (model.value || e?.model || serverModel || '').replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
}

async function saveEndpoints() {
  cfg = { ...cfg, api: PANEL_trim(PANEL_input('#api').value), app: PANEL_trim(PANEL_input('#app').value) }
  await write({ api: cfg.api, app: cfg.app })
  paintMode()
  await checkServer()
  await PANEL_loadEngines()
  void loadLecture()
}

async function PANEL_paintPanelState() {
  /** @type {KeduPanelStateReply | null} */
  const reply = await chrome.runtime.sendMessage({ kind: 'panel-state' }).catch(() => null)
  if (!reply?.at) return PANEL_$('#panelState').textContent = 'panel: none — the worker has seen no panel'
  const age = Math.round((reply.now - reply.at) / 1000)
  PANEL_$('#panelState').textContent = age < 35 ? `panel: live, beat ${age}s ago` : `panel: silent ${age}s`
}

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
PANEL_$('#useLocal').addEventListener('click', async () => {
  PANEL_input('#api').value = MODES.local.api
  PANEL_input('#app').value = MODES.local.app
  await saveEndpoints()
})
for (const b of document.querySelectorAll('#sources button')) {
  if (!(b instanceof HTMLElement)) continue
  // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
  b.addEventListener('click', async () => {
    PANEL_source = /** @type {KeduSource} */ (b.dataset.source)
    const preset = PANEL_addressFor(PANEL_source, ownAddress())
    PANEL_input('#api').value = preset.api
    PANEL_input('#app').value = preset.app
    await write({ source: PANEL_source })
    await saveEndpoints()
    // The dashboard reads the same choice from the server, so the two never disagree.
    savePrefs({ source: PANEL_source, engine: PANEL_select('#engine').value, model: PANEL_select('#model').value })
  })
}

// Keys are held by the local server, whatever source is selected — same contract as the popup.
async function PANEL_keysRefresh() {
  const select = PANEL_select('#keyProvider')
  try {
    /** @type {PanelKeys | null} */
    const held = await json(`${PANEL_ownBase()}/api/keys`, { headers: await authHeaders() })
    if (!select.options.length) {
      for (const provider of held?.providers || []) {
        const o = document.createElement('option')
        o.value = provider.id
        o.textContent = provider.label
        select.appendChild(o)
      }
    }
    const names = held?.held || []
    PANEL_$('#keyBtn').classList.toggle('on', names.length > 0)
    PANEL_$('#keyHint').textContent = names.length
      ? `${names.join(', ')} connected`
      : 'OpenAI, Anthropic, Gemini, OpenRouter'
    PANEL_$('#keyAction').textContent = names.length ? 'change' : 'add'
  } catch { /* an older server has no key store */ }
}

PANEL_$('#keyBtn').addEventListener('click', () => { PANEL_$('#keyForm').hidden = !PANEL_$('#keyForm').hidden })
PANEL_$('#keyCancel').addEventListener('click', () => { PANEL_$('#keyForm').hidden = true; PANEL_input('#keyValue').value = '' })

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
PANEL_$('#keySave').addEventListener('click', async () => {
  const body = { provider: PANEL_select('#keyProvider').value, key: PANEL_input('#keyValue').value.trim() }
  PANEL_input('#keyValue').value = ''  // never leave a key sitting in the DOM
  const out = await json(`${PANEL_ownBase()}/api/keys`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify(body),
  })
  PANEL_$('#keyNote').textContent = out?.ok ? 'saved' : (out?.error || 'could not save')
  PANEL_$('#keyNote').className = out?.ok ? 'faint' : 'warn'
  if (out?.ok) { PANEL_$('#keyForm').hidden = true; await PANEL_keysRefresh(); void PANEL_loadEngines() }
})

PANEL_$('#engine').addEventListener('change', () => PANEL_fillModels('', true))
PANEL_$('#model').addEventListener('change', () => {
  void write({ model: PANEL_select('#model').value })
  engineModel = PANEL_select('#model').value.replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
  // Same reason as the engine: the dashboard reads this from the server, not from storage.
  savePrefs({ source: PANEL_source, engine: PANEL_select('#engine').value, model: PANEL_select('#model').value })
})
for (const el of [PANEL_$('#api'), PANEL_$('#app')]) el.addEventListener('change', () => { void saveEndpoints() })
// The panel closes itself the same way the popup toggle does: the worker owns the close, so
// one code path has to work from both surfaces.
PANEL_$('#closePanel').addEventListener('click', () => { void chrome.runtime.sendMessage({ kind: 'panel', toggle: true }).catch(() => {}) })

async function boot() {
  const stored = await read()
  /** @type {Pick<KeduStorage, 'video' | 'spec'>} */
  const extra = await chrome.storage.local.get(['video', 'spec'])
  cfg = { ...cfg, ...stored }
  state.video = extra.video || ''
  // Remember the last widget without re-showing it, so Open video still lands on its moment
  // after the panel has been closed and reopened.
  shownSpec = extra.spec || null
  PANEL_input('#panelOnClick').checked = Boolean(stored.panelOnClick)
  PANEL_input('#api').value = cfg.api
  PANEL_input('#app').value = cfg.app
  paintMode()
  void PANEL_paintAccount(stored)
  PANEL_source = PANEL_SOURCES.some(x => x.id === stored.source) && stored.source ? stored.source : 'local'
  // The widget preview builds its iframe src from cfg.app synchronously, so the live address
  // has to be in cfg before anything renders — a stale port shows an empty frame.
  cfg.app = await appBase()
  paintMode()
  await checkServer()
  engineModel = (stored.model || serverModel || '').replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
  await PANEL_loadEngines()
  void paintContext()
  void PANEL_paintPanelState()
  // Theater on open: the watch page keeps comments out of the way while the panel is up. Icon
  // clicks open the panel with no background involvement, so this is the one place every open
  // path passes through.
  void tab({ kind: 'theater' })
  void loadLecture()
}

PANEL_$('#panelOnClick').addEventListener('change', () => {
  void chrome.storage.local.set({ panelOnClick: PANEL_input('#panelOnClick').checked })
})

// Presence is a periodic message rather than a port: it timestamps into session storage on
// the worker side and survives worker restarts with no reconnect choreography. The panel
// reports gone during teardown so the worker can restore the page's layout right away; the
// worker's TTL is the safety net for a teardown nobody observed.
const beat = () => chrome.runtime.sendMessage({ kind: 'panel-present' }).catch(() => {})
void beat()
setInterval(() => { void beat() }, 15000)

// Probe/telemetry: the worker cannot ask Chrome whether this panel is the one on screen.
const reportVisibility = () => {
  void chrome.storage.session
    .set({ panelVisible: document.visibilityState === 'visible', panelVisibleAt: Date.now() })
    .catch(() => {})
}
addEventListener('visibilitychange', reportVisibility)
reportVisibility()
// Handing the layout back is the one option both close paths funnel through: a popup-initiated
// close broadcasts the close command and arrives while this page is fully alive, and a native
// ✕ or icon close has only pagehide. Both end in tab({kind:'theater', mode:'out'}) — the same
// hand the panel used to give the layout, now taking it back; page.js reverts exactly what the
// panel claimed and nothing else.
let leavingTheater = false
function leaveTheater() {
  if (leavingTheater) return
  leavingTheater = true
  const done = () => { leavingTheater = false }
  /** @type {Promise<number | null | undefined>} */
  const target = typeof lastTabId === 'number'
    ? Promise.resolve(lastTabId)
    : chrome.storage.session.get(['panelTab']).then((stored) => /** @type {KeduSessionStorage} */ (stored).panelTab)
  target.then((at) => {
    if (typeof at !== 'number') return done()
    return chrome.tabs.sendMessage(at, { kind: 'theater', mode: 'out' }).catch(() => {})
  }).then(done, done)
}

chrome.runtime.onMessage.addListener((message) => {
  const msg = /** @type {{ cmd?: string, tabId?: number } | null} */ (message)
  if (msg?.cmd !== 'close') return false
  const close = () => {
    // Zero the heartbeat while this page is still fully alive — a teardown message may be
    // dropped, but a storage write made now is not.
    chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
    leaveTheater()
    window.close()
    // window.close() is the documented self-close; also try the API in case a build refuses.
    if (typeof lastTabId === 'number') chrome.sidePanel.close?.({ tabId: lastTabId }).catch(() => {})
  }
  // The close is broadcast to every panel instance. A panel opened as an ordinary tab (the
  // preview harness and tests) is the one being closed; a real side panel is not a tab, and
  // only the instance serving the tab named in the message should go.
  Promise.resolve(chrome.tabs.getCurrent?.()).then((current) => {
    if (!current && typeof msg.tabId === 'number' && typeof lastTabId === 'number' && msg.tabId !== lastTabId) return
    close()
  }).catch(close)
  return false
})
addEventListener('pagehide', () => {
  chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  leaveTheater()
})

void boot()
