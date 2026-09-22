import React, { useEffect, useRef, useState } from 'react'
import { WIDGETS } from './widgets.jsx'
import { formatTimelineTime } from './timeline.js'

export const P = import.meta.env.BASE_URL.replace(/\/$/, '')
export const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'

// `field` drives the landing's canvas backdrop, which paints its own pixels and so cannot
// read any of the colour tokens above.
export const THEMES = {
  dark: { bg: 'radial-gradient(1200px 600px at 50% -10%, #10160c 0%, #0a0d08 55%, #080a06 100%)',
    solid: '#0a0d08', panel: '#0f140b', text: '#f2f6ec', sub: '#cbd6c0', muted: '#8b9682',
    faint: '#66735b', line: '#2b3a1e', acc: '#7bd33f', accText: '#0a0d08', quote: '#0b0f08', field: false },
  light: { bg: 'radial-gradient(1200px 600px at 50% -10%, #eef4e6 0%, #f5f8f1 55%, #f7faf3 100%)',
    solid: '#f5f8f1', panel: '#ffffff', text: '#14180f', sub: '#39452f', muted: '#5c6b50',
    faint: '#8a9880', line: '#dbe4d1', acc: '#3f8f18', accText: '#ffffff', quote: '#fbfdf8', field: true },
}

export const KIND_COLOR = {
  softmax: '#ff9bce', attention: '#ffab70', matrix_mul: '#79c0ff',
  function_plot: '#56d364', notebook: '#b48eff', composite: '#79c0ff', spreadsheet: '#ffd479',
}

// App.jsx carries the only offline titles we have; there is no per-video metadata file.
export const CATALOG = [
  { id: 'kCc8FmEb1nY', title: "Let's build GPT: from scratch, in code, spelled out", channel: 'Andrej Karpathy', tag: 'AI & STEM' },
  { id: '42L1q1Z4Ojc', title: 'Multi-Head Attention Explained Visually', channel: 'VisualAI', tag: 'AI & STEM' },
  { id: '9-ODDKHRVkA', title: "The Best Scrambled Eggs You'll Ever Make", channel: 'Restaurant Technique', tag: 'How-To' },
  { id: 'BV6i8MNZ-BI', title: 'How to Buy your First House [Noob vs Pro]', channel: 'Noob vs Pro', tag: 'Real estate' },
  { id: '3FZipnSI_po', title: 'Japan Just Broke the Global Economy', channel: 'Andrei Jikh', tag: 'Fintech & markets' },
]

export const useTheme = () => {
  const [theme, setTheme] = useState(() => localStorage.getItem('8kedu-theme') || 'dark')
  useEffect(() => {
    localStorage.setItem('8kedu-theme', theme)
    document.documentElement.style.background = THEMES[theme].solid
    document.documentElement.dataset.theme = theme  // widgets.css reads this; see widgets.jsx
  }, [theme])
  return [THEMES[theme], theme, setTheme]
}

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

export const jsonOr = async (url, fallback) => {
  try {
    const r = await fetch(url)
    return r.ok ? await r.json() : fallback
  } catch { return fallback }
}

export const videoData = (id) => Promise.all([
  jsonOr(`${P}/${id}/concepts.json`, []),
  jsonOr(`${P}/${id}/chapters.json`, []),
  jsonOr(`${P}/${id}/transcript.json`, []),
]).then(([concepts, chapters, cues]) => ({
  id,
  concepts: Array.isArray(concepts) ? concepts : [],
  chapters: Array.isArray(chapters) ? chapters : [],
  cues: Array.isArray(cues) ? cues : [],
}))

export const thumb = (id) => `https://i.ytimg.com/vi/${id}/mqdefault.jpg`

export const go = (query) => {
  history.pushState({}, '', `${location.pathname}?${query}`)
  dispatchEvent(new PopStateEvent('popstate'))
}

// startAt is read through a ref so seeking within a loaded video never re-creates the player;
// only a change of videoId does, and that new player boots straight at the moment asked for.
export function useYouTube(videoId, startAt) {
  const holder = useRef(null)
  const player = useRef(null)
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
      player.current = new window.YT.Player(mount, {
        videoId,
        playerVars: { modestbranding: 1, rel: 0, start: Math.floor(start.current || 0) },
      })
    }
    if (window.YT?.Player) boot()
    else {
      const s = document.createElement('script')
      s.src = 'https://www.youtube.com/iframe_api'
      document.head.appendChild(s)
      window.onYouTubeIframeAPIReady = boot
    }
    const poll = setInterval(() => {
      const t = player.current?.getCurrentTime?.()
      if (Number.isFinite(t)) setTime(t)
    }, 500)
    return () => {
      disposed = true
      clearInterval(poll)
      try { player.current?.destroy?.() } catch { /* already torn down with its container */ }
      player.current = null
      holder.current?.replaceChildren()
    }
  }, [videoId])
  const seek = (t) => {
    player.current?.seekTo?.(t, true)
    player.current?.playVideo?.()
  }
  return { holder, time, seek }
}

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

export function Pill({ T, children, color }) {
  const c = color || T.muted
  return (
    <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
      letterSpacing: '.06em', color: c, background: `${c}1f`, borderRadius: 5, padding: '2px 7px' }}>
      {children}
    </span>
  )
}

export function StatTile({ T, label, value, sub, accent }) {
  return (
    <div style={{ flex: 1, minWidth: 150, background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '14px 16px' }}>
      <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>{label}</div>
      <div style={{ fontFamily: mono, fontSize: 30, fontWeight: 800, letterSpacing: '-.03em', color: accent || T.acc, lineHeight: 1.15, marginTop: 4 }}>{value}</div>
      <div style={{ fontSize: 11.5, color: T.muted, marginTop: 2 }}>{sub}</div>
    </div>
  )
}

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

// A malformed spec must cost one card, not the whole guide.
class WidgetBoundary extends React.Component {
  constructor(props) { super(props); this.state = { failed: false } }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (this.state.failed) return this.props.fallback
    return this.props.children
  }
}

export function LiveWidget({ T, spec, onSeek }) {
  const Kit = WIDGETS[spec.widget]
  const heavy = spec.widget === 'notebook'
  const [open, setOpen] = useState(false)
  const box = useRef(null)
  useEffect(() => {
    if (heavy || open || !box.current) return
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) setOpen(true) }, { rootMargin: '200px' })
    io.observe(box.current)
    return () => io.disconnect()
  }, [heavy, open])

  const color = KIND_COLOR[spec.widget] || T.acc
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

export function SurfaceBar({ T, theme, setTheme, onExit, crumb, right }) {
  const link = { background: T.panel, border: `1px solid ${T.line}`, color: T.text, borderRadius: 999,
    padding: '6px 12px', fontSize: 12.5, cursor: 'pointer' }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
      <button onClick={onExit} style={link}>← site</button>
      <button onClick={() => go('view=explore')} style={link}>explore</button>
      {crumb && <span style={{ fontFamily: mono, fontSize: 12, color: T.faint }}>{crumb}</span>}
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 10, alignItems: 'center' }}>
        {right}
        <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} style={link}>
          {theme === 'dark' ? '☀' : '☾'}
        </button>
      </span>
    </div>
  )
}

export { formatTimelineTime }
