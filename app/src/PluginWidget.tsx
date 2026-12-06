import type { ComponentType, RefObject } from 'react'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { WIDGETS } from './widgets'
import { createRegistry, loadPlugins, parseAllowlist, readPluginMessage } from './plugins.js'

type WidgetParams = import('./refinement.js').WidgetParams
type PluginRecord = import('./plugins.js').PluginWidget

interface WidgetProps {
  params?: WidgetParams
  onState?: (state: Record<string, unknown>) => void
}

type WidgetComponent = ComponentType<WidgetProps> & { displayName?: string }

const registry = createRegistry()

export function bootPlugins(): Promise<string[]> {
  const urls = parseAllowlist(import.meta.env.VITE_KEDU_PLUGINS as string | undefined)
  if (!urls.length) return Promise.resolve([])
  return loadPlugins(registry, urls, { appOrigin: location.origin, builtins: Object.keys(WIDGETS) })
}

const currentTheme = () => document.documentElement.dataset.theme || 'dark'

interface PluginFrameProps {
  plugin: PluginRecord
  params?: WidgetParams
  onState?: (state: Record<string, unknown>) => void
}

function PluginFrame({ plugin, params, onState }: PluginFrameProps) {
  const frame: RefObject<HTMLIFrameElement | null> = useRef(null)
  const [height, setHeight] = useState(plugin.height)
  const init = useMemo(() => ({ type: 'kedu:init', kind: plugin.kind, params: params ?? {} }), [plugin.kind, params])
  useEffect(() => {
    const send = () => frame.current?.contentWindow?.postMessage({ ...init, theme: currentTheme() }, '*')
    const onMessage = (e: MessageEvent) => {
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

const bound = new Map<string, WidgetComponent>()
const componentFor = (plugin: PluginRecord): WidgetComponent => {
  const existing = bound.get(plugin.kind)
  if (existing) return existing
  const Plugin: WidgetComponent = (props) => <PluginFrame plugin={plugin} {...props} />
  Plugin.displayName = `Plugin(${plugin.kind})`
  bound.set(plugin.kind, Plugin)
  return Plugin
}

const builtins = WIDGETS as unknown as Record<string, WidgetComponent>

// The one place a spec's `widget` kind becomes a component: built-ins first, then plugins.
export function useWidget(kind: string | null | undefined): WidgetComponent | null {
  const plugin = useSyncExternalStore(registry.subscribe, () => (kind ? registry.get(kind) : null), () => null)
  if (!kind) return null
  if (builtins[kind]) return builtins[kind]
  return plugin ? componentFor(plugin) : null
}
