// @ts-check
import React, { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { WIDGETS } from './widgets.jsx'
import { createRegistry, loadPlugins, parseAllowlist, readPluginMessage } from './plugins.js'

/** @typedef {import('./refinement.js').WidgetParams} WidgetParams */
/** @typedef {import('./plugins.js').PluginWidget} PluginRecord */
/**
 * @typedef {object} WidgetProps
 * @property {WidgetParams} [params]
 * @property {(state: Record<string, unknown>) => void} [onState]
 */
/** @typedef {import('react').ComponentType<WidgetProps> & { displayName?: string }} WidgetComponent */

const registry = createRegistry()

/** @returns {Promise<string[]>} */
export function bootPlugins() {
  const urls = parseAllowlist(import.meta.env.VITE_KEDU_PLUGINS)
  if (!urls.length) return Promise.resolve([])
  return loadPlugins(registry, urls, { appOrigin: location.origin, builtins: Object.keys(WIDGETS) })
}

const currentTheme = () => document.documentElement.dataset.theme || 'dark'

/** @param {{ plugin: PluginRecord, params?: WidgetParams, onState?: (state: Record<string, unknown>) => void }} props */
function PluginFrame({ plugin, params, onState }) {
  /** @type {import('react').RefObject<HTMLIFrameElement|null>} */
  const frame = useRef(null)
  const [height, setHeight] = useState(plugin.height)
  const init = useMemo(() => ({ type: 'kedu:init', kind: plugin.kind, params: params ?? {} }), [plugin.kind, params])
  useEffect(() => {
    const send = () => frame.current?.contentWindow?.postMessage({ ...init, theme: currentTheme() }, '*')
    /** @param {MessageEvent} e */
    const onMessage = (e) => {
      // A sandboxed frame has an opaque origin, so identity is checked by window, not origin.
      if (e.source !== frame.current?.contentWindow) return
      const msg = readPluginMessage(e.data)
      if (msg?.type === 'ready') send()
      else if (msg?.type === 'resize' && typeof msg.height === 'number') setHeight(msg.height)
      else if (msg?.type === 'state') onState?.(msg.state ?? {})
    }
    addEventListener('message', onMessage)
    send()
    return () => removeEventListener('message', onMessage)
  }, [init, onState])
  return (
    <iframe ref={frame} src={plugin.entry} title={plugin.title}
      sandbox="allow-scripts" referrerPolicy="no-referrer" loading="lazy"
      style={{ width: '100%', height, border: 0, display: 'block', background: 'transparent' }} />
  )
}

/** @type {Map<string, WidgetComponent>} */
const bound = new Map()
/** @param {PluginRecord} plugin @returns {WidgetComponent} */
const componentFor = (plugin) => {
  const existing = bound.get(plugin.kind)
  if (existing) return existing
  /** @type {WidgetComponent} */
  const Plugin = (props) => <PluginFrame plugin={plugin} {...props} />
  Plugin.displayName = `Plugin(${plugin.kind})`
  bound.set(plugin.kind, Plugin)
  return Plugin
}

/** @type {Record<string, WidgetComponent>} */
const builtins = /** @type {Record<string, WidgetComponent>} */ (/** @type {unknown} */ (WIDGETS))

// The one place a spec's `widget` kind becomes a component: built-ins first, then plugins.
/** @param {string|null|undefined} kind @returns {WidgetComponent|null} */
export function useWidget(kind) {
  const plugin = useSyncExternalStore(registry.subscribe, () => (kind ? registry.get(kind) : null), () => null)
  if (!kind) return null
  if (builtins[kind]) return builtins[kind]
  return plugin ? componentFor(plugin) : null
}
