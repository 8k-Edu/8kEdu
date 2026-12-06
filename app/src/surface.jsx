// @ts-check
import React, { useEffect, useRef, useState } from 'react'
import { useWidget } from './PluginWidget.jsx'
import { formatTimelineTime } from './timeline.js'
import { appRoot } from './route.js'

/** @typedef {import('./refinement.js').WidgetSpec} WidgetSpec */
/** @typedef {import('./api-types').Concept} Concept */
/** @typedef {import('./api-types').Chapter} Chapter */
/** @typedef {import('./api-types').TranscriptCue} TranscriptCue */

/** @typedef {'dark'|'light'} ThemeName */

/**
 * @typedef {object} Theme
 * @property {string} bg
 * @property {string} solid
 * @property {string} panel
 * @property {string} text
 * @property {string} sub
 * @property {string} muted
 * @property {string} faint
 * @property {string} line
 * @property {string} acc
 * @property {string} accText
 * @property {string} quote
 * @property {boolean} field
 */

/**
 * @typedef {object} CatalogEntry
 * @property {string} id
 * @property {string} title
 * @property {string} channel
 * @property {string} tag
 */

export const P = import.meta.env.BASE_URL.replace(/\/$/, '')
export const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'

// `field` drives the landing's canvas backdrop, which paints its own pixels and so cannot
// read any of the colour tokens above.
/** @type {Record<ThemeName, Theme>} */
export const THEMES = {
  dark: { bg: 'radial-gradient(1200px 600px at 50% -10%, #10160c 0%, #0a0d08 55%, #080a06 100%)',
    solid: '#0a0d08', panel: '#0f140b', text: '#f2f6ec', sub: '#cbd6c0', muted: '#8b9682',
    faint: '#66735b', line: '#2b3a1e', acc: '#7bd33f', accText: '#0a0d08', quote: '#0b0f08', field: false },
  light: { bg: 'radial-gradient(1200px 600px at 50% -10%, #eef4e6 0%, #f5f8f1 55%, #f7faf3 100%)',
    solid: '#f5f8f1', panel: '#ffffff', text: '#14180f', sub: '#39452f', muted: '#5c6b50',
    faint: '#8a9880', line: '#dbe4d1', acc: '#3f8f18', accText: '#ffffff', quote: '#fbfdf8', field: true },
}

/** @type {Record<string, string>} */
export const KIND_COLOR = {
  softmax: '#ff9bce', attention: '#ffab70', matrix_mul: '#79c0ff',
  function_plot: '#56d364', notebook: '#b48eff', composite: '#79c0ff', spreadsheet: '#ffd479',
}

// App.jsx carries the only offline titles we have; there is no per-video metadata file.
/** @type {CatalogEntry[]} */
export const CATALOG = [
  { id: 'kCc8FmEb1nY', title: "Let's build GPT: from scratch, in code, spelled out", channel: 'Andrej Karpathy', tag: 'AI & STEM' },
]

/** @returns {ThemeName} */
const storedTheme = () => localStorage.getItem('8kedu-theme') === 'light' ? 'light' : 'dark'

/**
 * @returns {[Theme, ThemeName, import('react').Dispatch<import('react').SetStateAction<ThemeName>>]}
 */
export const useTheme = () => {
  const [theme, setTheme] = useState(storedTheme)
  useEffect(() => {
    localStorage.setItem('8kedu-theme', theme)
    document.documentElement.style.background = THEMES[theme].solid
    document.documentElement.dataset.theme = theme  // widgets.css reads this; see widgets.jsx
  }, [theme])
  return [THEMES[theme], theme, setTheme]
}

/**
 * @param {number} [max]
 * @returns {boolean}
 */
export function useNarrow(max = 900) {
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

/**
 * @template T
 * @param {string} url
 * @param {T} fallback
 * @returns {Promise<T>}
 */
export const jsonOr = async (url, fallback) => {
  try {
    const r = await fetch(url)
    return r.ok ? /** @type {T} */ (await r.json()) : fallback
  } catch { return fallback }
}

/**
 * @typedef {object} VideoData
 * @property {string} id
 * @property {Concept[]} concepts
 * @property {Chapter[]} chapters
 * @property {TranscriptCue[]} cues
 */

/**
 * @param {string} id
 * @returns {Promise<VideoData>}
 */
export const videoData = (id) => Promise.all([
  jsonOr(`${P}/${id}/concepts.json`, /** @type {Concept[]} */ ([])),
  jsonOr(`${P}/${id}/chapters.json`, /** @type {Chapter[]} */ ([])),
  jsonOr(`${P}/${id}/transcript.json`, /** @type {TranscriptCue[]} */ ([])),
]).then(([concepts, chapters, cues]) => ({
  id,
  concepts: Array.isArray(concepts) ? concepts : [],
  chapters: Array.isArray(chapters) ? chapters : [],
  cues: Array.isArray(cues) ? cues : [],
}))

/** @param {string} id */
export const thumb = (id) => `https://i.ytimg.com/vi/${id}/mqdefault.jpg`

/** @param {string} query */
export const go = (query) => {
  history.pushState({}, '', `${appRoot(location.pathname)}?${query}`)
  dispatchEvent(new PopStateEvent('popstate'))
}

/**
 * @typedef {object} YouTubePlayer
 * @property {() => number} [getCurrentTime]
 * @property {(seconds: number, allowSeekAhead?: boolean) => void} [seekTo]
 * @property {() => void} [playVideo]
 * @property {() => void} [destroy]
 */

/**
 * @typedef {object} YouTubeApi
 * @property {new (element: HTMLElement, options: { videoId: string, playerVars?: Record<string, number> }) => YouTubePlayer} Player
 */

// startAt is read through a ref so seeking within a loaded video never re-creates the player;
// only a change of videoId does, and that new player boots straight at the moment asked for.
/**
 * @param {string|null|undefined} videoId
 * @param {number|null|undefined} startAt
 * @returns {{ holder: import('react').RefObject<HTMLDivElement|null>, time: number, seek: (t: number) => void }}
 */
export function useYouTube(videoId, startAt) {
  // The iframe API mounts itself on window, which the DOM lib does not declare.
  const yt = /** @type {Window & { YT?: YouTubeApi, onYouTubeIframeAPIReady?: () => void }} */ (
    /** @type {unknown} */ (window))
  const holder = useRef(/** @type {HTMLDivElement|null} */ (null))
  const player = useRef(/** @type {YouTubePlayer|null} */ (null))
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
      const api = /** @type {YouTubeApi} */ (yt.YT)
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
  /** @param {number} t */
  const seek = (t) => {
    player.current?.seekTo?.(t, true)
    player.current?.playVideo?.()
  }
  return { holder, time, seek }
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {number} props.t
 * @param {(t: number) => void} [props.onSeek]
 * @param {string} [props.label]
 */
export function Stamp({ T, t, onSeek, label }) {
  const text = label || `[${formatTimelineTime(t)}]`
  return (
    <button onClick={() => onSeek?.(t)} title={`seek to ${formatTimelineTime(t)}`}
      style={{ fontFamily: mono, fontSize: 11.5, fontWeight: 700, color: T.acc, background: `${T.acc}14`,
        border: `1px solid ${T.acc}44`, borderRadius: 5, padding: '1px 6px', cursor: 'pointer',
        verticalAlign: 'baseline', whiteSpace: 'nowrap' }}>
      {text}
    </button>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {React.ReactNode} props.children
 * @param {string} [props.color]
 */
export function Pill({ T, children, color }) {
  const c = color || T.muted
  return (
    <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
      letterSpacing: '.06em', color: c, background: `${c}1f`, borderRadius: 5, padding: '2px 7px' }}>
      {children}
    </span>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {React.ReactNode} props.label
 * @param {React.ReactNode} props.value
 * @param {React.ReactNode} [props.sub]
 * @param {string} [props.accent]
 */
export function StatTile({ T, label, value, sub, accent }) {
  return (
    <div style={{ flex: 1, minWidth: 150, background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '14px 16px' }}>
      <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>{label}</div>
      <div style={{ fontFamily: mono, fontSize: 30, fontWeight: 800, letterSpacing: '-.03em', color: accent || T.acc, lineHeight: 1.15, marginTop: 4 }}>{value}</div>
      <div style={{ fontSize: 11.5, color: T.muted, marginTop: 2 }}>{sub}</div>
    </div>
  )
}

/** @param {{ acc: string }} props */
export function KitStyles({ acc }) {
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

/**
 * @typedef {object} WidgetBoundaryProps
 * @property {React.ReactNode} [children]
 * @property {React.ReactNode} [fallback]
 */

// A malformed spec must cost one card, not the whole guide.
/** @extends {React.Component<WidgetBoundaryProps, { failed: boolean }>} */
class WidgetBoundary extends React.Component {
  /** @param {WidgetBoundaryProps} props */
  constructor(props) { super(props); this.state = { failed: false } }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (this.state.failed) return this.props.fallback
    return this.props.children
  }
}

/** @typedef {WidgetSpec & { time: number }} TimedWidgetSpec */

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {TimedWidgetSpec} props.spec
 * @param {(t: number) => void} [props.onSeek]
 */
export function LiveWidget({ T, spec, onSeek }) {
  const Kit = useWidget(spec.widget)
  const heavy = spec.widget === 'notebook'
  const [open, setOpen] = useState(false)
  const box = useRef(/** @type {HTMLDivElement|null} */ (null))
  useEffect(() => {
    if (heavy || open || !box.current) return
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) setOpen(true) }, { rootMargin: '200px' })
    io.observe(box.current)
    return () => io.disconnect()
  }, [heavy, open])

  const color = KIND_COLOR[spec.widget] || T.acc
  /** @param {React.ReactNode} body */
  const shell = (body) => (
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

// Without onExit it is just the page's control strip: the sidebar (Sidebar.jsx) does navigation.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {ThemeName} [props.theme]
 * @param {(theme: ThemeName) => void} [props.setTheme]
 * @param {() => void} [props.onExit]
 * @param {string} [props.crumb]
 * @param {React.ReactNode} [props.right]
 */
export function SurfaceBar({ T, theme, setTheme, onExit, crumb, right }) {
  const link = { background: T.panel, border: `1px solid ${T.line}`, color: T.text, borderRadius: 999,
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
