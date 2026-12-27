import type { ReactNode } from 'react'
import React, { useEffect, useRef, useState } from 'react'
import { useWidget } from './PluginWidget'
import { widgetColor } from './widgets'
import { Pill, mono } from './surface'
import type { Theme, TimedWidgetSpec } from './surface'
import { formatTimelineTime } from './timeline.js'

interface StampProps {
  T: Theme
  t: number
  onSeek?: (t: number) => void
  label?: string
  plain?: boolean
}

export function Stamp({ T, t, onSeek, label, plain = false }: StampProps) {
  const text = label || `[${formatTimelineTime(t)}]`
  const style = { fontFamily: mono, fontSize: 11.5, fontWeight: 700, color: T.acc, background: `${T.acc}14`,
    border: `1px solid ${T.acc}44`, borderRadius: 5, padding: '1px 6px', cursor: plain ? 'inherit' : 'pointer',
    verticalAlign: 'baseline', whiteSpace: 'nowrap' } as const
  if (plain) return <span style={style}>{text}</span>
  return (
    <button onClick={() => onSeek?.(t)} title={`seek to ${formatTimelineTime(t)}`} style={style}>
      {text}
    </button>
  )
}

interface WidgetBoundaryProps {
  children?: ReactNode
  fallback?: ReactNode
}

// A malformed spec must cost one card, not the whole guide.
class WidgetBoundary extends React.Component<WidgetBoundaryProps, { failed: boolean }> {
  constructor(props: WidgetBoundaryProps) { super(props); this.state = { failed: false } }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (this.state.failed) return this.props.fallback
    return this.props.children
  }
}

interface LiveWidgetProps {
  T: Theme
  spec: TimedWidgetSpec
  onSeek?: (t: number) => void
}

export function LiveWidget({ T, spec, onSeek }: LiveWidgetProps) {
  const Kit = useWidget(spec.widget)
  const heavy = spec.widget === 'notebook'
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (heavy || open || !box.current) return
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) setOpen(true) }, { rootMargin: '200px' })
    io.observe(box.current)
    return () => io.disconnect()
  }, [heavy, open])

  const color = widgetColor(spec.widget) || T.acc
  const shell = (body: ReactNode) => (
    <div ref={box} style={{ background: T.panel, border: `1px solid ${T.line}`, borderLeft: `3px solid ${color}`,
      borderRadius: 12, padding: 14, margin: '14px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <Pill T={T} color={color}>{spec.widget}</Pill>
        <span style={{ fontSize: 13.5, fontWeight: 700, color: T.text }}>{spec.title}</span>
        <span style={{ marginLeft: 'auto' }}><Stamp T={T} t={spec.time} onSeek={onSeek} /></span>
      </div>
      {body}
    </div>
  )

  if (!Kit) return shell(<div style={{ fontSize: 12.5, color: T.faint }}>no renderer for “{String(spec.widget)}”</div>)
  if (!open) return shell(
    <button onClick={() => setOpen(true)}
      style={{ width: '100%', padding: '18px 0', background: 'transparent', border: `1px dashed ${T.line}`,
        borderRadius: 9, color: T.muted, fontSize: 12.5, cursor: 'pointer' }}>
      {heavy ? '▶ run this notebook (loads Python in your browser)' : '▸ show widget'}
    </button>
  )
  return shell(
    <WidgetBoundary fallback={<div style={{ fontSize: 12.5, color: T.faint }}>this spec could not be rendered</div>}>
      <Kit params={spec.params || {}} />
    </WidgetBoundary>
  )
}
