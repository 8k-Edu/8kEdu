const { MODES, CREDIT_FULL, trim, modeOf, read, write, info, engines, billing: billingCall } = window.KeduConfig

const $ = (sel) => document.querySelector(sel)
const api = $('#api')
const app = $('#app')

function paint(mode) {
  for (const b of document.querySelectorAll('#modes button')) b.classList.toggle('on', b.dataset.mode === mode)
  $('#plan').textContent = mode
  $('#dash').href = app.value + '/?view=explore'
}

async function paintPanelState() {
  const reply = await chrome.runtime.sendMessage({ kind: 'panel-state' }).catch(() => null)
  const el = $('#panelState')
  if (!reply?.at) return el.textContent = 'panel: none — the worker has seen no panel'
  const age = Math.round((reply.now - reply.at) / 1000)
  el.textContent = age < 35 ? `panel: live, beat ${age}s ago` : `panel: silent ${age}s`
}

async function load() {
  const s = { ...MODES.cloud, ...(await read()) }
  api.value = s.api
  app.value = s.app
  $('#panelOnClick').checked = Boolean(s.panelOnClick)
  paint(modeOf(s.api))
  if (s.token) {
    const who = s.handle ? s.handle.slice(0, 18) : 'your account'
    $('#who').textContent = who
    $('#whoSub').textContent = 'widgets save to your dashboard'
    $('#avatar').textContent = who[0].toUpperCase()
  }
  billing(s)
}

// Credits only mean anything on the metered cloud path; a self-hosted endpoint is unmetered
// and a missing billing service is not an error worth showing here.
async function billing(s) {
  if (!s.token) return
  const { data } = await billingCall(s.api, s.token)
  if (typeof data?.credits !== 'number') return
  $('#credits').hidden = false
  $('#creditCount').textContent = `${data.credits} left`
  $('#meterFill').style.width = `${Math.max(2, Math.min(100, (data.credits / CREDIT_FULL) * 100))}%`
}

async function save() {
  await write({ api: trim(api.value), app: trim(app.value) })
  paint(modeOf(api.value))
}

let catalogue = []
let serverModel = ''

// Which engine answers is a per-request choice the server routes; the popup only ever sends an
// id from this list, never a url.
async function loadEngines() {
  const engine = $('#engine')
  const model = $('#model')
  const saved = await chrome.storage.local.get(['engine', 'model'])
  engine.innerHTML = '<option value="">loading…</option>'
  const { data } = await engines(api.value)
  catalogue = data?.engines || []
  // An older server has no /api/engines, so it can only answer with whatever it was started
  // on. Say that plainly rather than leaving an empty box that reads as broken.
  if (!catalogue.length) {
    engine.innerHTML = '<option value="">server default (no picker)</option>'
    engine.disabled = true
    model.innerHTML = `<option value="">${serverModel || 'unknown'}</option>`
    model.disabled = true
    $('#engineNote').textContent = 'This server answers on one fixed model. Your local server can route to Spark, LM Studio and OpenRouter.'
    $('#useLocal').hidden = modeOf(api.value) === 'local'
    return
  }
  $('#useLocal').hidden = true
  engine.disabled = false
  engine.innerHTML = ''
  const { token } = await chrome.storage.local.get(['token'])
  for (const e of catalogue) {
    const o = document.createElement('option')
    o.value = e.id
    // A gate the learner only discovers after a failed generation is a gate in the wrong place.
    const tags = [!e.available && 'offline', e.auth && !token && 'sign-in required'].filter(Boolean)
    o.textContent = e.label + (tags.length ? ` · ${tags.join(' · ')}` : '')
    o.disabled = !e.available
    engine.appendChild(o)
  }
  engine.value = catalogue.some(e => e.id === saved.engine) ? saved.engine : catalogue[0].id
  fillModels(saved.model)
}

function fillModels(preferred) {
  const e = catalogue.find(x => x.id === $('#engine').value)
  const model = $('#model')
  model.innerHTML = ''
  const list = e?.models || []
  if (!list.length) {
    model.innerHTML = `<option value="">${e?.model || 'server default'}</option>`
    model.disabled = true
  } else {
    model.disabled = false
    for (const id of list) {
      const o = document.createElement('option')
      o.value = id
      o.textContent = id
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
  chrome.storage.local.set({ engine: $('#engine').value, model: model.value })
}

$('#useLocal').addEventListener('click', async () => {
  api.value = MODES.local.api
  app.value = MODES.local.app
  await save()
  await check()
  loadEngines()
})

$('#engine').addEventListener('change', () => fillModels(''))
$('#model').addEventListener('change', () => chrome.storage.local.set({ model: $('#model').value }))
$('#panelOnClick').addEventListener('change', () =>
  chrome.storage.local.set({ panelOnClick: $('#panelOnClick').checked }))

async function check() {
  const status = $('#status')
  status.textContent = 'checking…'
  status.className = 'mono faint'
  const { ok, status: code, data, error } = await info(api.value)
  if (!ok || !data) {
    status.textContent = `unreachable — ${error || `HTTP ${code}`}`
    status.className = 'mono bad'
    return
  }
  serverModel = data.model
  status.textContent = String(data.model).replace(/^.*\//, '').slice(0, 28)
  status.className = 'mono good'
  status.title = `${data.backend} · ${data.model}`
}

// The popup is not a page the content script can reach, so lecture actions are relayed through
// the active tab and the popup closes to get out of the way. The panel toggle goes through the
// worker too: open/close and the theater transitions all live there.
async function onTab(act) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  if (act !== 'panel') {
    await chrome.tabs.sendMessage(tab?.id, { kind: 'invoke', act }).catch(() => {})
    window.close()
    return
  }
  const reply = await chrome.runtime.sendMessage({ kind: 'panel', toggle: true, tabId: tab?.id }).catch(() => null)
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

for (const b of document.querySelectorAll('#modes button')) {
  b.addEventListener('click', async () => {
    const preset = MODES[b.dataset.mode]
    api.value = preset.api
    app.value = preset.app
    await save()
    await check()
    loadEngines()
  })
}
for (const b of document.querySelectorAll('[data-act]')) {
  b.addEventListener('click', () => onTab(b.dataset.act))
}
for (const b of document.querySelectorAll('[data-open]')) {
  b.addEventListener('click', () => {
    chrome.tabs.create({ url: app.value.replace(/\/$/, '') + b.dataset.open })
    window.close()
  })
}
for (const el of [api, app]) el.addEventListener('change', async () => {
  await save()
  await check()
  loadEngines()
})

load().then(paintPanelState).then(check).then(loadEngines)
