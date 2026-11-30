const { MODES, OWN, SOURCES, CREDIT_FULL, trim, modeOf, read, write, info,
        engines: enginesCall, billing: billingCall, addressFor, enginesFor, EMPTY_HINT,
        ownBase: ownBaseOf, siwcStatus, apiFor, appFor } = window.KeduConfig
const $ = (sel) => document.querySelector(sel)
const ARC = 157
const BUCKET = 60 // a minute of lecture counts as covered if any moment lands in it

let cfg = { ...MODES.cloud }
let state = { video: '', title: '', channel: '', time: 0, duration: 0 }
let concepts = []
let engineModel = ''
let shownSpec = null

const clock = (s) => {
  const t = Math.max(0, Math.round(s))
  const m = Math.floor(t / 60)
  return `${m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : m}:${String(t % 60).padStart(2, '0')}`
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  return tab?.id
}

// The panel has no page of its own to read, so everything about the lecture comes back through
// the content script. The front tab answers first; when the front tab is not ours (the learner
// browsing something else, or an extension page instead of the panel), say the worker where the
// lecture last announced itself. lastTabId rides along to the worker so layout is restored on
// the tab that actually saw the panel, not wherever focus wandered.
let lastTabId = null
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
  const where = await chrome.runtime.sendMessage({ kind: 'where' }).catch(() => null)
  if (typeof where?.tabId !== 'number') return null
  lastTabId = where.tabId
  const fallback = await chrome.tabs.sendMessage(lastTabId, message).catch(() => null)
  if (fallback !== null) chrome.storage.session.set({ panelTab: lastTabId }).catch(() => {})
  return fallback
}

const json = (url, init) => fetch(url, init).then(r => (r.ok ? r.json() : null)).catch(() => null)

// Capturing reads the player element, which only exists where the content script runs. On any
// other tab the two frame actions cannot work, so say so rather than failing silently.
// The worker answers {ok, result}: `ok` is the bus saying the handler ran, not the handler
// saying it succeeded. Reading the envelope turns a failure into a silent success.
async function askWorker(message) {
  const reply = await chrome.runtime.sendMessage(message).catch(() => null)
  if (!reply?.ok) return { ok: false, error: reply?.error || 'the extension worker did not answer' }
  return reply.result
}

// Two different problems used to read the same way. A tab that is on YouTube but whose content
// script went away — which is what reloading the extension does to every open tab — is not the
// same as a tab that was never YouTube, and telling someone to open YouTube while they are
// looking at YouTube is worse than saying nothing.
function setReachable(ok, onYouTube = false) {
  $('#notice').hidden = ok
  for (const b of document.querySelectorAll('.act[data-act]')) b.disabled = !ok
  if (ok) return
  $('#noticeTitle').textContent = onYouTube ? 'This tab needs a reload.' : 'Not on a YouTube tab.'
  $('#noticeBody').textContent = onYouTube
    ? 'The extension was updated after this tab was opened, so its player hook is gone.'
    : 'Capturing a frame reads the player directly, so the lecture has to be open on YouTube.'
  $('#reloadTab').hidden = !onYouTube
  $('#toYouTube').hidden = onYouTube
  $('#toYouTube').disabled = !state.video
}

$('#reloadTab').addEventListener('click', async () => {
  const id = await activeTab()
  if (id !== undefined) await chrome.tabs.reload(id)
  setTimeout(loadLecture, 1500)
})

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

  $('#thumb').src = `https://i.ytimg.com/vi/${state.video}/mqdefault.jpg`
  $('#title').textContent = state.title || `Lecture ${state.video}`
  $('#channel').textContent = state.channel || ''

  const [pipeline, saved] = await Promise.all([
    json(`${cfg.app}/${state.video}/concepts.json`),
    json(`${cfg.api}/api/saved-widgets?video=${encodeURIComponent(state.video)}`),
  ])
  const mine = Array.isArray(saved) ? saved : []
  concepts = [...(Array.isArray(pipeline) ? pipeline : []), ...mine]
    .filter(c => c?.widget && c.widget !== 'none')
    .sort((a, b) => (a.time || 0) - (b.time || 0))

  const kinds = new Set(concepts.map(c => c.widget))
  $('#tMoments').textContent = concepts.length
  $('#tKinds').textContent = kinds.size
  $('#tMine').textContent = mine.length
  $('#momentCount').textContent = concepts.length || ''

  const span = state.duration || (concepts.length ? concepts[concepts.length - 1].time + BUCKET : 0)
  const covered = new Set(concepts.map(c => Math.floor((c.time || 0) / BUCKET))).size
  const pct = span ? Math.min(100, Math.round((covered / Math.ceil(span / BUCKET)) * 100)) : 0
  $('#coverage').textContent = concepts.length ? `${pct}%` : '—'
  $('#arc').style.strokeDashoffset = String(ARC - (ARC * pct) / 100)
  $('#gnote').textContent = concepts.length
    ? `${covered} of ${Math.ceil(span / BUCKET)} minutes have a live moment`
    : 'nothing processed yet — make the first widget'

  renderMoments()
}

function renderMoments() {
  const box = $('#moments')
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
    b.querySelector('.mt').textContent = c.title || c.widget
    b.querySelector('.mk').textContent = c.user_made ? `${c.widget} · yours` : c.widget
    // Seeking needs the player; with no YouTube tab to seek, open the lab at that moment.
    b.addEventListener('click', async () => {
      if (!(await tab({ kind: 'seek', time: c.time || 0 }))) openDashboard('lab', c)
    })
    box.appendChild(b)
  }
}


// Answers come back as plain text with "- " list items on their own lines. textContent would
// collapse those into one run-on paragraph, and innerHTML would hand the model a way to put
// markup on the page — so the lines are built as elements.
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

function turn(question) {
  const el = document.createElement('div')
  el.className = 'turn'
  el.innerHTML = '<div class="q"></div><div class="a mut">thinking…</div>'
  el.querySelector('.q').textContent = question
  const thread = $('#thread')
  thread.querySelector('.empty')?.remove()
  thread.appendChild(el)
  thread.scrollTop = thread.scrollHeight
  return el.querySelector('.a')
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
    $('#ctxState').textContent = 'no lecture in front'
    $('#pullCtx').hidden = true
    return
  }
  const held = await json(`${cfg.api}/api/transcript/have?video=${encodeURIComponent(state.video)}`)
  haveTranscript = Boolean(held?.have)
  $('#pullCtx').hidden = haveTranscript
  $('#ctxState').textContent = haveTranscript
    ? `at ${at} · transcript ready (${held.cues} lines)`
    : `at ${at} · no transcript yet — answers will be guesswork`
  $('#ctxState').className = haveTranscript ? 'mut' : 'warn'
}

$('#pullCtx').addEventListener('click', async () => {
  $('#pullCtx').disabled = true
  $('#ctxState').textContent = 'fetching the transcript…'
  $('#ctxState').className = 'mut'
  // Read the body on a 404 too: it says why (no captions, a refused grabber key), and a bare
  // repaint back to "no transcript yet" made the button look like it did nothing.
  const res = await fetch(`${cfg.api}/api/transcript?video=${encodeURIComponent(state.video)}`)
    .then(r => r.json()).catch(() => null)
  $('#pullCtx').disabled = false
  await paintContext()
  if (!haveTranscript) {
    $('#ctxState').textContent = res?.error || 'the 8kEdu API is unreachable'
    $('#ctxState').className = 'warn'
  }
})

async function ask(question) {
  const slot = turn(question)
  const live = await tab({ kind: 'state' })
  if (live?.video) state = { ...state, ...live }
  paintContext()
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
  stamp.addEventListener('click', () => tab({ kind: 'seek', time: spec.time || 0 }))
  slot.appendChild(stamp)
  await chrome.storage.local.set({ spec, video: state.video })
  loadLecture()
}

const encode = (spec) => btoa(unescape(encodeURIComponent(JSON.stringify(spec))))

// Firing a mint from the panel used to leave the learner watching nothing: the progress text
// lives in the in-page bar, and the result had nowhere to land here.
function showBusy(label, { keepShot = false } = {}) {
  $('#result').hidden = false
  $('#rBusy').hidden = false
  $('#rBusyText').textContent = label
  $('#rFrame').hidden = true
  $('#rKind').textContent = 'working'
  $('#rTitle').textContent = ''
  $('#rWhy').textContent = ''
  $('#rOpen').hidden = true
  if (!keepShot) $('#rShot').hidden = true
}

// The attached frame is the one thing that tells a learner whether the model is even looking at
// what they meant — so show the exact pixels, not a spinner alone.
function showAttachment(dataUrl, isRegion, model) {
  if (!dataUrl) return
  showBusy(`reading it with ${model || 'the model'}…`, { keepShot: true })
  $('#rShot').hidden = false
  $('#rShotImg').src = dataUrl
  $('#rShotCap').textContent = isRegion ? 'attached · the region you drew' : 'attached · this frame'
}

function showFailure(message) {
  $('#result').hidden = false
  $('#rBusy').hidden = true
  $('#rFrame').hidden = true
  $('#rOpen').hidden = true
  $('#rKind').textContent = 'failed'
  $('#rKind').className = 'chip bad'
  $('#rTitle').textContent = 'Could not make a widget'
  $('#rWhy').textContent = message
}

function showSpec(spec) {
  if (!spec) return
  shownSpec = spec
  $('#result').hidden = false
  $('#rBusy').hidden = true
  $('#rShot').hidden = true
  $('#rOpen').hidden = false
  $('#rKind').className = 'chip good'
  $('#rKind').textContent = spec.widget || 'answer'
  $('#rTitle').textContent = spec.title || (spec.widget ? spec.widget : 'Answer')
  $('#rWhy').textContent = spec.explanation || spec.answer || ''
  const frame = $('#rFrame')
  if (spec.widget) {
    frame.hidden = false
    frame.src = `${cfg.app}/?view=embed#s=${encode(spec)}`
  } else {
    frame.hidden = true
    frame.removeAttribute('src')
  }
}

// Where the dashboard is right now, asked of the worker rather than read from cfg: the dev
// server may have stopped, or the branch changed, since this panel opened — and when nothing
// is serving locally the answer is the hosted site, not a dead port.
const appBase = async () => (await askWorker({ kind: 'dashboard', source }))?.url || cfg.app

// Opening the lab from a result should land on the frame the widget was made from, with that
// widget already selected — otherwise the learner arrives at the top of a two-hour lecture.
async function openDashboard(where, spec) {
  const base = await appBase()
  if (where === 'study') {
    chrome.tabs.create({ url: `${base}/?view=study&v=${state.video}` })
    return
  }
  // A spec's own timestamp beats the live playhead: off a YouTube tab there is no playhead at
  // all, and the moment the learner cares about is the one the widget was made from.
  const at = Math.floor(Number(spec?.time) || state.time || 0)
  const query = `/?v=${state.video}${at > 0 ? `&t=${at}` : ''}`
  const hash = spec?.widget ? `#s=${encode(spec)}` : ''
  chrome.tabs.create({ url: base + query + hash })
}

function showTab(name) {
  if (name === 'assistant') setTimeout(paintContext, 0)
  for (const x of document.querySelectorAll('#tabs button')) x.classList.toggle('on', x.dataset.tab === name)
  for (const p of document.querySelectorAll('.pane')) p.hidden = p.id !== `pane-${name}`
}

$('#tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-tab]')
  if (b) showTab(b.dataset.tab)
})
$('#gear').addEventListener('click', () => showTab('settings'))

document.addEventListener('click', (e) => {
  const act = e.target.closest('[data-act]')
  if (act) {
    showBusy(act.dataset.act === 'point' ? 'drag a box on the video…' : 'reading this frame…')
    tab({ kind: 'invoke', act: act.dataset.act })
    return
  }
  const link = e.target.closest('[data-link]')
  if (link) {
    appBase().then((base) => chrome.tabs.create({ url: base + link.dataset.link }))
    return
  }
  const open = e.target.closest('[data-open]')
  if (open) openDashboard(open.dataset.open, shownSpec)
})

$('#rClose').addEventListener('click', () => { $('#result').hidden = true })
$('#rOpen').addEventListener('click', () => openDashboard('lab', shownSpec))

$('#toYouTube').addEventListener('click', () => {
  if (state.video) chrome.tabs.create({ url: `https://www.youtube.com/watch?v=${state.video}` })
})

$('#ask').addEventListener('submit', (e) => {
  e.preventDefault()
  const q = $('#q').value.trim()
  if (!q) return
  $('#q').value = ''
  ask(q)
})

chrome.storage.onChanged.addListener(async (changes) => {
  if (changes.stage?.newValue === 'capturing') showBusy('capturing the frame…')
  if (changes.capture?.newValue) {
    const { captureRegion } = await chrome.storage.local.get(['captureRegion'])
    showAttachment(changes.capture.newValue, captureRegion, engineModel)
  }
  if (changes.specError?.newValue) showFailure(changes.specError.newValue)
  else if (changes.spec?.newValue) showSpec(changes.spec.newValue)
  // A new lecture taking over storage is a new tab announcing itself; hand THAT page the wide
  // layout, keeping the panel the single sender of theater.
  if (changes.video?.newValue && changes.video.newValue !== changes.video.oldValue) tab({ kind: 'theater' })
  if (changes.spec || changes.video) loadLecture()
})

// --- settings -------------------------------------------------------------------------------
// Everything the toolbar popup can do lives here too, on the same storage keys through
// KeduConfig: the panel is a first-class surface, not a viewer of the popup's choices.
let catalogue = []
let serverModel = ''

// Where widgets are made, not which server you are pointed at: "local" and "your own" are the
// same machine. The account and credentials always live there — see config.js.
let source = 'local'
const ownAddress = () => ({ api: cfg.ownApi || OWN.api, app: cfg.ownApp || OWN.app })
const ownBase = () => ownBaseOf(ownAddress())

function paintMode() {
  for (const b of document.querySelectorAll('#sources button')) {
    b.classList.toggle('on', b.dataset.source === source)
  }
}

function paintEngineChip(online) {
  const shown = engineModel || (source === 'local' ? serverModel : '') || 'ready'
  $('#engineChip').textContent = online ? String(shown).replace(/^.*\//, '').slice(0, 20) : 'offline'
  $('#engineChip').classList.toggle('good', online)
  $('#engineChip').classList.toggle('bad', !online)
}

async function paintAccount(s) {
  if (!s.token) return
  const who = s.handle ? s.handle.slice(0, 18) : 'your account'
  $('#who').textContent = who
  $('#whoSub').textContent = 'widgets save to your dashboard'
  $('#avatar').textContent = who[0].toUpperCase()
  // Credits only mean anything on the metered cloud path; a self-hosted endpoint is unmetered
  // and a missing billing service is not an error worth showing.
  const { data } = await billingCall(s.api, s.token)
  if (typeof data?.credits !== 'number') return
  $('#credits').hidden = false
  $('#creditCount').textContent = `${data.credits} left`
  $('#meterFill').style.width = `${Math.max(2, Math.min(100, (data.credits / CREDIT_FULL) * 100))}%`
}

async function checkServer() {
  const status = $('#status')
  status.textContent = 'checking…'
  status.className = 'mono faint'
  const { ok, status: code, data, error } = await info(cfg.api)
  if (!ok || !data) {
    status.textContent = `unreachable — ${error || `HTTP ${code}`}`
    status.className = 'mono bad'
    return paintEngineChip(false)
  }
  serverModel = data.model
  // data.model is the backend this server runs on. Under "your own" or 8kEdu the engine is
  // something else entirely, so naming it here reads as if that source were running it.
  status.textContent = source === 'local'
    ? String(data.model).replace(/^.*\//, '').slice(0, 28)
    : 'reachable'
  status.className = 'mono good'
  status.title = `${data.backend} · ${data.model}`
  paintEngineChip(true)
}

// Which engine answers is a per-request choice the server routes; the panel only ever sends an
// id from this list, never a url.
async function loadEngines() {
  $('#byoRow').hidden = source !== 'cloud'
  if (source === 'cloud') keysRefresh()
  const engine = $('#engine')
  const model = $('#model')
  const saved = await read()
  engine.innerHTML = '<option value="">loading…</option>'
  const { data } = await enginesCall(apiFor(source, ownAddress()))
  catalogue = enginesFor(source, data?.engines || [])
  // An older server has no /api/engines, so it can only answer with whatever it was started
  // on. Say that plainly rather than leaving an empty box that reads as broken.
  if (!catalogue.length) {
    engine.innerHTML = `<option value="">${source === 'local' ? 'server default (no picker)' : 'nothing connected'}</option>`
    engine.disabled = true
    // serverModel belongs to the local backend; showing it under "your own" or 8kEdu reads as
    // if that source were running it.
    model.innerHTML = `<option value="">${source === 'local' ? (serverModel || 'unknown') : '—'}</option>`
    model.disabled = true
    $('#engineNote').textContent = EMPTY_HINT[source] || 'This server answers on one fixed model.'
    $('#useLocal').hidden = source !== 'kedu'
    return
  }
  $('#useLocal').hidden = true
  engine.disabled = false
  engine.innerHTML = ''
  for (const e of catalogue) {
    const o = document.createElement('option')
    o.value = e.id
    // A gate the learner only discovers after a failed generation is a gate in the wrong place.
    const tags = [!e.available && 'offline', e.auth && !saved.token && 'sign-in required'].filter(Boolean)
    o.textContent = e.label + (tags.length ? ` · ${tags.join(' · ')}` : '')
    o.disabled = !e.available
    engine.appendChild(o)
  }
  engine.value = catalogue.some(x => x.id === saved.engine) ? saved.engine : catalogue[0].id
  fillModels(saved.model)
}

// `persist` is false while painting what was already chosen: boot echoing the stored choice
// back at the server is pointless, and two fire-and-forget POSTs in flight can arrive in
// either order — the boot one landing last would overwrite the choice just made.
function fillModels(preferred, persist = false) {
  const e = catalogue.find(x => x.id === $('#engine').value)
  const model = $('#model')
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
    model.value = list.includes(preferred) ? preferred : (list.includes(e.model) ? e.model : list[0])
  }
  const bits = []
  if (e?.auth) bits.push('needs sign-in — the server default does not')
  if (e?.metered) bits.push('spends credits per generation')
  if (e?.id === 'openrouter') bits.push('only models that accept images are listed')
  $('#engineNote').textContent = bits.join(' · ')
  $('#engineNote').className = e?.auth ? 'warnText' : 'faint'
  write({ engine: $('#engine').value, model: model.value })
  // Storage keeps the extension's own surfaces in step; the server is what the dashboard
  // reads, so a choice made here has to reach it too or the two disagree.
  if (persist) {
    fetch(ownBase() + '/api/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source, engine: $('#engine').value, model: model.value }),
    }).catch(() => {})
  }
  engineModel = (model.value || e?.model || serverModel || '').replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
}

async function saveEndpoints() {
  cfg = { ...cfg, api: trim($('#api').value), app: trim($('#app').value) }
  await write({ api: cfg.api, app: cfg.app })
  paintMode()
  await checkServer()
  await loadEngines()
  loadLecture()
}

async function paintPanelState() {
  const reply = await chrome.runtime.sendMessage({ kind: 'panel-state' }).catch(() => null)
  if (!reply?.at) return $('#panelState').textContent = 'panel: none — the worker has seen no panel'
  const age = Math.round((reply.now - reply.at) / 1000)
  $('#panelState').textContent = age < 35 ? `panel: live, beat ${age}s ago` : `panel: silent ${age}s`
}

$('#useLocal').addEventListener('click', async () => {
  $('#api').value = MODES.local.api
  $('#app').value = MODES.local.app
  await saveEndpoints()
})
for (const b of document.querySelectorAll('#sources button')) {
  b.addEventListener('click', async () => {
    source = b.dataset.source
    const preset = addressFor(source, ownAddress())
    $('#api').value = preset.api
    $('#app').value = preset.app
    await write({ source })
    await saveEndpoints()
    // The dashboard reads the same choice from the server, so the two never disagree.
    fetch(ownBase() + '/api/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source, engine: $('#engine').value, model: $('#model').value }),
    }).catch(() => {})
    paintSignIn()
  })
}

// Signing in with ChatGPT is the account, not a per-source credential, and it always runs
// against the local server: the OAuth redirect is loopback-only.

// The worker stores the session when a ChatGPT sign-in completes, which is the only signal the
// panel gets that it finished. Without this the picker keeps whatever it had, so a learner who
// just signed in still sees "nothing connected".
chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local' || !changes.token || !changes.token.newValue) return
  source = 'cloud'
  cfg = { ...cfg, source, engine: '', model: '' }
  await write({ source })
  paintMode()
  await paintSignIn()
  await loadEngines()
})


// Keys are held by the local server, whatever source is selected — same contract as the popup.
async function keysRefresh() {
  const select = $('#keyProvider')
  try {
    const held = await json(`${ownBase()}/api/keys`)
    if (!select.options.length) {
      for (const provider of held?.providers || []) {
        const o = document.createElement('option')
        o.value = provider.id
        o.textContent = provider.label
        select.appendChild(o)
      }
    }
    const names = held?.held || []
    $('#keyBtn').classList.toggle('on', names.length > 0)
    $('#keyHint').textContent = names.length
      ? `${names.join(', ')} connected`
      : 'OpenAI, Anthropic, Gemini, OpenRouter'
    $('#keyAction').textContent = names.length ? 'change' : 'add'
  } catch { /* an older server has no key store */ }
}

$('#keyBtn').addEventListener('click', () => { $('#keyForm').hidden = !$('#keyForm').hidden })
$('#keyCancel').addEventListener('click', () => { $('#keyForm').hidden = true; $('#keyValue').value = '' })

$('#keySave').addEventListener('click', async () => {
  const body = { provider: $('#keyProvider').value, key: $('#keyValue').value.trim() }
  $('#keyValue').value = ''  // never leave a key sitting in the DOM
  const out = await json(`${ownBase()}/api/keys`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  $('#keyNote').textContent = out?.ok ? 'saved for this session' : (out?.error || 'could not save')
  $('#keyNote').className = out?.ok ? 'faint' : 'warn'
  if (out?.ok) { $('#keyForm').hidden = true; await keysRefresh(); loadEngines() }
})

async function paintSignIn() {
  const { data } = await siwcStatus(ownBase())
  const on = Boolean(data?.signed_in)
  $('#siwcLabel').textContent = on ? 'ChatGPT connected — sign out' : 'Sign in with ChatGPT'
  $('#siwcBtn').classList.toggle('on', on)
  $('#siwcBtn').disabled = data?.enabled === false
  $('#siwcNote').textContent = data?.enabled === false
    ? `Can't reach your local 8kEdu server at ${ownBase()}.`
    : (data?.email || '')
}

$('#siwcBtn').addEventListener('click', async () => {
  const { data } = await siwcStatus(ownBase())
  if (data?.signed_in) {
    await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
    await paintSignIn()
    return loadEngines()
  }
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  const reply = await chrome.runtime.sendMessage({ kind: 'siwcSignIn', returnTabId: tab?.id })
    .catch(() => null)
  const started = reply?.ok ? reply.result : { ok: false, error: 'the worker did not answer' }
  if (!started?.ok) $('#siwcNote').textContent = started?.error || 'could not start the sign-in'
})
$('#engine').addEventListener('change', () => fillModels('', true))
$('#model').addEventListener('change', () => {
  write({ model: $('#model').value })
  engineModel = $('#model').value.replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
  // Same reason as the engine: the dashboard reads this from the server, not from storage.
  fetch(ownBase() + '/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source, engine: $('#engine').value, model: $('#model').value }),
  }).catch(() => {})
})
for (const el of [$('#api'), $('#app')]) el.addEventListener('change', saveEndpoints)
// The panel closes itself the same way the popup toggle does: the worker owns the close, so
// one code path has to work from both surfaces.
$('#closePanel').addEventListener('click', () => chrome.runtime.sendMessage({ kind: 'panel', toggle: true }).catch(() => {}))

async function boot() {
  const stored = await read()
  const extra = await chrome.storage.local.get(['video', 'spec'])
  cfg = { ...cfg, ...stored }
  state.video = extra.video || ''
  // Remember the last widget without re-showing it, so Open the lab still lands on its moment
  // after the panel has been closed and reopened.
  shownSpec = extra.spec || null
  $('#panelOnClick').checked = Boolean(stored.panelOnClick)
  $('#api').value = cfg.api
  $('#app').value = cfg.app
  paintMode()
  paintAccount(stored)
  source = SOURCES.some(x => x.id === stored.source) ? stored.source : 'local'
  // The widget preview builds its iframe src from cfg.app synchronously, so the live address
  // has to be in cfg before anything renders — a stale port shows an empty frame.
  cfg.app = await appBase()
  paintMode()
  await checkServer()
  engineModel = (stored.model || serverModel || '').replace(/^.*\//, '')
  paintEngineChip(Boolean(serverModel))
  await loadEngines()
  paintSignIn()
  paintContext()
  paintPanelState()
  // Theater on open: the watch page keeps comments out of the way while the panel is up. Icon
  // clicks open the panel with no background involvement, so this is the one place every open
  // path passes through.
  tab({ kind: 'theater' })
  loadLecture()
}

$('#panelOnClick').addEventListener('change', () =>
  chrome.storage.local.set({ panelOnClick: $('#panelOnClick').checked }))

// Presence is a periodic message rather than a port: it timestamps into session storage on
// the worker side and survives worker restarts with no reconnect choreography. The panel
// reports gone during teardown so the worker can restore the page's layout right away; the
// worker's TTL is the safety net for a teardown nobody observed.
const beat = () => chrome.runtime.sendMessage({ kind: 'panel-present' }).catch(() => {})
beat()
setInterval(beat, 15000)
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
  const target = typeof lastTabId === 'number'
    ? Promise.resolve(lastTabId)
    : chrome.storage.session.get(['panelTab']).then(({ panelTab }) => panelTab)
  target.then((at) => {
    if (typeof at !== 'number') return done()
    return chrome.tabs.sendMessage(at, { kind: 'theater', mode: 'out' }).catch(() => {})
  }).then(done, done)
}

chrome.runtime.onMessage.addListener((msg) => {
  if (msg?.cmd !== 'close') return false
  // Zero the heartbeat while this page is still fully alive — a teardown message may be
  // dropped, but a storage write made now is not.
  chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  leaveTheater()
  window.close()
  // window.close() is the documented self-close; also try the API in case a build refuses.
  chrome.sidePanel.close?.({ tabId: lastTabId ?? undefined }).catch(() => {})
  return false
})
addEventListener('pagehide', () => {
  chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  leaveTheater()
})

boot()
