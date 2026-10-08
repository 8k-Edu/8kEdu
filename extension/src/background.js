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

// Chrome does not persist openPanelOnActionClick across worker restarts, so reapply it on
// every wake as well as when the setting flips.
async function applyPanelBehavior() {
  const { panelOnClick } = await chrome.storage.local.get(['panelOnClick'])
  await chrome.sidePanel
    .setPanelBehavior({ openPanelOnActionClick: Boolean(panelOnClick) })
    .catch((e) => console.warn('setPanelBehavior', e))
  // Native icon clicks run no extension code, and a tab whose panel was disabled by a close
  // overrides the global entry — so nothing happens when the icon is clicked on that tab.
  // Re-arm those tabs whenever icon mode flips on.
  if (panelOnClick) await rearmTabs()
}

async function rearmTabs() {
  const tabs = await chrome.tabs.query({}).catch(() => [])
  for (const tab of tabs) {
    if (tab.id === undefined) continue
    const opts = await chrome.sidePanel.getOptions?.({ tabId: tab.id }).catch(() => null)
    if (opts?.enabled === false) {
      await chrome.sidePanel.setOptions({ tabId: tab.id, path: 'src/panel.html', enabled: true }).catch(() => {})
    }
  }
}

applyPanelBehavior()
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.panelOnClick) applyPanelBehavior()
})

// Chrome exposes no "is the panel open" query, and click-armed behavior opens the panel with
// no background event firing at all. The panel timestamps a heartbeat into session storage
// every 15s — that timestamp is the presence signal, and it survives worker restarts with no
// reconnect choreography. On teardown the panel reports itself gone, which both clears the
// signal at once and triggers the theater handback; the TTL is the safety net for a teardown
// nobody observed.
const PANEL_TTL = 35000

async function panelState() {
  const { panelBeatAt, panelTab } = await chrome.storage.session.get(['panelBeatAt', 'panelTab'])
  return { up: Date.now() - (panelBeatAt || 0) < PANEL_TTL, tabId: panelTab ?? null }
}

// The broadcast goes first, while the panel is still alive: it hands the layout back within
// milliseconds, and zeroes its own beat. The destructive forms then just remove the shell —
// closing first would destroy the panel before it could un-theater, leaving the restore to the
// slower pagehide and sweep paths. Tab-scoped forms need a real tab id; a close requested from
// the panel itself may not have one, and disabling the default panel would unarm the icon.
async function closePanel(tabId) {
  await chrome.runtime.sendMessage({ cmd: 'close' }).catch(() => {})
  let windowId
  if (typeof tabId === 'number') {
    try { windowId = (await chrome.tabs.get(tabId)).windowId } catch { /* tab gone */ }
  }
  await chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  if (typeof tabId === 'number') await chrome.sidePanel.close?.({ tabId }).catch(() => {})
  // Detaching beats every other primitive: a disabled panel goes away without relying on
  // close() honoring anything, and without the panel having to window.close() itself — which
  // real side panels have been observed to ignore.
  if (typeof tabId === 'number') await chrome.sidePanel.setOptions({ tabId, enabled: false }).catch(() => {})
  if (typeof windowId === 'number') await chrome.sidePanel.close?.({ windowId }).catch(() => {})
}

// The beat has gone stale — the panel is gone and nobody downstairs handled its own teardown
// (native icon and ✕ closes drop pagehide messages on some builds). One theater handback per
// beat-death; repeating it on the live page is harmless because the page only reverts a layout
// the panel itself claimed.
function sweepPanelGone() {
  panelState().then((st) => {
    if (st.up || typeof st.tabId !== 'number') return
    chrome.tabs.sendMessage(st.tabId, { kind: 'theater', mode: 'out' }).catch(() => {})
  }).catch(() => {})
}

chrome.alarms.create('panel-watch', { periodInMinutes: 0.5 })
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'panel-watch') sweepPanelGone()
})

// A native icon click toggles the panel without running any extension code, and a real side
// panel does not reliably deliver its own teardown messages — so the closed side is learned
// here. onClosed fires for every close, including icon and ✕, immediately.
async function panelClosed(fallbackTab) {
  await chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  const { panelTab } = await chrome.storage.session.get(['panelTab'])
  const at = panelTab ?? fallbackTab
  if (typeof at === 'number') chrome.tabs.sendMessage(at, { kind: 'theater', mode: 'out' }).catch(() => {})
}
chrome.sidePanel.onClosed?.addListener((info) => {
  panelClosed(info?.tabId ?? null)
})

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
  async lecture(msg, sender) {
    // The worker also remembers which tab announced the lecture, so the panel — which has no
    // reliable tab of its own — can find the content script even when focus moved.
    if (sender.tab?.id !== undefined) await chrome.storage.session.set({ lectureTab: sender.tab.id }).catch(() => {})
    await chrome.storage.local.set({ video: msg.video })
    return true
  },
  async where() {
    const { lectureTab } = await chrome.storage.session.get(['lectureTab'])
    return { tabId: lectureTab ?? null }
  },
  async session(msg) {
    await chrome.storage.local.set({ token: msg.token || '', handle: msg.handle || '' })
    return true
  },
  settings,
  async panel(msg, sender) {
    const tabId = msg.tabId ?? sender.tab?.id
    const { up, tabId: served } = await panelState()
    // Closing needs no tab: the worker owns the close and knows which tab the panel served.
    // Opening does — sidePanel.open must be handed a tab and a live gesture.
    if (up && msg.toggle) {
      await closePanel(served ?? tabId)
      // No open-state query exists to confirm the close, but the dying panel zeroes its own
      // beat before it goes; the sweep turns that into the layout handback.
      setTimeout(sweepPanelGone, 1500)
      return { closed: true }
    }
    if (tabId === undefined) return false
    // Content-script relays often lose the user gesture (Brave rejects outright), while popup
    // relays keep it. The popup opens itself when it hears gestureless.
    try {
      await chrome.sidePanel.setOptions({ tabId, path: 'src/panel.html', enabled: true })
      await chrome.sidePanel.open({ tabId })
      return { opened: true }
    } catch {
      return { gestureless: true }
    }
  },
  async 'panel-present'() {
    await chrome.storage.session.set({ panelBeatAt: Date.now() }).catch(() => {})
    return true
  },
  async 'panel-state'() {
    const { panelBeatAt } = await chrome.storage.session.get(['panelBeatAt'])
    return { at: panelBeatAt, now: Date.now() }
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
