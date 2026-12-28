import type { CSSProperties, MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent } from 'react'
import { useRef } from 'react'
import {
  chapterTimelineRange,
  formatTimelineTime,
  timelinePlayheadPercent,
  timelineSeekTime,
  timelineTickAppearance,
  timelineTickPercent,
} from './timeline.js'

type Chapter = import('./api-types').Chapter
type WidgetSpec = import('./refinement.js').WidgetSpec
type Theme = import('./surface').Theme

interface TimelineProps {
  chapters?: Chapter[]
  concepts?: WidgetSpec[]
  duration?: number | null
  time?: number | null
  active?: WidgetSpec | null
  onPick?: (concept: WidgetSpec) => void
  onSeek?: (time: number) => void
  variant?: 'page' | 'player'
  typeIcons?: Record<string, string>
  typeColors?: Record<string, string>
  theme?: Theme | null
}

export function Timeline({
  chapters = [],
  concepts = [],
  duration,
  time,
  active,
  onPick,
  onSeek,
  variant = 'page',
  typeIcons = {},
  typeColors = {},
  theme,
}: TimelineProps) {
  const dragging = useRef(false)
  const playhead = timelinePlayheadPercent(time, duration)
  const playerVariant = variant === 'player'
  const track: CSSProperties = playerVariant
    ? { background: 'rgba(255,255,255,.18)', border: '1px solid rgba(255,255,255,.28)' }
    : theme
      ? { background: theme.panel, border: `1px solid ${theme.line}` }
      : { background: 'linear-gradient(180deg, #161b22, #10141a)', border: '1px solid #30363d' }
  const cap = theme?.faint ?? '#6e7681'
  const pickNearest = (e: ReactMouseEvent<HTMLDivElement>) => {
    if (!onPick) return
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const pct = ((e.clientX - rect.left) / rect.width) * 100
    let best: WidgetSpec | null = null
    let bestDist = Infinity
    for (const concept of concepts) {
      const left = timelineTickPercent(concept.time, duration)
      if (left == null) continue
      const dist = Math.abs(left - pct)
      if (dist < bestDist) { bestDist = dist; best = concept }
    }
    if (best && bestDist <= Math.max(2, (10 / rect.width) * 100)) onPick(best)
  }
  const seekAt = (clientX: number, target: HTMLDivElement) => {
    if (!onSeek) return
    const next = timelineSeekTime(clientX, target.getBoundingClientRect(), duration)
    if (next != null) onSeek(next)
  }
  const onPlotPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!onSeek) return
    const target = e.target instanceof Element ? e.target : null
    if (target?.closest('[data-timeline-tick]')) return
    e.preventDefault()
    dragging.current = true
    try { e.currentTarget.setPointerCapture(e.pointerId) } catch { /* ignore */ }
    seekAt(e.clientX, e.currentTarget)
  }
  const onPlotPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    seekAt(e.clientX, e.currentTarget)
  }
  const endDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
    } catch { /* ignore */ }
  }

  return (
    <div data-timeline-track data-timeline-variant={variant} style={{
      position: 'relative', height: playerVariant ? 28 : 30, marginTop: playerVariant ? 0 : 10, ...track,
      borderRadius: 999, overflow: 'hidden', flexShrink: 0,
    }}>
      <div data-timeline-plot
        role={onSeek ? 'slider' : undefined}
        aria-label={onSeek ? 'Seek video' : undefined}
        aria-valuemin={onSeek ? 0 : undefined}
        aria-valuemax={onSeek && duration && duration > 0 ? Math.floor(duration) : undefined}
        aria-valuenow={onSeek && time != null ? Math.floor(time) : undefined}
        tabIndex={onSeek ? 0 : undefined}
        onClick={onSeek ? undefined : pickNearest}
        onPointerDown={onPlotPointerDown}
        onPointerMove={onPlotPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onLostPointerCapture={() => { dragging.current = false }}
        style={{
          position: 'absolute', inset: '0 8px',
          cursor: onSeek || onPick ? 'pointer' : undefined,
          touchAction: onSeek ? 'none' : undefined,
        }}>
        {playerVariant && playhead != null && (
          <div data-timeline-progress style={{
            position: 'absolute', left: 0, top: 0, bottom: 0, width: `${playhead}%`,
            background: 'rgba(255,255,255,.28)', pointerEvents: 'none', zIndex: 1,
          }} />
        )}
        {chapters.map((chapter, index) => {
          if (index % 2 === 0) return null
          const range = chapterTimelineRange(chapter, duration)
          if (!range) return null
          return (
            <div key={index} data-timeline-chapter style={{
              position: 'absolute', top: 0, bottom: 0,
              left: `${range.left}%`, width: `${range.width}%`,
              background: '#ffffff05', pointerEvents: 'none',
            }} />
          )
        })}
        <div data-timeline-cap="start" style={{
          position: 'absolute', left: 0, top: 5, bottom: 5, width: 1,
          background: cap, opacity: 0.8, pointerEvents: 'none', zIndex: 1,
        }} />
        <div data-timeline-cap="end" style={{
          position: 'absolute', right: 0, top: 5, bottom: 5, width: 1,
          background: cap, opacity: 0.8, pointerEvents: 'none', zIndex: 1,
        }} />
        {concepts.map((concept, index) => {
          const left = timelineTickPercent(concept.time, duration)
          if (left == null) return null
          const isActive = concept === active
          const appearance = timelineTickAppearance(concept, isActive, typeColors)
          return (
            <button key={`${concept.time}-${index}`} data-timeline-tick
              data-timeline-percent={left} data-timeline-active={isActive || undefined}
              className="tl-tick"
              title={`${concept.title} · ${typeIcons[concept.widget] ?? ''}`}
              aria-label={`Jump to ${concept.title ?? 'widget'} at ${formatTimelineTime(concept.time)}`}
              onClick={(e) => { e.stopPropagation(); onPick?.(concept) }}
              style={{
                position: 'absolute', left: `${left}%`, top: 0, bottom: 0, width: 20,
                border: 'none', padding: 0, background: 'transparent',
                transform: 'translateX(-50%)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 2,
              }}>
              <span style={{
                width: 4, borderRadius: 99,
                height: isActive ? 22 : concept.user_made ? 18 : 13,
                background: appearance.background,
                opacity: isActive ? 1 : 0.65,
                boxShadow: appearance.boxShadow,
                transition: 'height .15s, opacity .15s', pointerEvents: 'none',
              }} />
            </button>
          )
        })}
        {playhead != null && (
          <div data-timeline-playhead data-timeline-percent={playhead} style={{
            position: 'absolute', left: `${playhead}%`, top: 0, bottom: 0, width: 2,
            background: '#f85149', boxShadow: '0 0 6px #f8514988',
            transform: 'translateX(-50%)', pointerEvents: 'none', zIndex: 3,
          }} />
        )}
      </div>
    </div>
  )
}
