// All network lives here. YouTube's page CSP restricts connect-src, so a fetch issued from the
// content script's world can be refused; a service-worker fetch never is.
const DEFAULTS = {
  api: 'https://dev.perspectivity.co/8kedu',
  app: 'https://dev.perspectivity.co/8kedu',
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
}

chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  const handler = HANDLERS[msg?.kind]
  if (!handler) return false
  handler(msg, sender).then(
    (result) => respond({ ok: true, result }),
    (error) => respond({ ok: false, error: String(error?.message || error) }),
  )
  return true
})
