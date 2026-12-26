import type { CSSProperties, MouseEvent as ReactMouseEvent } from 'react'
import {
  chapterTimelineRange,
  formatTimelineTime,
  timelinePlayheadPercent,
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
  typeIcons = {},
  typeColors = {},
  theme,
}: TimelineProps) {
  const playhead = timelinePlayheadPercent(time, duration)
  const track: CSSProperties = theme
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

  return (
    <div data-timeline-track style={{
      position: 'relative', height: 30, marginTop: 10, ...track,
      borderRadius: 999, overflow: 'hidden',
    }}>
      <div data-timeline-plot onClick={pickNearest} style={{ position: 'absolute', inset: '0 8px', cursor: onPick ? 'pointer' : undefined }}>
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
              onClick={(e) => { if (e.detail === 0) { e.stopPropagation(); onPick?.(concept) } }}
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
