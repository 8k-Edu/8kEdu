// All network lives here. YouTube's page CSP restricts connect-src, so a fetch issued from the
// content script's world can be refused; a service-worker fetch never is.
const DEFAULTS = {
  api: 'https://dev.perspectivity.co/8kedu',
  app: 'https://dev.perspectivity.co/8kedu',
}

// Sign-in and the credentials it unlocks always run against the local server: the OAuth
// redirect is loopback-only, and the session lives in that process. Which server *makes
// widgets* is a different setting entirely.
const LOCAL_API = 'http://localhost:8756'

async function ownApi() {
  const { ownApi: saved } = await chrome.storage.local.get(['ownApi'])
  return (saved || LOCAL_API).replace(/\/$/, '')
}

async function settings() {
  return { ...DEFAULTS, ...(await chrome.storage.local.get(['api', 'app', 'token', 'engine', 'model'])) }
}

async function call(path, body) {
  const { api, token } = await settings()
  const headers = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(api + path, { method: 'POST', headers, body: JSON.stringify(body) })
  if (!res.ok && res.status >= 500) throw new Error(`8kEdu API ${res.status}`)
  return res.json()
}

async function get(path) {
  const { api, token } = await settings()
  const res = await fetch(api + path, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  return res.ok ? res.json() : null
}

// json3 is the only timedtext format that survives without an XML parser in a worker. YouTube
// gates this endpoint: it answers 200 with an empty body unless the request carries a
// proof-of-origin the page does not hand out, so an empty reply is expected, not exceptional.
async function timedText(url) {
  const res = await fetch(url + '&fmt=json3')
  if (!res.ok) return []
  const body = await res.text()
  if (!body) return []
  const data = JSON.parse(body)
  return (data.events || [])
    .filter((e) => e.segs)
    .map((e) => ({
      start: (e.tStartMs || 0) / 1000,
      end: ((e.tStartMs || 0) + (e.dDurationMs || 0)) / 1000,
      text: e.segs.map((s) => s.utf8 || '').join('').replace(/\s+/g, ' ').trim(),
    }))
    .filter((c) => c.text)
}

const HANDLERS = {
  async widget(msg) {
    const { engine = '', model = '' } = await settings()
    let spec
    try {
      spec = await call('/api/frame-widget', { ...msg.payload, engine, model })
    } catch (error) {
      // The panel is watching storage, so a failure has to be published there too or it sits
      // on a spinner forever.
      await chrome.storage.local.set({ specError: String(error?.message || error) })
      throw error
    }
    if (spec?.error) await chrome.storage.local.set({ specError: spec.error })
    else if (spec) await chrome.storage.local.set({ spec, specError: '', video: msg.payload.video })
    return spec
  },
  // The server's own transcript comes first: for a processed lecture it is deduped and
  // chaptered, and it is the only path that survives YouTube gating timedtext. A lecture with
  // neither still mints widgets — the model reads the frame, and the transcript is context.
  async transcript(msg) {
    const stored = await get(`/api/transcript?video=${encodeURIComponent(msg.video)}`).catch(() => null)
    if (stored?.cues?.length) return stored.cues
    const cues = msg.url ? await timedText(msg.url).catch(() => []) : []
    if (cues.length) call('/api/transcript', { video: msg.video, cues }).catch(() => {})
    return cues
  },
  async progress(msg) {
    await chrome.storage.local.set({
      stage: msg.stage,
      capture: msg.stage === 'reading' ? (msg.preview || '') : '',
      captureRegion: Boolean(msg.region),
      specError: msg.stage === 'error' ? (msg.error || 'capture failed') : '',
    })
    return true
  },
  async lecture(msg) {
    await chrome.storage.local.set({ video: msg.video })
    return true
  },
  async session(msg) {
    await chrome.storage.local.set({
      token: msg.token || '', handle: msg.handle || '', mode: msg.mode || '',
    })
    return true
  },
  settings,
  async reachable(msg) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    const onYouTube = /^https:\/\/(www\.)?youtube\.com\/watch/.test(tab?.url || '')
    if (!tab?.id) return { onYouTube: false, alive: false }
    const alive = await chrome.tabs.sendMessage(tab.id, { kind: 'state' }).catch(() => null)
    if (!alive && onYouTube) await reviveOpenTabs()
    return { onYouTube, alive: Boolean(alive), tabId: tab.id }
  },
  async panel(msg, sender) {
    const tabId = sender.tab?.id
    if (tabId === undefined) return false
    await chrome.sidePanel.setOptions({ tabId, path: 'src/panel.html', enabled: true })
    await chrome.sidePanel.open({ tabId })
    return true
  },
  async open(msg) {
    const { app } = await settings()
    await chrome.tabs.create({ url: app + msg.path })
    return true
  },
  // Sign-in runs here rather than in the popup: clicking it opens a tab, which closes the
  // popup, so anything the popup was waiting on dies with it.
  async siwcSignIn(msg, sender) {
    const home = await ownApi()
    let started
    try {
      started = await (await fetch(home + '/api/siwc/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      })).json()
    } catch (error) {
      return { ok: false, error: `could not reach the server — ${error.message}` }
    }
    if (!started.ok) return started

    const [active] = await chrome.tabs.query({ active: true, currentWindow: true })
    // Open blank, record the tab, *then* navigate — otherwise the callback can arrive before
    // siwcAuthTab is written and the listener dismisses its own sign-in as somebody else's.
    const tab = await chrome.tabs.create({ url: 'about:blank' })
    await chrome.storage.local.set({
      siwcAuthTab: tab.id,
      siwcReturnTab: msg.returnTabId ?? sender.tab?.id ?? active?.id ?? null,
    })
    await chrome.tabs.update(tab.id, { url: started.url })
    return { ok: true }
  },
}

// Reloading or updating the extension strands every YouTube tab that was already open: the old
// content script is gone and a new one is only injected on navigation. Until the learner thinks
// to reload, the panel asks a tab that cannot answer — which read as "not a YouTube tab".
const CONTENT_SCRIPTS = ['src/page.js', 'src/content.js']

async function reviveOpenTabs() {
  let tabs = []
  try {
    tabs = await chrome.tabs.query({ url: 'https://www.youtube.com/*' })
  } catch { return }
  for (const tab of tabs) {
    if (tab.id === undefined) continue
    try {
      // Already alive? Then this is a fresh install next to a working tab; leave it be.
      const alive = await chrome.tabs.sendMessage(tab.id, { kind: 'state' }).catch(() => null)
      if (alive) continue
      await chrome.scripting.insertCSS({ target: { tabId: tab.id }, files: ['src/content.css'] })
      await chrome.scripting.executeScript({
        target: { tabId: tab.id }, files: ['src/page.js'], world: 'MAIN',
      })
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['src/content.js'] })
    } catch { /* a tab we cannot touch is not worth failing the rest for */ }
  }
}

chrome.runtime.onInstalled.addListener(reviveOpenTabs)
chrome.runtime.onStartup.addListener(reviveOpenTabs)

// The loopback callback is a dead end for the learner — the sign-in is already finished by the
// time it renders. Close it and put them back on the tab they started from.
const CALLBACK = 'http://127.0.0.1:1455/auth/callback'

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo) => {
  if (!changeInfo.url || !changeInfo.url.startsWith(CALLBACK)) return
  const { siwcAuthTab, siwcReturnTab } = await chrome.storage.local.get(
    ['siwcAuthTab', 'siwcReturnTab'])
  if (siwcAuthTab !== tabId) return  // not a sign-in this extension started

  // The server exchanged the code before serving this page, so the session is ready to adopt.
  try {
    const state = await (await fetch((await ownApi()) + '/api/siwc/status')).json()
    if (state.signed_in && state.token) {
      await chrome.storage.local.set({ token: state.token, handle: state.email || 'chatgpt' })
    }
  } catch { /* the popup will pick it up on next open */ }

  await chrome.storage.local.remove(['siwcAuthTab', 'siwcReturnTab'])
  await chrome.tabs.remove(tabId).catch(() => {})
  if (siwcReturnTab != null) await chrome.tabs.update(siwcReturnTab, { active: true }).catch(() => {})
})

chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  const handler = HANDLERS[msg?.kind]
  if (!handler) return false
  handler(msg, sender).then(
    (result) => respond({ ok: true, result }),
    (error) => respond({ ok: false, error: String(error?.message || error) }),
  )
  return true
})
