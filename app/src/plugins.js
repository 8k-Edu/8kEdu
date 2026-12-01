// Third-party widget kinds. The contract is docs/plugin-api/: a manifest names the kinds a
// plugin renders and an HTML entry for each; the app shows that entry in an iframe sandboxed
// to allow-scripts only, so plugin code never runs with the app's origin. Manifests load only
// from the operator's allowlist (VITE_KEDU_PLUGINS), never from a URL in a link.

export const KIND = /^[a-z][a-z0-9_]{1,39}$/
const NAME = /^[a-z0-9][a-z0-9-]{0,63}$/
const MAX_WIDGETS = 32
// A plugin author's own dev server; nothing on a loopback address is reachable by anyone else.
const LOOPBACK = /^(localhost|127\.0\.0\.1|\[::1\]|[\w-]+\.localhost)$/
export const HEIGHT = { min: 80, max: 1200, default: 320 }

export function parseAllowlist(raw) {
  return String(raw || '').split(/[\s,]+/).map(s => s.trim()).filter(Boolean)
}

const clampHeight = (h) => {
  const n = Number(h)
  return Number.isFinite(n) ? Math.min(HEIGHT.max, Math.max(HEIGHT.min, Math.round(n))) : HEIGHT.default
}

// Throws with a reason on anything outside the contract; returns the widgets with absolute
// entry URLs. `appOrigin` is where the app is served; http is accepted only there or on loopback.
export function validateManifest(manifest, manifestUrl, { appOrigin, builtins = [] }) {
  const where = new URL(manifestUrl, appOrigin)
  const loopback = where.protocol === 'http:' && LOOPBACK.test(where.hostname)
  if (where.protocol !== 'https:' && where.origin !== appOrigin && !loopback) {
    throw new Error(`manifest must be https or same-origin: ${where.href}`)
  }
  if (!manifest || typeof manifest !== 'object') throw new Error('manifest is not an object')
  if (!NAME.test(manifest.name || '')) throw new Error(`bad plugin name: ${manifest.name}`)
  if (typeof manifest.version !== 'string' || !manifest.version) throw new Error('missing version')
  const widgets = manifest.widgets
  if (!Array.isArray(widgets) || !widgets.length || widgets.length > MAX_WIDGETS) {
    throw new Error(`widgets must list 1–${MAX_WIDGETS} kinds`)
  }
  return widgets.map((w) => {
    if (!KIND.test(w?.kind || '')) throw new Error(`bad widget kind: ${w?.kind}`)
    if (builtins.includes(w.kind)) throw new Error(`${w.kind} is built in and cannot be replaced`)
    if (typeof w.entry !== 'string' || !w.entry) throw new Error(`${w.kind} has no entry`)
    const entry = new URL(w.entry, where)
    // Same origin as the manifest, so allowlisting a manifest is allowlisting all it loads.
    if (entry.origin !== where.origin) throw new Error(`${w.kind} entry leaves the manifest's origin`)
    return { kind: w.kind, entry: entry.href, title: String(w.title || w.kind), height: clampHeight(w.height),
      plugin: manifest.name }
  })
}

// A message from the plugin frame, reduced to what the host acts on, or null.
export function readPluginMessage(data) {
  if (!data || typeof data !== 'object') return null
  if (data.type === 'kedu:ready') return { type: 'ready' }
  if (data.type === 'kedu:resize') return { type: 'resize', height: clampHeight(data.height) }
  if (data.type === 'kedu:state' && data.state && typeof data.state === 'object' && !Array.isArray(data.state)) {
    return { type: 'state', state: data.state }
  }
  return null
}

export function createRegistry() {
  const kinds = new Map()
  const listeners = new Set()
  return {
    get: (kind) => kinds.get(kind) || null,
    kinds: () => [...kinds.keys()],
    add(widgets) {
      for (const w of widgets) if (!kinds.has(w.kind)) kinds.set(w.kind, w)
      for (const fn of listeners) fn()
    },
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
  }
}

export async function loadPlugins(registry, urls, { appOrigin, builtins, fetcher = fetch, log = console.warn }) {
  await Promise.all(urls.map(async (url) => {
    try {
      const res = await fetcher(new URL(url, appOrigin).href, { credentials: 'omit' })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      registry.add(validateManifest(await res.json(), url, { appOrigin, builtins }))
    } catch (e) {
      log(`plugin manifest ${url} skipped: ${e.message}`)
    }
  }))
  return registry.kinds()
}
