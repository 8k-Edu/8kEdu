const $ = (sel) => document.querySelector(sel)
const ARC = 157
const BUCKET = 60 // a minute of lecture counts as covered if any moment lands in it

let cfg = { api: 'http://localhost:8756', app: 'http://localhost:5174' }
let state = { video: '', title: '', channel: '', time: 0, duration: 0 }
let concepts = []
let engineModel = ''
let shownSpec = null

const clock = (s) => {
  const t = Math.max(0, Math.round(s))
  const m = Math.floor(t / 60)
  return `${m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : m}:${String(t % 60).padStart(2, '0')}`
}

// The worker answers {ok, result}: `ok` is the bus saying the handler ran, not the handler
// saying it succeeded. Reading the envelope instead of the result is how a failure reads as a
// success, so every caller goes through here.
async function askWorker(message) {
  const reply = await chrome.runtime.sendMessage(message).catch(() => null)
  if (!reply?.ok) return { ok: false, error: reply?.error || 'the extension worker did not answer' }
  return reply.result
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  return tab?.id
}

// The panel has no page of its own to read, so everything about the lecture comes back through
// the content script on whichever tab is in front.
async function tab(message) {
  const id = await activeTab()
  if (id === undefined) return null
  return chrome.tabs.sendMessage(id, message).catch(() => null)
}

const json = (url, init) => fetch(url, init).then(r => (r.ok ? r.json() : null)).catch(() => null)

// Capturing reads the player element, which only exists where the content script runs. On any
// other tab the two frame actions cannot work, so say so rather than failing silently.
// Two different problems used to read the same way. A tab that is on YouTube but whose content
// script went away — which is what reloading the extension does to every open tab — is not the
// same as a tab that was never YouTube, and telling someone to open YouTube while they are
// looking at YouTube is worse than saying nothing.
function setReachable(ok, onYouTube = false) {
  $('#notice').hidden = ok
  for (const b of document.querySelectorAll('.act[data-act]')) b.disabled = !ok
  if (ok) return
  const stranded = onYouTube
  $('#noticeTitle').textContent = stranded
    ? 'This tab needs a reload.'
    : 'Not on a YouTube tab.'
  $('#noticeBody').textContent = stranded
    ? 'The extension was updated after this tab was opened, so its player hook is gone.'
    : 'Capturing a frame reads the player directly, so the lecture has to be open on YouTube.'
  $('#reloadTab').hidden = !stranded
  $('#toYouTube').hidden = stranded
  $('#toYouTube').disabled = !state.video
}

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

async function ask(question) {
  const slot = turn(question)
  const live = await tab({ kind: 'state' })
  if (live?.video) state = { ...state, ...live }
  const spec = await json(`${cfg.api}/api/widget`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ video: state.video, time: state.time || 0, ask: question, text: '' }),
  })
  slot.classList.remove('mut')
  if (!spec) { slot.textContent = 'the 8kEdu API is unreachable'; return }
  if (spec.error) { slot.textContent = spec.error; return }
  if (spec.answer) { slot.textContent = spec.answer; return }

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

// Opening the lab from a result should land on the frame the widget was made from, with that
// widget already selected — otherwise the learner arrives at the top of a two-hour lecture.
function openDashboard(where, spec) {
  if (where === 'study') {
    chrome.tabs.create({ url: `${cfg.app}/?view=study&v=${state.video}` })
    return
  }
  // A spec's own timestamp beats the live playhead: off a YouTube tab there is no playhead at
  // all, and the moment the learner cares about is the one the widget was made from.
  const at = Math.floor(Number(spec?.time) || state.time || 0)
  const query = `/?v=${state.video}${at > 0 ? `&t=${at}` : ''}`
  const hash = spec?.widget ? `#s=${encode(spec)}` : ''
  chrome.tabs.create({ url: cfg.app + query + hash })
}

$('#tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-tab]')
  if (!b) return
  for (const x of document.querySelectorAll('#tabs button')) x.classList.toggle('on', x === b)
  for (const p of document.querySelectorAll('.pane')) p.hidden = p.id !== `pane-${b.dataset.tab}`
})

document.addEventListener('click', (e) => {
  const act = e.target.closest('[data-act]')
  if (act) {
    showBusy(act.dataset.act === 'point' ? 'drag a box on the video…' : 'reading this frame…')
    tab({ kind: 'invoke', act: act.dataset.act })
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

$('#reloadTab').addEventListener('click', async () => {
  const id = await activeTab()
  if (id !== undefined) await chrome.tabs.reload(id)
  setTimeout(loadLecture, 1500)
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
  if (changes.spec || changes.video) loadLecture()
})


// Settings. The gear used to be a link to the dashboard, which a side panel cannot navigate to,
// so it did nothing at all and there was no way to choose an engine from here.
//
// Same three sources as the popup and the lab — the table is repeated because MV3 ships these
// unbundled; see app/src/engines.js and extension/src/popup.js.
const ALLOW = {
  local: (id) => ['default', 'lmstudio', 'ollama'].includes(id),
  cloud: (id) => id === 'siwc' || id.startsWith('byok:'),
  kedu: (id) => ['default', 'openrouter'].includes(id),
}
const SOURCE_HINT = {
  local: 'Start LM Studio or Ollama, or run a local backend.',
  cloud: 'Connect ChatGPT below, or add an API key in the popup.',
  kedu: "Could not reach the 8kEdu server.",
}
// Account and credentials live on the local server whatever source is selected: the ChatGPT
// redirect is loopback-only, so they cannot live anywhere else.
const ownBase = () => (cfg.ownApi || 'http://localhost:8756').replace(/\/$/, '')

let settingsOpen = false
let catalogue = []
let source = 'local'

function paintSettings() {
  for (const b of document.querySelectorAll('#sSources button')) {
    b.classList.toggle('on', b.dataset.source === source)
  }
  const usable = catalogue.filter(e => ALLOW[source](e.id))
  const engine = $('#sEngine')
  const model = $('#sModel')
  engine.innerHTML = ''
  if (!usable.length) {
    engine.innerHTML = '<option value="">nothing available</option>'
    engine.disabled = true
    model.innerHTML = '<option value=""></option>'
    model.disabled = true
    $('#sNote').textContent = SOURCE_HINT[source]
    $('#sNote').className = 'warn'
    return
  }
  engine.disabled = false
  for (const e of usable) {
    const o = document.createElement('option')
    o.value = e.id
    o.textContent = e.available === false ? `${e.label} (not running)` : e.label
    o.disabled = e.available === false
    engine.appendChild(o)
  }
  const want = cfg.engine
  engine.value = usable.some(e => e.id === want && e.available !== false)
    ? want
    : (usable.find(e => e.available !== false) || usable[0]).id
  const chosen = usable.find(e => e.id === engine.value)
  const models = chosen?.models || []
  model.innerHTML = ''
  if (!models.length) {
    model.innerHTML = `<option value="">${chosen?.model || 'server default'}</option>`
    model.disabled = true
  } else {
    model.disabled = false
    for (const m of models) {
      const o = document.createElement('option')
      o.value = m
      o.textContent = m.replace(/^.*\//, '')
      model.appendChild(o)
    }
    model.value = models.includes(cfg.model) ? cfg.model : (chosen.model || models[0])
  }
  $('#sNote').textContent = ''
  $('#sNote').className = 'mut'
}

async function rememberChoice() {
  const engine = $('#sEngine').value
  const model = $('#sModel').value
  cfg = { ...cfg, engine, model }
  await chrome.storage.local.set({ source, engine, model })
  engineModel = String(model || '').replace(/^.*\//, '')
  if (engineModel) $('#engine').textContent = engineModel.slice(0, 20)
  // The dashboard reads the same choice from the server, so the two never disagree.
  fetch(ownBase() + '/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source, engine, model }),
  }).catch(() => {})
}

async function loadSettings() {
  const held = await chrome.storage.local.get(['source', 'engine', 'model', 'ownApi'])
  cfg = { ...cfg, ...held }
  source = ALLOW[held.source] ? held.source : 'local'
  const list = await json(`${cfg.api}/api/engines`)
  catalogue = list?.engines || []
  paintSettings()
  const state = await json(`${ownBase()}/api/siwc/status`)
  const on = Boolean(state?.signed_in)
  $('#sSignInLabel').textContent = on ? 'ChatGPT connected' : 'Sign in with ChatGPT'
  $('#sSignInHint').textContent = on
    ? (state.email || 'connected — tap to sign out')
    : 'signs you in and connects your plan'
  $('#sSignIn').classList.toggle('on', on)
}

function showSettings(open) {
  settingsOpen = open
  $('#settings').setAttribute('aria-expanded', String(open))
  $('#pane-settings').hidden = !open
  $('#tabs').hidden = open
  document.querySelector('main').hidden = open
  if (open) loadSettings()
}

$('#settings').addEventListener('click', () => showSettings(!settingsOpen))
for (const b of document.querySelectorAll('#sSources button')) {
  b.addEventListener('click', () => {
    // A new source rarely offers the old engine, so let paintSettings choose a usable one.
    source = b.dataset.source
    cfg = { ...cfg, engine: '', model: '' }
    paintSettings()
    rememberChoice()
  })
}
$('#sEngine').addEventListener('change', () => {
  // Record the pick before repainting: paintSettings re-reads cfg.engine, so repainting first
  // would put the previous engine back and save that instead of what was just chosen.
  cfg = { ...cfg, engine: $('#sEngine').value, model: '' }
  paintSettings()
  rememberChoice()
})
$('#sModel').addEventListener('change', rememberChoice)
$('#sDash').addEventListener('click', () => chrome.tabs.create({ url: cfg.app }))
$('#sSignIn').addEventListener('click', async () => {
  const state = await json(`${ownBase()}/api/siwc/status`)
  if (state?.signed_in) {
    await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
    return loadSettings()
  }
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  const started = await askWorker({ kind: 'siwcSignIn', returnTabId: tab?.id })
  if (!started?.ok) {
    $('#sNote').textContent = started?.error || 'could not start the sign-in'
    $('#sNote').className = 'warn'
  }
})

async function boot() {
  const stored = await chrome.storage.local.get(['api', 'app', 'ownApi', 'video', 'spec', 'engine', 'model', 'source'])
  cfg = { ...cfg, ...stored }
  state.video = cfg.video || ''
  // Remember the last widget without re-showing it, so Open the lab still lands on its moment
  // after the panel has been closed and reopened.
  shownSpec = stored.spec || null
  const info = await json(`${cfg.api}/api/info`)
  const picked = await chrome.storage.local.get(['model'])
  engineModel = (picked.model || info?.model || '').replace(/^.*\//, '')
  $('#engine').textContent = info ? (engineModel || 'ready').slice(0, 20) : 'offline'
  $('#engine').classList.toggle('good', Boolean(info))
  $('#engine').classList.toggle('bad', !info)
  loadLecture()
}

boot()
