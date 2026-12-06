// @ts-check
// Third-party widget kinds. The contract is docs/plugin-api/: a manifest names the kinds a
// plugin renders and an HTML entry for each; the app shows that entry in an iframe sandboxed
// to allow-scripts only, so plugin code never runs with the app's origin. Manifests load only
// from the operator's allowlist (VITE_KEDU_PLUGINS), never from a URL in a link.

/**
 * A widget entry as it appears in a manifest, before validation.
 * @typedef {object} ManifestWidget
 * @property {string} [kind]
 * @property {string} [entry]
 * @property {string} [title]
 * @property {number} [height]
 */

/**
 * @typedef {object} PluginManifest
 * @property {string} [name]
 * @property {string} [version]
 * @property {ManifestWidget[]} [widgets]
 */

/**
 * A validated widget, with its entry resolved to an absolute URL.
 * @typedef {object} PluginWidget
 * @property {string} kind
 * @property {string} entry
 * @property {string} title
 * @property {number} height
 * @property {string} plugin
 */

/**
 * @typedef {object} PluginRegistry
 * @property {(kind: string) => PluginWidget | null} get
 * @property {() => string[]} kinds
 * @property {(widgets: PluginWidget[]) => void} add
 * @property {(listener: () => void) => () => void} subscribe
 */

/**
 * @typedef {object} PluginMessage
 * @property {'ready' | 'resize' | 'state'} type
 * @property {number} [height]
 * @property {Record<string, unknown>} [state]
 */

/**
 * @typedef {object} LoadOptions
 * @property {string} appOrigin
 * @property {string[]} builtins
 * @property {typeof fetch} [fetcher]
 * @property {(message: string) => void} [log]
 */

export const KIND = /^[a-z][a-z0-9_]{1,39}$/
const NAME = /^[a-z0-9][a-z0-9-]{0,63}$/
const MAX_WIDGETS = 32
// A plugin author's own dev server; nothing on a loopback address is reachable by anyone else.
const LOOPBACK = /^(localhost|127\.0\.0\.1|\[::1\]|[\w-]+\.localhost)$/
export const HEIGHT = { min: 80, max: 1200, default: 320 }

/**
 * @param {string | null | undefined} raw
 * @returns {string[]}
 */
export function parseAllowlist(raw) {
  return String(raw || '').split(/[\s,]+/).map(s => s.trim()).filter(Boolean)
}

/**
 * @param {unknown} h
 * @returns {number}
 */
const clampHeight = (h) => {
  const n = Number(h)
  return Number.isFinite(n) ? Math.min(HEIGHT.max, Math.max(HEIGHT.min, Math.round(n))) : HEIGHT.default
}

// Throws with a reason on anything outside the contract; returns the widgets with absolute
// entry URLs. `appOrigin` is where the app is served; http is accepted only there or on loopback.
/**
 * @param {PluginManifest | null | undefined} manifest
 * @param {string} manifestUrl
 * @param {{ appOrigin: string, builtins?: string[] }} options
 * @returns {PluginWidget[]}
 */
export function validateManifest(manifest, manifestUrl, { appOrigin, builtins = [] }) {
  const where = new URL(manifestUrl, appOrigin)
  const loopback = where.protocol === 'http:' && LOOPBACK.test(where.hostname)
  if (where.protocol !== 'https:' && where.origin !== appOrigin && !loopback) {
    throw new Error(`manifest must be https or same-origin: ${where.href}`)
  }
  if (!manifest || typeof manifest !== 'object') throw new Error('manifest is not an object')
  const name = manifest.name || ''
  if (!NAME.test(name)) throw new Error(`bad plugin name: ${manifest.name}`)
  if (typeof manifest.version !== 'string' || !manifest.version) throw new Error('missing version')
  const widgets = manifest.widgets
  if (!Array.isArray(widgets) || !widgets.length || widgets.length > MAX_WIDGETS) {
    throw new Error(`widgets must list 1–${MAX_WIDGETS} kinds`)
  }
  return widgets.map((w) => {
    const kind = w?.kind || ''
    if (!KIND.test(kind)) throw new Error(`bad widget kind: ${w?.kind}`)
    if (builtins.includes(kind)) throw new Error(`${kind} is built in and cannot be replaced`)
    if (typeof w.entry !== 'string' || !w.entry) throw new Error(`${kind} has no entry`)
    const entry = new URL(w.entry, where)
    // Same origin as the manifest, so allowlisting a manifest is allowlisting all it loads.
    if (entry.origin !== where.origin) throw new Error(`${kind} entry leaves the manifest's origin`)
    return { kind, entry: entry.href, title: String(w.title || kind), height: clampHeight(w.height),
      plugin: name }
  })
}

// A message from the plugin frame, reduced to what the host acts on, or null.
/**
 * @param {unknown} data
 * @returns {PluginMessage | null}
 */
export function readPluginMessage(data) {
  if (!data || typeof data !== 'object') return null
  const msg = /** @type {Record<string, unknown>} */ (data)
  if (msg.type === 'kedu:ready') return { type: 'ready' }
  if (msg.type === 'kedu:resize') return { type: 'resize', height: clampHeight(msg.height) }
  if (msg.type === 'kedu:state' && msg.state && typeof msg.state === 'object' && !Array.isArray(msg.state)) {
    return { type: 'state', state: /** @type {Record<string, unknown>} */ (msg.state) }
  }
  return null
}

/**
 * @returns {PluginRegistry}
 */
export function createRegistry() {
  /** @type {Map<string, PluginWidget>} */
  const kinds = new Map()
  /** @type {Set<() => void>} */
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

/**
 * @param {PluginRegistry} registry
 * @param {string[]} urls
 * @param {LoadOptions} options
 * @returns {Promise<string[]>}
 */
export async function loadPlugins(registry, urls, { appOrigin, builtins, fetcher = fetch, log = console.warn }) {
  await Promise.all(urls.map(async (url) => {
    try {
      const res = await fetcher(new URL(url, appOrigin).href, { credentials: 'omit' })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      registry.add(validateManifest(await res.json(), url, { appOrigin, builtins }))
    } catch (e) {
      log(`plugin manifest ${url} skipped: ${e instanceof Error ? e.message : String(e)}`)
    }
  }))
  return registry.kinds()
}
