import type { CSSProperties, Dispatch, ReactNode, RefObject, SetStateAction } from 'react'
import React, { useEffect, useRef, useState } from 'react'
import { useWidget } from './PluginWidget'
import { widgetColor } from './widgets'
import { formatTimelineTime } from './timeline.js'
import { appRoot } from './route.js'
import { railMode } from './nav.js'

type WidgetSpec = import('./refinement.js').WidgetSpec
type Concept = import('./api-types').Concept
type Chapter = import('./api-types').Chapter
type TranscriptCue = import('./api-types').TranscriptCue

export type ThemeName = 'dark' | 'light'

export interface Theme {
  bg: string
  solid: string
  panel: string
  text: string
  sub: string
  muted: string
  faint: string
  line: string
  acc: string
  accText: string
  quote: string
  field: boolean
}

export interface CatalogEntry {
  id: string
  title: string
  channel: string
  tag: string
}

export const P = import.meta.env.BASE_URL.replace(/\/$/, '')
export const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'

// `field` drives the landing's canvas backdrop, which paints its own pixels and so cannot
// read any of the colour tokens above.
export const THEMES: Record<ThemeName, Theme> = {
  dark: { bg: 'radial-gradient(1200px 600px at 50% -10%, #10160c 0%, #0a0d08 55%, #080a06 100%)',
    solid: '#0a0d08', panel: '#0f140b', text: '#f2f6ec', sub: '#cbd6c0', muted: '#8b9682',
    faint: '#839078', line: '#2b3a1e', acc: '#7bd33f', accText: '#0a0d08', quote: '#0b0f08', field: false },
  light: { bg: 'radial-gradient(1200px 600px at 50% -10%, #eef4e6 0%, #f5f8f1 55%, #f7faf3 100%)',
    solid: '#f5f8f1', panel: '#ffffff', text: '#14180f', sub: '#39452f', muted: '#5c6b50',
    faint: '#6b7a5e', line: '#dbe4d1', acc: '#3f8f18', accText: '#ffffff', quote: '#fbfdf8', field: true },
}

// App.tsx carries the only offline titles we have; there is no per-video metadata file.
export const CATALOG: CatalogEntry[] = [
  { id: 'kCc8FmEb1nY', title: "Let's build GPT: from scratch, in code, spelled out", channel: 'Andrej Karpathy', tag: 'AI & STEM' },
]

const storedTheme = (): ThemeName => localStorage.getItem('8kedu-theme') === 'light' ? 'light' : 'dark'

export const useTheme = (): [Theme, ThemeName, Dispatch<SetStateAction<ThemeName>>] => {
  const [theme, setTheme] = useState<ThemeName>(storedTheme)
  useEffect(() => {
    localStorage.setItem('8kedu-theme', theme)
    document.documentElement.style.background = THEMES[theme].solid
    document.documentElement.dataset.theme = theme  // widgets.css reads this; see widgets.tsx
  }, [theme])
  return [THEMES[theme], theme, setTheme]
}

export function useNarrow(max = 900): boolean {
  const [narrow, setNarrow] = useState(() => window.innerWidth < max)
  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${max}px)`)
    const sync = () => setNarrow(mq.matches)
    sync()
    mq.addEventListener('change', sync)
    return () => mq.removeEventListener('change', sync)
  }, [max])
  return narrow
}

export function useRailMode(): 'sheet' | 'float' | 'dock' {
  const [mode, setMode] = useState(() => railMode(window.innerWidth))
  useEffect(() => {
    const sync = () => setMode(railMode(window.innerWidth))
    sync()
    addEventListener('resize', sync)
    return () => removeEventListener('resize', sync)
  }, [])
  return mode
}

export const jsonOr = async <T,>(url: string, fallback: T): Promise<T> => {
  try {
    const r = await fetch(url)
    return r.ok ? (await r.json()) as T : fallback
  } catch { return fallback }
}

export interface VideoData {
  id: string
  concepts: Concept[]
  chapters: Chapter[]
  cues: TranscriptCue[]
}

export const videoData = (id: string): Promise<VideoData> => Promise.all([
  jsonOr<Concept[]>(`${P}/${id}/concepts.json`, []),
  jsonOr<Chapter[]>(`${P}/${id}/chapters.json`, []),
  jsonOr<TranscriptCue[]>(`${P}/${id}/transcript.json`, []),
]).then(([concepts, chapters, cues]) => ({
  id,
  concepts: Array.isArray(concepts) ? concepts : [],
  chapters: Array.isArray(chapters) ? chapters : [],
  cues: Array.isArray(cues) ? cues : [],
}))

// A lecture id can arrive straight from `?v=`, so it is encoded before it becomes part of a URL.
export const thumb = (id: string): string => `https://i.ytimg.com/vi/${encodeURIComponent(id)}/mqdefault.jpg`
export const watchUrl = (id: string): string => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`

export const go = (query: string): void => {
  history.pushState({}, '', `${appRoot(location.pathname)}?${query}`)
  dispatchEvent(new PopStateEvent('popstate'))
}

export const browserFollowerId = (): string => {
  try {
    let id = localStorage.getItem('kedu.follower')
    if (!id) {
      id = `b${Math.random().toString(36).slice(2, 12)}${Date.now().toString(36)}`
      localStorage.setItem('kedu.follower', id)
    }
    return id
  } catch { return '' }
}

export const copyText = async (text: string): Promise<boolean> => {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch { /* fall through to the legacy path */ }
  try {
    const el = document.createElement('textarea')
    el.value = text
    el.style.position = 'fixed'
    el.style.opacity = '0'
    document.body.appendChild(el)
    el.select()
    const ok = typeof document.execCommand === 'function' && document.execCommand('copy')
    el.remove()
    return ok
  } catch { return false }
}

export interface YouTubePlayer {
  getCurrentTime?: () => number
  seekTo?: (seconds: number, allowSeekAhead?: boolean) => void
  playVideo?: () => void
  destroy?: () => void
}

export interface YouTubeApi {
  Player: new (element: HTMLElement, options: { videoId: string, playerVars?: Record<string, number> }) => YouTubePlayer
}

// startAt is read through a ref so seeking within a loaded video never re-creates the player;
// only a change of videoId does, and that new player boots straight at the moment asked for.
export function useYouTube(
  videoId: string | null | undefined,
  startAt: number | null | undefined,
): { holder: RefObject<HTMLDivElement | null>, time: number, seek: (t: number) => void } {
  // The iframe API mounts itself on window, which the DOM lib does not declare.
  const yt = window as Window & { YT?: YouTubeApi, onYouTubeIframeAPIReady?: () => void }
  const holder = useRef<HTMLDivElement | null>(null)
  const player = useRef<YouTubePlayer | null>(null)
  const start = useRef(startAt)
  start.current = startAt
  const [time, setTime] = useState(0)
  useEffect(() => {
    if (!videoId) return undefined
    let disposed = false
    // YT.Player replaces the element it is given with the iframe, so each boot gets a throwaway
    // child — otherwise switching videos destroys the holder and the next player has nowhere to go.
    const boot = () => {
      if (disposed || !holder.current) return
      const mount = document.createElement('div')
      mount.style.cssText = 'width:100%;height:100%'
      holder.current.replaceChildren(mount)
      const api = yt.YT as YouTubeApi
      player.current = new api.Player(mount, {
        videoId,
        playerVars: { modestbranding: 1, rel: 0, start: Math.floor(start.current || 0) },
      })
    }
    if (yt.YT?.Player) boot()
    else {
      const s = document.createElement('script')
      s.src = 'https://www.youtube.com/iframe_api'
      document.head.appendChild(s)
      yt.onYouTubeIframeAPIReady = boot
    }
    const poll = setInterval(() => {
      const t = player.current?.getCurrentTime?.()
      if (typeof t === 'number' && Number.isFinite(t)) setTime(t)
    }, 500)
    return () => {
      disposed = true
      clearInterval(poll)
      try { player.current?.destroy?.() } catch { /* already torn down with its container */ }
      player.current = null
      holder.current?.replaceChildren()
    }
  }, [videoId])
  const seek = (t: number) => {
    player.current?.seekTo?.(t, true)
    player.current?.playVideo?.()
  }
  return { holder, time, seek }
}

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

interface PillProps {
  T: Theme
  children: ReactNode
  color?: string
}

export function Pill({ T, children, color }: PillProps) {
  const c = color || T.muted
  return (
    <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
      letterSpacing: '.06em', color: c, background: `${c}1f`, borderRadius: 5, padding: '2px 7px' }}>
      {children}
    </span>
  )
}

interface StatTileProps {
  T: Theme
  label: ReactNode
  value: ReactNode
  sub?: ReactNode
  accent?: string
}

export function StatTile({ T, label, value, sub, accent }: StatTileProps) {
  return (
    <div style={{ flex: 1, minWidth: 150, background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '14px 16px' }}>
      <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>{label}</div>
      <div style={{ fontFamily: mono, fontSize: 30, fontWeight: 800, letterSpacing: '-.03em', color: accent || T.acc, lineHeight: 1.15, marginTop: 4 }}>{value}</div>
      <div style={{ fontSize: 11.5, color: T.muted, marginTop: 2 }}>{sub}</div>
    </div>
  )
}

export function KitStyles({ acc }: { acc: string }) {
  return <style>{`
    @keyframes eduGlow{0%,100%{opacity:.55}50%{opacity:1}}
    input:focus{box-shadow:0 0 0 3px ${acc}44;transition:box-shadow .15s ease}
    .edu-card{transition:transform .18s ease,border-color .18s ease,box-shadow .18s ease}
    .edu-card:hover{transform:translateY(-3px);border-color:${acc}99;box-shadow:0 12px 34px -14px ${acc}66}
    .edu-open{transition:transform .12s ease,filter .18s ease}
    .edu-open:hover{filter:brightness(1.06)}.edu-open:active{transform:scale(.97)}
    .edu-in:focus{outline:2px solid ${acc};outline-offset:1px}
    .edu-pulse{animation:eduGlow 2.4s ease-in-out infinite}
    @media (prefers-reduced-motion:reduce){.edu-pulse{animation:none}}
  `}</style>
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

export type TimedWidgetSpec = WidgetSpec & { time: number }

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

interface SurfaceBarProps {
  T: Theme
  theme?: ThemeName
  setTheme?: (theme: ThemeName) => void
  onExit?: () => void
  crumb?: string
  right?: ReactNode
}

// Without onExit it is just the page's control strip: the sidebar (Sidebar.tsx) does navigation.
export function SurfaceBar({ T, theme, setTheme, onExit, crumb, right }: SurfaceBarProps) {
  const link: CSSProperties = { background: T.panel, border: `1px solid ${T.line}`, color: T.text, borderRadius: 999,
    padding: '6px 12px', fontSize: 12.5, cursor: 'pointer' }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
      {onExit && <>
        <button onClick={onExit} style={link}>← site</button>
        <button onClick={() => go('view=explore')} style={link}>explore</button>
        <button onClick={() => go('view=library')} style={link}>library</button>
      </>}
      {crumb && <span style={{ fontFamily: mono, fontSize: 12, color: T.faint }}>{crumb}</span>}
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 10, alignItems: 'center' }}>
        {right}
        {setTheme && <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} style={link}>
          {theme === 'dark' ? '☀' : '☾'}
        </button>}
      </span>
    </div>
  )
}

export { formatTimelineTime }
