// @ts-check
import { useEffect, useState } from 'react'
import { useWidget } from './PluginWidget.jsx'

/** @typedef {import('./refinement.js').WidgetParams} WidgetParams */
/**
 * @typedef {object} EmbedSpec
 * @property {string} [widget]
 * @property {string} [explanation]
 * @property {WidgetParams} [params]
 */

// Chrome-free single widget, for hosts that already have their own frame around it — today the
// browser extension's side panel, which embeds this rather than shipping a second widget kit.
/** @returns {EmbedSpec|null} */
function specFromHash() {
  const m = location.hash.match(/#s=(.+)/)
  if (!m) return null
  try {
    const parsed = /** @type {unknown} */ (JSON.parse(decodeURIComponent(escape(atob(m[1])))))
    return parsed && typeof parsed === 'object' ? /** @type {EmbedSpec} */ (parsed) : null
  } catch {
    return null
  }
}

export default function EmbedView() {
  const [spec, setSpec] = useState(specFromHash)
  useEffect(() => {
    const onHash = () => setSpec(specFromHash())
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [])

  const Widget = useWidget(spec?.widget)
  /** @type {import('react').CSSProperties} */
  const shell = { padding: 14, background: '#0b0f0c', color: '#e6ebe4', minHeight: '100vh', boxSizing: 'border-box', font: '13px/1.5 system-ui, sans-serif' }

  if (!Widget || !spec) {
    return <div style={shell}>{spec ? `no widget kit for "${spec.widget}"` : 'nothing to show'}</div>
  }
  return (
    <div style={shell}>
      {spec.explanation && (
        <p style={{ margin: '0 0 12px', color: '#9fb096' }}>{spec.explanation}</p>
      )}
      <Widget key={JSON.stringify(spec.params)} params={spec.params ?? {}} onState={() => {}} />
    </div>
  )
}
