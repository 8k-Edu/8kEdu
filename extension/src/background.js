// @ts-check
// All network lives here. YouTube's page CSP restricts connect-src, so a fetch issued from the
// content script's world can be refused; a service-worker fetch never is.
/**
 * @param {unknown} error
 * @returns {string}
 */
const failureText = (error) => String(/** @type {{ message?: unknown }} */ (error)?.message || error)

const DEFAULTS = {
  api: 'https://dev.perspectivity.co/8kedu',
  app: 'https://8kedu.com',
}

// The dashboard has two homes and the link has to pick the live one: this machine if something
// is serving there, otherwise the hosted site. Vite's port follows the branch (5173 here, 5174
// on a dev checkout) and a stored address goes stale the moment someone switches branches or
// stops the dev server, so the ports are probed on every ask rather than read out of storage.
const HOSTED_APP = 'https://8kedu.com'
const APP_PORTS = ['http://localhost:5173', 'http://localhost:5174']
// Only a loopback address is worth probing. A stored remote one — an old install still holding
// the previous hosted URL, which does still answer — would otherwise win the fallback and send
// the learner somewhere they did not choose.
const LOOPBACK = /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/

/**
 * @param {string | undefined} source
 * @returns {Promise<string>}
 */
async function appAddress(source) {
  if (source === 'kedu') return HOSTED_APP
  // The ports first, then a hand-set port if it is still answering. Checking the stored address
  // first would hand a link to a stale 5174 — the old default — over the 5173 actually serving.
  /** @type {KeduStorage} */
  const stored = await chrome.storage.local.get(['ownApp'])
  const { ownApp } = stored
  const own = String(ownApp || '').replace(/\/$/, '')
  const tries = [...new Set([...APP_PORTS, ...(LOOPBACK.test(own) ? [own] : [])])]
  for (const candidate of tries) {
    try {
      if ((await fetch(candidate + '/', { method: 'HEAD' })).ok) return candidate
    } catch { /* not this one */ }
  }
  // Nothing local is serving, so the hosted dashboard is the only one that will open.
  return HOSTED_APP
}

// Sign-in and the credentials it unlocks always run against the local server: the OAuth
// redirect is loopback-only, and the session lives in that process. Which server *makes
// widgets* is a different setting entirely.
const LOCAL_API = 'http://localhost:8756'

/** @returns {Promise<string>} */
async function ownApi() {
  /** @type {KeduStorage} */
  const stored = await chrome.storage.local.get(['ownApi'])
  const { ownApi: saved } = stored
  return (saved || LOCAL_API).replace(/\/$/, '')
}

/** @returns {Promise<KeduSettings>} */
async function settings() {
  /** @type {KeduStorage} */
  const held = await chrome.storage.local.get(['api', 'app', 'token', 'engine', 'model'])
  const base = held.api ? DEFAULTS : ((await defaultAddress()) || DEFAULTS)
  return { ...DEFAULTS, ...base, ...held }
}

/**
 * @param {string} path
 * @param {unknown} body
 * @returns {Promise<unknown>}
 */
async function call(path, body) {
  const { api, token } = await settings()
  /** @type {Record<string, string>} */
  const headers = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(api + path, { method: 'POST', headers, body: JSON.stringify(body) })
  if (!res.ok && res.status >= 500) throw new Error(`8kEdu API ${res.status}`)
  return res.json()
}

/**
 * @param {string} path
 * @returns {Promise<unknown>}
 */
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
/**
 * @param {string} url
 * @returns {Promise<KeduCue[]>}
 */
async function timedText(url) {
  const res = await fetch(url + '&fmt=json3')
  if (!res.ok) return []
  const body = await res.text()
  if (!body) return []
  const data = /** @type {KeduTimedText} */ (JSON.parse(body))
  return (data.events || [])
    .filter((e) => e.segs)
    .map((e) => ({
      start: (e.tStartMs || 0) / 1000,
      end: ((e.tStartMs || 0) + (e.dDurationMs || 0)) / 1000,
      text: (e.segs || []).map((s) => s.utf8 || '').join('').replace(/\s+/g, ' ').trim(),
    }))
    .filter((c) => c.text)
}

// Chrome does not persist openPanelOnActionClick across worker restarts, so reapply it on
// every wake as well as when the setting flips.
async function applyPanelBehavior() {
  /** @type {KeduStorage} */
  const stored = await chrome.storage.local.get(['panelOnClick'])
  const { panelOnClick } = stored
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

void applyPanelBehavior()
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.panelOnClick) void applyPanelBehavior()
})

// Chrome exposes no "is the panel open" query, and click-armed behavior opens the panel with
// no background event firing at all. The panel timestamps a heartbeat into session storage
// every 15s — that timestamp is the presence signal, and it survives worker restarts with no
// reconnect choreography. On teardown the panel reports itself gone, which both clears the
// signal at once and triggers the theater handback; the TTL is the safety net for a teardown
// nobody observed.
const PANEL_TTL = 35000

/** @returns {Promise<KeduPanelPresence>} */
async function panelState() {
  /** @type {KeduSessionStorage} */
  const stored = await chrome.storage.session.get(['panelBeatAt', 'panelTab'])
  const { panelBeatAt, panelTab } = stored
  return { up: Date.now() - (panelBeatAt || 0) < PANEL_TTL, tabId: panelTab ?? null }
}

// The broadcast goes first, while the panel is still alive: it hands the layout back within
// milliseconds, and zeroes its own beat. The destructive forms then just remove the shell —
// closing first would destroy the panel before it could un-theater, leaving the restore to the
// slower pagehide and sweep paths. Tab-scoped forms need a real tab id; a close requested from
// the panel itself may not have one, and disabling the default panel would unarm the icon.
/** @param {number | null | undefined} tabId */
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

void chrome.alarms.create('panel-watch', { periodInMinutes: 0.5 })
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'panel-watch') sweepPanelGone()
})

// A native icon click toggles the panel without running any extension code, and a real side
// panel does not reliably deliver its own teardown messages — so the closed side is learned
// here. onClosed fires for every close, including icon and ✕, immediately.
/**
 * @param {number | null} fallbackTab
 * @returns {Promise<void>}
 */
async function panelClosed(fallbackTab) {
  await chrome.storage.session.set({ panelBeatAt: 0 }).catch(() => {})
  /** @type {KeduSessionStorage} */
  const stored = await chrome.storage.session.get(['panelTab'])
  const { panelTab } = stored
  const at = panelTab ?? fallbackTab
  if (typeof at === 'number') chrome.tabs.sendMessage(at, { kind: 'theater', mode: 'out' }).catch(() => {})
}
chrome.sidePanel.onClosed?.addListener((info) => {
  void panelClosed(info?.tabId ?? null)
})

/** @type {KeduWorkerHandlers} */
const HANDLERS = {
  async widget(msg) {
    const { engine = '', model = '' } = await settings()
    /** @type {KeduWidgetSpec | undefined} */
    let spec
    try {
      spec = /** @type {KeduWidgetSpec} */ (await call('/api/frame-widget', { ...msg.payload, engine, model }))
    } catch (error) {
      // The panel is watching storage, so a failure has to be published there too or it sits
      // on a spinner forever.
      await chrome.storage.local.set({ specError: failureText(error) })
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
    const stored = /** @type {KeduTranscriptReply | null} */ (
      await get(`/api/transcript?video=${encodeURIComponent(msg.video)}`).catch(() => null)
    )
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
    // Opening a lecture is the moment to get its transcript: the assistant has nothing to
    // ground an answer in without one, so asking now means the first question already has
    // context. The lookup is disk → database → service, so a lecture anyone has already
    // fetched costs nothing.
    get(`/api/transcript?video=${encodeURIComponent(msg.video)}`).catch(() => {})
    return true
  },
  // Where the dashboard actually is right now; every surface asks here rather than linking to
  // its own stored copy of the address.
  async dashboard(msg) {
    return { url: await appAddress(msg?.source) }
  },
  async where() {
    /** @type {KeduSessionStorage} */
    const stored = await chrome.storage.session.get(['lectureTab'])
    const { lectureTab } = stored
    return { tabId: lectureTab ?? null }
  },
  async session(msg) {
    await chrome.storage.local.set({
      token: msg.token || '', handle: msg.handle || '', mode: msg.mode || '',
    })
    return true
  },
  settings,
  async reachable() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    const onYouTube = /^https:\/\/(www\.)?youtube\.com\/watch/.test(tab?.url || '')
    if (!tab?.id) return { onYouTube: false, alive: false }
    const alive = await chrome.tabs.sendMessage(tab.id, { kind: 'state' }).catch(() => null)
    if (!alive && onYouTube) await reviveOpenTabs()
    return { onYouTube, alive: Boolean(alive), tabId: tab.id }
  },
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
    /** @type {KeduSessionStorage} */
    const stored = await chrome.storage.session.get(['panelBeatAt'])
    const { panelBeatAt } = stored
    return { at: panelBeatAt, now: Date.now() }
  },
  async open(msg) {
    // The in-page "dashboard" button, which has no source of its own to pass.
    /** @type {KeduStorage} */
    const stored = await chrome.storage.local.get(['source'])
    const { source } = stored
    await chrome.tabs.create({ url: (await appAddress(source)) + msg.path })
    return true
  },
  // Sign-in runs here rather than in the popup: clicking it opens a tab, which closes the
  // popup, so anything the popup was waiting on dies with it.
  async siwcSignIn(msg, sender) {
    const home = await ownApi()
    /** @type {KeduSignInStart} */
    let started
    try {
      started = await (await fetch(home + '/api/siwc/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      })).json()
    } catch (error) {
      return { ok: false, error: `could not reach the server — ${/** @type {{ message?: unknown }} */ (error).message}` }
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
    await chrome.tabs.update(/** @type {number} */ (tab.id), { url: started.url })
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

// A fresh install has no stored address, and the hosted 8kEdu server is the fallback — so
// someone who has just cloned the repo and started serve.py gets a 502 from a server they were
// never trying to use. Resolve the default by asking this machine instead.
//
// Deliberately never written to storage: persisting it would race whatever sets the address
// first and could overwrite a real choice. This only decides what "unset" means.
/** @type {{ api: string } | null | undefined} */
let localDefault
/** @returns {Promise<{ api: string } | null>} */
async function defaultAddress() {
  if (localDefault !== undefined) return localDefault
  const api = 'http://localhost:8756'
  try {
    if (!(await fetch(api + '/api/info')).ok) throw new Error('not serving')
  } catch {
    localDefault = null
    return localDefault
  }
  // Only the API: where the dashboard lives is resolved per click by appAddress(), so probing
  // it here would be a fetch nobody reads and a cached answer that goes stale.
  localDefault = { api }
  return localDefault
}

chrome.runtime.onInstalled.addListener(() => { void reviveOpenTabs() })
chrome.runtime.onStartup.addListener(() => { void reviveOpenTabs() })

// The loopback callback is a dead end for the learner — the sign-in is already finished by the
// time it renders. Close it and put them back on the tab they started from.
const CALLBACK = 'http://127.0.0.1:1455/auth/callback'

// oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
chrome.tabs.onUpdated.addListener(async (tabId, changeInfo) => {
  if (!changeInfo.url || !changeInfo.url.startsWith(CALLBACK)) return
  /** @type {KeduStorage} */
  const stored = await chrome.storage.local.get(['siwcAuthTab', 'siwcReturnTab'])
  const { siwcAuthTab, siwcReturnTab } = stored
  if (siwcAuthTab !== tabId) return  // not a sign-in this extension started

  // The server exchanged the code before serving this page, so the session is ready to adopt.
  try {
    const state = /** @type {{ signed_in?: boolean; token?: string; email?: string }} */ (
      await (await fetch((await ownApi()) + '/api/siwc/status')).json()
    )
    if (state.signed_in && state.token) {
      await chrome.storage.local.set({ token: state.token, handle: state.email || 'chatgpt' })
    }
  } catch { /* the popup will pick it up on next open */ }

  await chrome.storage.local.remove(['siwcAuthTab', 'siwcReturnTab'])
  await chrome.tabs.remove(tabId).catch(() => {})
  if (siwcReturnTab != null) await chrome.tabs.update(siwcReturnTab, { active: true }).catch(() => {})
})

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  const msg = /** @type {KeduWorkerMessage | undefined} */ (message)
  if (!msg) return false
  const handler = /** @type {KeduWorkerHandler | undefined} */ (HANDLERS[msg.kind])
  if (!handler) return false
  handler(msg, sender).then(
    (result) => respond({ ok: true, result }),
    (error) => respond({ ok: false, error: failureText(error) }),
  )
  return true
})
