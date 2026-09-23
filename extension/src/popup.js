const MODES = {
  local: { api: 'http://localhost:8756', app: 'http://localhost:5174' },
  cloud: { api: 'https://dev.perspectivity.co/8kedu', app: 'https://dev.perspectivity.co/8kedu' },
}
const CREDIT_FULL = 20

const $ = (sel) => document.querySelector(sel)
const api = $('#api')
const app = $('#app')
const modeOf = (url) => (/localhost|127\.0\.0\.1/.test(url) ? 'local' : 'cloud')

function paint(mode) {
  for (const b of document.querySelectorAll('#modes button')) b.classList.toggle('on', b.dataset.mode === mode)
  $('#plan').textContent = mode
  $('#dash').href = app.value + '/?view=explore'
}

async function load() {
  const s = { ...MODES.cloud, ...(await chrome.storage.local.get(['api', 'app', 'token', 'handle'])) }
  api.value = s.api
  app.value = s.app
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
  try {
    const r = await fetch(s.api.replace(/\/$/, '') + '/api/billing', {
      headers: { Authorization: `Bearer ${s.token}` },
    })
    const b = await r.json()
    if (typeof b.credits !== 'number') return
    $('#credits').hidden = false
    $('#creditCount').textContent = `${b.credits} left`
    $('#meterFill').style.width = `${Math.max(2, Math.min(100, (b.credits / CREDIT_FULL) * 100))}%`
  } catch { /* offline is not a billing state */ }
}

async function save() {
  await chrome.storage.local.set({
    api: api.value.replace(/\/$/, ''),
    app: app.value.replace(/\/$/, ''),
  })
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
  try {
    const r = await fetch(api.value.replace(/\/$/, '') + '/api/engines')
    catalogue = (await r.json()).engines || []
  } catch { catalogue = [] }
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

async function check() {
  const status = $('#status')
  status.textContent = 'checking…'
  status.className = 'mono faint'
  try {
    const res = await fetch(api.value.replace(/\/$/, '') + '/api/info')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const info = await res.json()
    serverModel = info.model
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
  if (!tab?.id) return
  if (act === 'panel') {
    await chrome.sidePanel.setOptions({ tabId: tab.id, path: 'src/panel.html', enabled: true })
    await chrome.sidePanel.open({ tabId: tab.id })
  } else {
    await chrome.tabs.sendMessage(tab.id, { kind: 'invoke', act }).catch(() => {})
  }
  window.close()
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
$('#save').addEventListener('click', async () => { await save(); await check(); loadEngines() })
$('#check').addEventListener('click', check)

load().then(check).then(loadEngines)
