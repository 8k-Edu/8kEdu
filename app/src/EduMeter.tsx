import type { CSSProperties, MouseEvent } from 'react'
import { useId } from 'react'
import { TOP_GRADE, meterInfo, normalizeTier } from './meter.js'
import { qualityPath } from './route.js'
import './EduMeter.css'

type Theme = import('./surface').Theme
type MeterSize = 'sm' | 'card' | 'lg'

const SVG_VIEW = 120
const CENTER = SVG_VIEW / 2
const RING_RADIUS = 47
const RING_STROKE = 8.4
const SEGMENT_GAP = 12
const SEGMENT_SPAN = 360 / TOP_GRADE - SEGMENT_GAP

const polar = (radius: number, deg: number): [number, number] => {
  const rad = ((deg - 90) * Math.PI) / 180
  return [CENTER + radius * Math.cos(rad), CENTER + radius * Math.sin(rad)]
}

const segmentPath = (index: number): string => {
  const start = index * (360 / TOP_GRADE) + SEGMENT_GAP / 2
  const end = start + SEGMENT_SPAN
  const [x1, y1] = polar(RING_RADIUS, start)
  const [x2, y2] = polar(RING_RADIUS, end)
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${RING_RADIUS} ${RING_RADIUS} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`
}

const SEGMENTS = Array.from({ length: TOP_GRADE }, (_, i) => segmentPath(i))
const PETAL_PATH = 'M 60 34 C 47 27 44 13 60 2 C 76 13 73 27 60 34 Z'
const PETALS = Array.from({ length: TOP_GRADE }, (_, i) => i * (360 / TOP_GRADE))

export const goQuality = (vid?: string | null): void => {
  const target = qualityPath(vid ?? undefined)
  if (`${location.pathname}${location.search}` === target) return
  history.pushState({}, '', target)
  dispatchEvent(new PopStateEvent('popstate'))
}

export interface EduMeterProps {
  value: string | number | null | undefined
  tier?: string | null
  vid?: string
  href?: string
  size?: MeterSize
  T?: Theme
}

export default function EduMeter({ value, tier, vid, href, size = 'card', T }: EduMeterProps) {
  const gradId = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const discId = `${gradId}disc`
  const info = meterInfo(value)
  if (!info) return null
  const resolvedTier = normalizeTier(tier, info.level) ?? info.tier
  const top = info.level === TOP_GRADE
  const target = href ?? qualityPath(vid ?? undefined)
  const customHref = href !== undefined
  const ringColour = top ? `url(#${gradId})` : info.color
  const track = T?.line ?? 'rgba(255,255,255,.14)'
  const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'
  const cssVars = {
    '--edu-meter-color': info.color,
    '--edu-meter-label': T?.muted ?? '#8b9682',
    '--edu-meter-strong': T?.text ?? '#f2f6ec',
  } as CSSProperties
  const label = `EDU-METER ${info.label}, ${resolvedTier} tier`
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (customHref) return
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    goQuality(vid)
  }
  return (
    <a href={target} onClick={onClick} aria-label={label} title={label} data-edu-meter={info.label}
      className={`edu-meter edu-meter--${size} edu-meter--${info.level}k${top ? ' edu-meter--top' : ''}`}
      style={cssVars}>
      <span className="edu-meter__dial">
        {top && <span className="edu-meter__halo" aria-hidden="true" />}
        <svg className="edu-meter__svg" viewBox={`0 0 ${SVG_VIEW} ${SVG_VIEW}`} aria-hidden="true" focusable="false">
          <defs>
            <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#ffd45e" />
              <stop offset="48%" stopColor="#ffb347" />
              <stop offset="100%" stopColor="#4fe3ff" />
            </linearGradient>
            <radialGradient id={discId} cx="50%" cy="36%" r="72%">
              <stop offset="0%" stopColor="#1b2315" />
              <stop offset="68%" stopColor="#0b0f08" />
              <stop offset="100%" stopColor="#050704" />
            </radialGradient>
          </defs>
          {top ? (
            <g className="edu-meter__petals">
              {PETALS.map(angle => (
                <path key={angle} d={PETAL_PATH} fill={`url(#${gradId})`} stroke="rgba(255,255,255,.28)"
                  strokeWidth="0.9" transform={`rotate(${angle} ${CENTER} ${CENTER})`} />
              ))}
            </g>
          ) : SEGMENTS.map((d, i) => {
            const on = i < info.level
            return (
              <path key={i} d={d} fill="none" strokeWidth={RING_STROKE} strokeLinecap="round"
                stroke={on ? ringColour : track} opacity={on ? 1 : 0.85} />
            )
          })}
          <circle cx={CENTER} cy={CENTER} r={top ? 33 : 34.5} fill={`url(#${discId})`} stroke={top ? ringColour : info.color}
            strokeWidth={top ? 1.8 : 1.2} strokeOpacity={top ? 1 : 0.45} />
          <text className="edu-meter__numeral" x={CENTER} y={size === 'sm' ? 60 : 56} textAnchor="middle"
            dominantBaseline="central" fontFamily={mono} fontWeight={800} fontSize={size === 'sm' ? 30 : 29}
            letterSpacing="-1" fill={top ? `url(#${gradId})` : info.color}>
            {info.label}
          </text>
          {size !== 'sm' && (
            <text className="edu-meter__tier" x={CENTER} y={78} textAnchor="middle" dominantBaseline="central"
              fontFamily={mono} fontWeight={700} fontSize="9.5" letterSpacing="1.1"
              fill={top ? '#ffe6a3' : info.color} opacity="0.95">
              {`${resolvedTier} TIER`}
            </text>
          )}
        </svg>
        {top && <span className="edu-meter__sweep" aria-hidden="true" />}
      </span>
      <span className="edu-meter__label">EDU-METER</span>
    </a>
  )
}
