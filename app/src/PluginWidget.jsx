import React, { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { WIDGETS } from './widgets.jsx'
import { createRegistry, loadPlugins, parseAllowlist, readPluginMessage } from './plugins.js'

const registry = createRegistry()

export function bootPlugins() {
  const urls = parseAllowlist(import.meta.env.VITE_KEDU_PLUGINS)
  if (!urls.length) return Promise.resolve([])
  return loadPlugins(registry, urls, { appOrigin: location.origin, builtins: Object.keys(WIDGETS) })
}

const currentTheme = () => document.documentElement.dataset.theme || 'dark'

function PluginFrame({ plugin, params, onState }) {
  const frame = useRef(null)
  const [height, setHeight] = useState(plugin.height)
  const init = useMemo(() => ({ type: 'kedu:init', kind: plugin.kind, params: params ?? {} }), [plugin.kind, params])
  useEffect(() => {
    const send = () => frame.current?.contentWindow?.postMessage({ ...init, theme: currentTheme() }, '*')
    const onMessage = (e) => {
      // A sandboxed frame has an opaque origin, so identity is checked by window, not origin.
      if (e.source !== frame.current?.contentWindow) return
      const msg = readPluginMessage(e.data)
      if (msg?.type === 'ready') send()
      else if (msg?.type === 'resize') setHeight(msg.height)
      else if (msg?.type === 'state') onState?.(msg.state)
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

const bound = new Map()
const componentFor = (plugin) => {
  if (!bound.has(plugin.kind)) {
    const Plugin = (props) => <PluginFrame plugin={plugin} {...props} />
    Plugin.displayName = `Plugin(${plugin.kind})`
    bound.set(plugin.kind, Plugin)
  }
  return bound.get(plugin.kind)
}

// The one place a spec's `widget` kind becomes a component: built-ins first, then plugins.
export function useWidget(kind) {
  const plugin = useSyncExternalStore(registry.subscribe, () => registry.get(kind), () => null)
  if (!kind) return null
  if (WIDGETS[kind]) return WIDGETS[kind]
  return plugin ? componentFor(plugin) : null
}
