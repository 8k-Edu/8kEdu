// Shared with the side panel through config.js, so the two surfaces cannot drift.
const { OWN, SOURCES, ALLOW, CREDIT_FULL, trim, modeOf, addressFor: addressIn,
        enginesFor, ownBase: ownBaseOf, apiFor } = window.KeduConfig
const CHIP = { local: 'local', cloud: 'your own', kedu: '8kEdu' }

// The worker answers {ok, result}: `ok` is the bus saying the handler ran, not the handler
// saying it succeeded. Reading the envelope instead of the result is how a failure reads as a
// success, so every caller goes through here.
async function askWorker(message) {
  const reply = await chrome.runtime.sendMessage(message).catch(() => null)
  if (!reply?.ok) return { ok: false, error: reply?.error || 'the extension worker did not answer' }
  return reply.result
}

const $ = (sel) => document.querySelector(sel)
const api = $('#api')
const app = $('#app')
const base = () => trim(api.value)
// Where widgets are made is a separate question from who you are. The ChatGPT session, your
// API keys and this machine's prefs are all held by the local server — asking the 8kEdu server
// for them just because that source is selected is how sign-in reported "start your local
// server" while it was running.
const ownBase = () => ownBaseOf(own)

let source = 'local'
let catalogue = []
let picks = {}  // per source, so switching never sends another source's engine
// Local and "your own" are the same machine, so they share one address that Advanced can edit;
// only 8kEdu points elsewhere. Overwriting this on every tab switch would discard that override.
let own = { ...OWN }

const addressFor = (name) => addressIn(name, own)

function paint() {
  for (const b of document.querySelectorAll('#sources button')) {
    b.classList.toggle('on', b.dataset.source === source)
  }
  for (const name of Object.keys(CHIP)) $(`#pane-${name}`).hidden = name !== source
  $('#plan').textContent = CHIP[source]
}

async function pick(name) {
  source = name
  const preset = addressFor(name)
  api.value = preset.api
  app.value = preset.app
  await chrome.storage.local.set({ source, api: preset.api, app: preset.app })
  paint()
  await check()
  await loadEngines()
  byoRefresh()
  if (name === 'kedu') billing()
}

async function load() {
  const saved = await chrome.storage.local.get(
    ['source', 'api', 'app', 'ownApi', 'ownApp', 'token', 'handle', 'picks', 'panelOnClick'])
  source = CHIP[saved.source] ? saved.source : 'local'
  picks = saved.picks || {}
  // An older install only stored api/app; treat those as this machine's address. The test is
  // whether the address *is* local, not whether it differs from today's hosted constant — the
  // hosted address has moved once already, and an install still holding the previous one would
  // otherwise be adopted as "your own machine".
  own = {
    api: saved.ownApi || (modeOf(saved.api || '') === 'local' ? saved.api : OWN.api),
    app: saved.ownApp || (modeOf(saved.app || '') === 'local' ? saved.app : OWN.app),
  }
  const preset = addressFor(source)
  api.value = saved.api || preset.api
  app.value = saved.app || preset.app
  paint()
  const onClick = $('#panelOnClick')
  if (onClick) onClick.checked = Boolean(saved.panelOnClick)
  paintAccount(saved)
}

// Mirrors whatever the dashboard currently shows, including a local guest — the two surfaces
// disagreeing about who you are is worse than either answer on its own.
function paintAccount(saved) {
  const who = saved.handle ? saved.handle.slice(0, 18) : ''
  if (saved.token) {
    $('#who').textContent = who || 'your account'
    $('#whoSub').textContent = 'widgets save to your dashboard'
  } else if (who) {
    $('#who').textContent = who
    $('#whoSub').textContent = 'guest — widgets are not kept'
  } else {
    $('#who').textContent = 'Not signed in'
    $('#whoSub').textContent = 'widgets save as guest'
  }
  $('#avatar').textContent = (who || 'G')[0].toUpperCase()
  $('#signOut').hidden = !saved.token
  showRole()
}

// The server decides the role; the extension only reports it, so the two surfaces cannot
// disagree about what you are allowed to do. There is no sign-in form here on purpose —
// one account, reached on the dashboard.
async function showRole() {
  try {
    const r = await fetch(ownBase() + '/api/me', { headers: await authHeaders() })
    if (!r.ok) return
    const me = await r.json()
    if (!me.signed_in) return
    $('#who').textContent = (me.email || me.handle || '').split('@')[0].slice(0, 18)
    $('#whoSub').textContent = me.role === 'learner'
      ? 'widgets save to your dashboard'
      : `${me.role} · widgets save to your dashboard`
  } catch { /* an older server has no /api/me */ }
}

// The dashboard may sign in while this popup is open.
chrome.storage.onChanged.addListener((changes) => {
  if (changes.token || changes.handle) {
    chrome.storage.local.get(['token', 'handle'], paintAccount)
  }
})

// Credits only mean anything on the metered 8kEdu path; a self-hosted endpoint is unmetered and
// a missing billing service is not an error worth showing here.
async function billing() {
  const { token } = await chrome.storage.local.get(['token'])
  if (!token) {
    $('#keduNote').textContent = 'Runs on 8kEdu\u2019s own servers and spends credits — sign in at the top first.'
    return
  }
  $('#keduNote').textContent = 'Runs on 8kEdu\u2019s own servers and spends credits from your account.'

  try {
    const r = await fetch(base() + '/api/billing', { headers: { Authorization: `Bearer ${token}` } })
    const b = await r.json()
    if (typeof b.credits !== 'number') return
    $('#credits').hidden = false
    $('#creditCount').textContent = `${b.credits} left`
    $('#meterFill').style.width = `${Math.max(2, Math.min(100, (b.credits / CREDIT_FULL) * 100))}%`
  } catch { /* offline is not a billing state */ }
}

async function authHeaders() {
  const { token } = await chrome.storage.local.get(['token'])
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function loadEngines() {
  const engine = $('#engine')
  const model = $('#model')
  engine.innerHTML = '<option value="">loading…</option>'
  try {
    const r = await fetch(apiFor(source, own) + '/api/engines', { headers: await authHeaders() })
    catalogue = enginesFor(source, (await r.json()).engines || [])
  } catch { catalogue = [] }

  if (!catalogue.length) {
    engine.innerHTML = `<option value="">${emptyLabel()}</option>`
    engine.disabled = true
    model.innerHTML = '<option value=""></option>'
    model.disabled = true
    $('#engineNote').textContent = emptyHint()
    $('#engineNote').className = 'warnText'
    // Nothing usable here, so clear what background.js reads — otherwise the previous source's
    // engine stays staged and the next request carries it to a server that has never heard of it.
    picks[source] = { engine: '', model: '' }
    chrome.storage.local.set({ picks, engine: '', model: '' })
    return
  }
  engine.disabled = false
  engine.innerHTML = ''
  for (const e of catalogue) {
    const o = document.createElement('option')
    o.value = e.id
    o.textContent = e.available === false ? `${e.label} (not running)` : e.label
    o.disabled = e.available === false
    engine.appendChild(o)
  }
  let want = picks[source]?.engine
  {
    try {
      const shared = await (await fetch(ownBase() + '/api/prefs')).json()
      if (shared.source === source && shared.engine) {
        want = shared.engine
        picks[source] = { engine: shared.engine, model: shared.model || '' }
      }
    } catch { /* an older server has no shared prefs */ }
  }
  const usable = catalogue.find((e) => e.id === want && e.available !== false)
  engine.value = (usable || catalogue.find((e) => e.available !== false) || catalogue[0]).id
  fillModels(picks[source]?.model || '')
}

function emptyLabel() {
  if (source === 'local') return 'no local model found'
  if (source === 'cloud') return 'nothing connected yet'
  return 'unreachable'
}

function emptyHint() {
  if (source === 'local') return 'Start LM Studio or Ollama, then reopen this popup.'
  if (source === 'cloud') return 'Connect ChatGPT or add an API key above.'
  return 'Could not reach the 8kEdu server.'
}

function fillModels(preferred) {
  const e = catalogue.find((x) => x.id === $('#engine').value)
  const model = $('#model')
  model.innerHTML = ''
  const list = e?.models || []
  if (!list.length) {
    model.innerHTML = `<option value="">${e?.model || 'server default'}</option>`
    model.disabled = true
  } else {
    model.disabled = false
    const labels = e?.model_labels || {}
    for (const m of list) {
      const o = document.createElement('option')
      o.value = m
      // A one-model-at-a-time router marks the resident one; everything else 409s on a swap.
      o.textContent = labels[m] || m.replace(/^.*\//, '')
      model.appendChild(o)
    }
    model.value = list.includes(preferred) ? preferred : (list.includes(e.model) ? e.model : list[0])
  }
  const bits = []
  if (e?.metered) bits.push('uses your 8kEdu credits')
  if (e?.id === 'siwc') bits.push('billed to your ChatGPT plan')
  if (e?.id?.startsWith('byok:')) bits.push('billed to your own key')
  if (e?.id === 'openrouter') bits.push('only models that accept images are listed')
  $('#engineNote').textContent = bits.join(' · ')
  $('#engineNote').className = 'faint'
  remember()
}

// background.js reads the flat engine/model, so the active pick is mirrored there while the
// per-source map keeps the others from leaking across a tab switch.
function remember() {
  picks[source] = { engine: $('#engine').value, model: $('#model').value }
  chrome.storage.local.set({ picks, engine: $('#engine').value, model: $('#model').value })
  // The dashboard is the same server's other face, so the choice is stored there rather than in
  // either surface's own storage — otherwise the two disagree about which engine is in use.
  {
    fetch(ownBase() + '/api/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source, engine: $('#engine').value, model: $('#model').value }),
    }).catch(() => {})
  }
  if (source === 'cloud' && $('#engine').value === 'siwc') {
    fetch(ownBase() + '/api/siwc/model', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: $('#model').value }),
    }).catch(() => {})
  }
}

// --- your own: ChatGPT plan and API keys ---------------------------------------------------
async function siwcStatus() {
  try {
    const r = await fetch(ownBase() + '/api/siwc/status')
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return await r.json()
  } catch {
    return { enabled: false, signed_in: false }
  }
}

async function byoRefresh() {
  const state = await siwcStatus()
  const on = !!state.signed_in
  // One sign-in covers both surfaces: the server holds the session, so adopting it here means
  // the learner never signs in twice for the same account.
  if (on && state.token) {
    await chrome.storage.local.set({ token: state.token, handle: state.email || 'chatgpt' })
    chrome.storage.local.get(['token', 'handle'], paintAccount)
  }
  $('#siwcBtn').classList.toggle('on', on)
  $('#siwcLabel').textContent = on ? 'ChatGPT connected' : 'Sign in with ChatGPT'
  $('#siwcHint').textContent = on
    ? (state.email || state.model || 'your ChatGPT plan')
    : 'signs you in and connects your plan'
  $('#siwcAction').textContent = on ? 'sign out' : 'connect'
  $('#siwcBtn').disabled = state.enabled === false
  $('#siwcBtn').classList.toggle('primary', !on)
  $('#signInRow').hidden = on
  $('#planNote').textContent = on
    ? 'Your ChatGPT plan is connected — pick it as the engine below.'
    : 'Sign in with ChatGPT at the top to use your plan, or add a key.'

  const note = $('#siwcNote')
  if (state.enabled === false) {
    note.textContent = `Can't reach your local 8kEdu server at ${ownBase()}.`
    note.className = 'warnText'
  } else if (state.pending) {
    note.textContent = 'waiting for you to authorize in the browser…'
    note.className = 'faint'
  } else {
    note.textContent = state.error || ''
    note.className = state.error ? 'warnText' : 'faint'
  }
  await keysRefresh()
}

async function keysRefresh() {
  const select = $('#keyProvider')
  try {
    const r = await fetch(ownBase() + '/api/keys', { headers: await authHeaders() })
    const held = await r.json()
    if (!select.options.length) {
      for (const p of held.providers || []) {
        const o = document.createElement('option')
        o.value = p.id
        o.textContent = p.label
        select.appendChild(o)
      }
    }
    const names = (held.held || [])
    $('#keyBtn').classList.toggle('on', names.length > 0)
    $('#keyHint').textContent = names.length
      ? `${names.join(', ')} connected`
      : 'OpenAI, Anthropic, Gemini, OpenRouter'
    $('#keyAction').textContent = names.length ? 'change' : 'add'
  } catch { /* an older server has no key store */ }
}

// Opening the auth tab closes this popup, so the background runs the flow: it owns the tab,
// closes the dead callback page, and returns the learner to the tab they were on.
async function siwcSignIn() {
  const note = $('#siwcNote')
  note.textContent = 'opening ChatGPT…'
  note.className = 'faint'
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  const started = await askWorker({ kind: 'siwcSignIn', returnTabId: tab?.id })
  if (!started?.ok) {
    note.textContent = started?.error || 'could not start the sign-in'
    note.className = 'warnText'
  }
}

$('#gear').addEventListener('click', () => {
  // The popup is one scrolling column; settings live at the bottom of it.
  $('#settings').scrollIntoView({ behavior: 'smooth', block: 'start' })
  $('#settings').animate(
    [{ background: 'var(--acc-soft)' }, { background: 'transparent' }], { duration: 900 })
})

$('#siwcBtn').addEventListener('click', async () => {
  if ((await siwcStatus()).signed_in) {
    await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' })
    await byoRefresh()
    loadEngines()
  } else {
    siwcSignIn()
  }
})

$('#keyBtn').addEventListener('click', () => { $('#keyForm').hidden = !$('#keyForm').hidden })
$('#keyCancel').addEventListener('click', () => { $('#keyForm').hidden = true; $('#keyValue').value = '' })

$('#keySave').addEventListener('click', async () => {
  const body = { provider: $('#keyProvider').value, key: $('#keyValue').value.trim() }
  $('#keyValue').value = ''  // never leave a key sitting in the DOM
  try {
    const r = await fetch(ownBase() + '/api/keys', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
      body: JSON.stringify(body),
    })
    const out = await r.json()
    $('#keyNote').textContent = out.ok ? 'saved for this session' : out.error
    $('#keyNote').className = out.ok ? 'faint' : 'warnText'
    if (out.ok) { $('#keyForm').hidden = true; await keysRefresh(); loadEngines() }
  } catch (error) {
    $('#keyNote').textContent = `could not save — ${error.message}`
    $('#keyNote').className = 'warnText'
  }
})

$('#signOut').addEventListener('click', async () => {
  await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
  await chrome.storage.local.set({ token: '', handle: '', mode: '' })
  chrome.storage.local.get(['token', 'handle'], paintAccount)
  await byoRefresh()
  loadEngines()
})

async function check() {
  const status = $('#status')
  status.textContent = 'checking…'
  status.className = 'mono faint'
  try {
    const res = await fetch(base() + '/api/info')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const info = await res.json()
    status.textContent = String(info.model).replace(/^.*\//, '').slice(0, 28)
    status.className = 'mono good'
    status.title = `${info.backend} · ${info.model}`
  } catch (error) {
    status.textContent = `unreachable — ${error.message}`
    status.className = 'mono bad'
  }
}

// The popup is not a page the content script can reach, so lecture actions are relayed through
// the active tab and the popup closes to get out of the way.
async function onTab(act) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  if (act !== 'panel') {
    await chrome.tabs.sendMessage(tab?.id, { kind: 'invoke', act }).catch(() => {})
    window.close()
    return
  }
  const reply = await chrome.runtime.sendMessage({ kind: 'panel', toggle: true, tabId: tab?.id })
    .catch(() => null)
  if (reply?.closed) {
    $('#panelState').textContent = 'panel: closed ✓'
  } else {
    // The worker cannot carry this popup's user gesture, so an absent panel is opened right
    // here — the click is the gesture.
    if (!reply?.opened) {
      await chrome.sidePanel.setOptions({ tabId: tab?.id, path: 'src/panel.html', enabled: true }).catch(() => {})
      await chrome.sidePanel.open({ tabId: tab?.id }).catch(() => {})
    }
    $('#panelState').textContent = reply?.opened ? 'panel: opened by the worker' : 'panel: opened here'
  }
  // Show which branch the worker took for a beat — a silent toggle reads as broken.
  await paintPanelState()
  setTimeout(() => window.close(), 1100)
}

async function paintPanelState() {
  const reply = await chrome.runtime.sendMessage({ kind: 'panel-state' }).catch(() => null)
  const el = $('#panelState')
  if (!el) return
  if (!reply?.at) { el.textContent = 'panel: none — the worker has seen no panel'; return }
  const age = Math.round((reply.now - reply.at) / 1000)
  el.textContent = age < 35 ? `panel: live, beat ${age}s ago` : `panel: silent ${age}s`
}

for (const b of document.querySelectorAll('#sources button')) {
  b.addEventListener('click', () => pick(b.dataset.source))
}
for (const b of document.querySelectorAll('[data-act]')) {
  b.addEventListener('click', () => onTab(b.dataset.act))
}
for (const b of document.querySelectorAll('[data-open]')) {
  b.addEventListener('click', async (e) => {
    e.preventDefault()  // the footer link is an <a>, and its own navigation would win
    const reply = await askWorker({ kind: 'dashboard', source })
    chrome.tabs.create({ url: (reply?.url || trim(app.value)) + b.dataset.open })
    window.close()
  })
}

// Signing in is what makes "your own" usable, so land the learner on it rather than leaving
// them on a source that now has the wrong answer.
chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local' || !changes.token?.newValue) return
  await pick('cloud')
})
$('#panelOnClick')?.addEventListener('change', (e) => {
  chrome.storage.local.set({ panelOnClick: e.target.checked })
})
$('#engine').addEventListener('change', () => fillModels(''))
$('#model').addEventListener('change', remember)
for (const el of [api, app]) {
  el.addEventListener('change', async () => {
    const edited = { api: base(), app: trim(app.value) }
    if (source !== 'kedu') own = { ...edited }
    await chrome.storage.local.set({ ...edited, ownApi: own.api, ownApp: own.app })
    await check()
    loadEngines()
  })
}

load()
  .then(paintPanelState)
  .then(check)
  .then(loadEngines)
  .then(byoRefresh)
  .then(() => { if (source === 'kedu') billing() })
