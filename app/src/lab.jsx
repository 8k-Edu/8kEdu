// @ts-check
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
// qrcode ships no type declarations and @types/qrcode is not installed.
// @ts-expect-error — see the comment above
import QRCodeModule from 'qrcode'
import { useWidget } from './PluginWidget.jsx'
import { ankiUrl, buildDeckHtml, buildMarkdown, buildNotebook, download } from './exporters.js'
import { restore, signInGuest, signOut } from './supa.js'
import { SignIn } from './SignIn.jsx'
import { ProviderPicker } from './Byok.jsx'
import { adoptChatGPTSession } from './siwc.js'
import { dataUrl, isUpload } from './uploads.js'
import { Timeline } from './Timeline.jsx'
import { conceptKey, hasTimelineDuration, latestPlayerDuration, mergeConcepts, resolveTimelineDuration } from './timeline.js'
import { buildRefinementRequest, nextRefinementRevision, widgetInstanceKey } from './refinement.js'
import { RightRail, useRailOpen } from './RightRail.jsx'
import AppShell from './Sidebar.jsx'
import { ALLOW, SOURCES, emptyHint, enginesFor } from './engines.js'
import {
  CATALOG, KIND_COLOR, P, Pill, Stamp, SurfaceBar, formatTimelineTime, go, mono, useNarrow, useTheme,
} from './surface.jsx'

/** @typedef {import('./surface.jsx').Theme} Theme */
/** @typedef {import('./api-types').Chapter} Chapter */
/** @typedef {import('./api-types').TranscriptCue} TranscriptCue */
/** @typedef {import('./api-types').TranscriptResponse} TranscriptResponse */
/** @typedef {import('./api-types').WidgetResponse} WidgetResponse */
/** @typedef {import('./api-types').Identity} Identity */
/** @typedef {import('./api-types').Me} Me */
/** @typedef {import('./api-types').UserRole} UserRole */
/** @typedef {import('./refinement.js').WidgetSpec} WidgetSpec */
/** @typedef {import('./refinement.js').WidgetParams} WidgetParams */
/** @typedef {import('./exporters.js').ExportedConcept} ExportedConcept */
/** @typedef {import('./siwc.js').ChatGPTAuth} ChatGPTSession */
/** @typedef {Identity | ChatGPTSession} LabIdentity */
/** @typedef {WidgetSpec & { time: number }} TimedWidgetSpec */

/**
 * @typedef {object} Engine
 * @property {string} id
 * @property {string} [label]
 * @property {string} [model]
 * @property {string[]} [models]
 * @property {Record<string, string>} [model_labels]
 * @property {boolean} [available]
 */

/** @typedef {{ engines?: Engine[] }} EngineCatalogue */

/**
 * @typedef {object} CloudEndpoint
 * @property {boolean} [configured]
 * @property {string} [model]
 * @property {string} [base_url]
 */

/**
 * @typedef {object} Billing
 * @property {number} [credits]
 * @property {boolean} [has_own_key]
 * @property {boolean} [is_admin]
 * @property {CloudEndpoint} [cloud_endpoint]
 */

/** @typedef {{ guest_saves?: boolean }} FeatureFlags */
/** @typedef {{ source?: string, engine?: string, model?: string }} Prefs */
/** @typedef {{ duration?: number, filename?: string }} VideoMetadata */
/** @typedef {{ mode?: string }} EngineInfo */

/**
 * @typedef {object} IngestProc
 * @property {string} [state]
 * @property {string} [step]
 * @property {string} [error]
 * @property {number} [widgets]
 * @property {boolean} [signin]
 * @property {boolean} [limit_reached]
 */

/**
 * @typedef {object} AskTarget
 * @property {string} text
 * @property {number} time
 * @property {number} x
 * @property {number} y
 */

/** @typedef {{ x: number, y: number, w: number, h: number }} RegionRect */
/** @typedef {{ x0: number, y0: number, x1: number, y1: number }} DragBox */

/**
 * @typedef {object} PlayerApi
 * @property {() => number} [getCurrentTime]
 * @property {() => number} [getDuration]
 * @property {(t: number, allowSeekAhead?: boolean) => void} [seekTo]
 * @property {() => void} [destroy]
 */

/** @typedef {{ target: PlayerApi }} PlayerEvent */

/**
 * @typedef {object} YouTubeApi
 * @property {new (element: HTMLElement, options: {
 *   videoId: string,
 *   playerVars?: Record<string, number>,
 *   events?: { onReady?: (event: PlayerEvent) => void },
 * }) => PlayerApi} Player
 */

/** @typedef {{ icon: string, label: string, tab: string, primary: string }} RoleConfig */

// The whole qrcode surface used here, typed because the package ships none.
/** @type {{ toDataURL: (text: string, options?: { width?: number, margin?: number, color?: { dark?: string, light?: string } }) => Promise<string> }} */
const QRCode = QRCodeModule

// fetch resolves on 404/500, so a rolled-back backend answering {"detail":"Not Found"} would
// otherwise flow straight into the timeline.
/**
 * @template T
 * @param {string} url
 * @param {T} fallback
 * @param {RequestInit} [init]
 * @returns {Promise<T>}
 */
const jsonOr = async (url, fallback, init) => {
  try {
    const r = await fetch(url, init)
    return r.ok ? /** @type {T} */ (await r.json()) : fallback
  } catch { return fallback }
}
/**
 * @param {string} url
 * @param {RequestInit} [init]
 * @returns {Promise<unknown[]>}
 */
const jsonArray = async (url, init) => {
  const body = await jsonOr(url, /** @type {unknown} */ ([]), init)
  return Array.isArray(body) ? body : []
}
/**
 * @template T
 * @param {Promise<T>} promise
 * @param {number} ms
 * @param {T} fallback
 * @returns {Promise<T>}
 */
const settledWithin = (promise, ms, fallback) => {
  /** @type {Promise<T>} */
  const timer = new Promise(resolve => { setTimeout(() => resolve(fallback), ms) })
  return Promise.race([promise, timer])
}

/**
 * @param {string} url
 * @param {RequestInit} [init]
 * @returns {Promise<WidgetSpec[]>}
 */
const fetchSpecs = async (url, init) => /** @type {WidgetSpec[]} */ (await jsonArray(url, init))
/**
 * @param {string} videoId
 * @param {AbortSignal} [signal]
 * @returns {Promise<WidgetSpec[]>}
 */
const fetchBaseConcepts = (videoId, signal) => fetchSpecs(dataUrl(P, videoId, 'concepts.json'), { signal })
// The static file only exists for a lecture ingest.py has processed. /api/transcript also
// collects one on demand, and without cues the assistant has nothing to ground an answer in —
// `grounded` is simply whether this array has anything in it.
/**
 * @param {string} videoId
 * @param {AbortSignal} [signal]
 * @returns {Promise<TranscriptCue[]>}
 */
async function fetchCues(videoId, signal) {
  const onDisk = /** @type {TranscriptCue[]} */ (await jsonArray(dataUrl(P, videoId, 'transcript.json'), { signal }))
  if (onDisk.length) return onDisk
  const collected = await jsonOr(
    P + `/api/transcript?video=${encodeURIComponent(videoId)}`,
    /** @type {TranscriptResponse|null} */ (null), { signal })
  return collected && Array.isArray(collected.cues) ? collected.cues : []
}
// Bounded: a backend that accepts the connection and never answers must not strand the
// caller waiting on both fetches before it can decide whether to auto-process.
// The token decides which rows come back marked as yours; without it everything reads as
// somebody else's, so the Moments filter would always be empty.
/**
 * @param {string} videoId
 * @param {AbortSignal} [signal]
 * @param {string} [token]
 * @returns {Promise<WidgetSpec[]>}
 */
const fetchSavedWidgets = (videoId, signal, token) => settledWithin(
  fetchSpecs(P + `/api/saved-widgets?video=${encodeURIComponent(videoId)}`, {
    signal, headers: token ? { Authorization: `Bearer ${token}` } : {},
  }), 8000, [])
/**
 * @param {TimedWidgetSpec[]} concepts
 * @returns {TimedWidgetSpec[]}
 */
const generatedHere = (concepts) => concepts.filter(c => c.user_made)

// Pipeline specs always carry the second they were extracted from, but WidgetSpec keeps it
// optional; the cast records that assumption for everything downstream.
/**
 * @param {WidgetSpec[]} base
 * @param {WidgetSpec[]} saved
 * @returns {TimedWidgetSpec[]}
 */
const mergeTimed = (base, saved) => /** @type {TimedWidgetSpec[]} */ (mergeConcepts(base, saved))

// exporters.js types the pipeline shape (params required, explanation required); a lab concept
// is the same data with those fields optional, so the assertion runs one way only.
/**
 * @param {TimedWidgetSpec[]} specs
 * @returns {ExportedConcept[]}
 */
const asExported = (specs) => /** @type {ExportedConcept[]} */ (specs)

// Timeline.jsx is still unchecked, so its defaulted props infer as never[]; this is the
// surface lab.jsx hands it.
/**
 * @typedef {object} TimelineProps
 * @property {Theme} theme
 * @property {Chapter[]} chapters
 * @property {TimedWidgetSpec[]} concepts
 * @property {number|null} duration
 * @property {number} time
 * @property {TimedWidgetSpec|null} active
 * @property {Record<string, string>} typeIcons
 * @property {Record<string, string>} typeColors
 * @property {(concept: TimedWidgetSpec) => void} onPick
 */

/** @type {React.ComponentType<TimelineProps>} */
const TimelineView = /** @type {React.ComponentType<TimelineProps>} */ (/** @type {unknown} */ (Timeline))

// Array.prototype.findLastIndex needs lib ES2023; the app compiles against ES2022.
/**
 * @template T
 * @param {T[]} items
 * @param {(item: T) => boolean} match
 * @returns {number}
 */
const lastIndexWhere = (items, match) => {
  for (let i = items.length - 1; i >= 0; i--) if (match(items[i])) return i
  return -1
}

/** @type {Record<string, string>} */
const TYPE_ICON = {
  matrix_mul: '✕', attention: '◧', softmax: '▮', function_plot: '∿', composite: '⧉', notebook: '🐍',
}

/** @type {Record<string, RoleConfig>} */
const ROLES = {
  student: { icon: '🎓', label: 'student', tab: 'transcript', primary: '📓 notebook' },
  teacher: { icon: '👩‍🏫', label: 'teacher', tab: 'moments', primary: '🖥 deck / pdf' },
  creator: { icon: '✍️', label: 'creator', tab: 'moments', primary: '📝 markdown' },
  researcher: { icon: '🔬', label: 'researcher', tab: 'transcript', primary: '📓 notebook' },
}

/** @type {Array<{ id: string, label: string, hint: string }>} */
const SOURCE_LIST = SOURCES

const INGESTED = CATALOG.map(v => v.id)

/** @param {unknown} obj @returns {string} */
const b64enc = (obj) => btoa(unescape(encodeURIComponent(JSON.stringify(obj))))
/** @param {string} s @returns {unknown} */
const b64dec = (s) => JSON.parse(decodeURIComponent(escape(atob(s))))

/** @returns {TimedWidgetSpec|null} */
export function specFromHash() {
  const m = location.hash.match(/#s=(.+)/)
  if (!m) return null
  try { return /** @type {TimedWidgetSpec} */ (b64dec(m[1])) } catch { return null }
}

// An uploaded file has no YouTube player, so a plain <video> stands in behind the slice of the
// YT.Player interface useYouTube relies on.
/**
 * @param {HTMLDivElement|null|undefined} holder
 * @param {string} src
 * @param {number} startAt
 * @param {(api: PlayerApi) => void} onDuration
 * @returns {PlayerApi}
 */
function fileVideoPlayer(holder, src, startAt, onDuration) {
  const video = document.createElement('video')
  Object.assign(video, { src, controls: true, preload: 'metadata', playsInline: true })
  Object.assign(video.style, { width: '100%', aspectRatio: '16 / 9', display: 'block', background: '#000' })
  /** @type {PlayerApi} */
  const api = {
    getCurrentTime: () => video.currentTime,
    getDuration: () => video.duration,
    seekTo: (t) => { video.currentTime = t },
    destroy: () => video.remove(),
  }
  video.addEventListener('loadedmetadata', () => {
    onDuration(api)
    if (startAt > 0) video.currentTime = startAt
  })
  holder?.appendChild(video)
  return api
}

/**
 * @param {string} videoId
 * @param {number} startAt
 * @returns {{
 *   holder: import('react').RefObject<HTMLDivElement|null>,
 *   time: number,
 *   seek: (t: number) => void,
 *   playerDuration: number|null,
 * }}
 */
function useYouTube(videoId, startAt) {
  // The iframe API mounts itself on window, which the DOM lib does not declare.
  const yt = /** @type {Window & { YT?: YouTubeApi, onYouTubeIframeAPIReady?: () => void }} */ (
    /** @type {unknown} */ (window))
  const holder = useRef(/** @type {HTMLDivElement|null} */ (null))
  const player = useRef(/** @type {PlayerApi|null} */ (null))
  const [time, setTime] = useState(0)
  const [playerDuration, setPlayerDuration] = useState(/** @type {number|null} */ (null))
  const playerDurationRef = useRef(/** @type {number|null} */ (null))
  useEffect(() => {
    let disposed = false
    let durationPolls = 0
    playerDurationRef.current = null
    setPlayerDuration(null)
    /** @param {PlayerApi|null|undefined} [target] */
    const readDuration = (target = player.current) => {
      const nextDuration = target?.getDuration?.()
      const currentDuration = playerDurationRef.current
      const acceptedDuration = latestPlayerDuration(currentDuration, nextDuration)
      if (acceptedDuration === currentDuration) return
      playerDurationRef.current = acceptedDuration
      setPlayerDuration(acceptedDuration)
    }
    const boot = () => {
      if (disposed || !holder.current) return
      const api = /** @type {YouTubeApi} */ (yt.YT)
      player.current = new api.Player(holder.current, {
        videoId,
        // `start` alone only takes effect once playback begins, so a paused player would sit on
        // the poster frame at 0:00. Seeking on ready moves the playhead and renders the real
        // frame, which is the point of arriving from a widget.
        playerVars: { modestbranding: 1, rel: 0, start: Math.max(0, Math.floor(startAt || 0)) },
        events: {
          onReady: (event) => {
            readDuration(event.target)
            const at = Math.max(0, Math.floor(startAt || 0))
            if (at > 0) event.target.seekTo?.(at, true)
          },
        },
      })
    }
    if (isUpload(videoId)) {
      player.current = fileVideoPlayer(holder.current, dataUrl(P, videoId, 'video'), startAt, readDuration)
    } else if (yt.YT?.Player) boot()
    else {
      const s = document.createElement('script')
      s.src = 'https://www.youtube.com/iframe_api'
      document.head.appendChild(s)
      yt.onYouTubeIframeAPIReady = boot
    }
    const poll = setInterval(() => {
      const t = player.current?.getCurrentTime?.()
      if (typeof t === 'number' && Number.isFinite(t)) setTime(t)
      durationPolls += 1
      if (!hasTimelineDuration(playerDurationRef.current) || durationPolls % 10 === 0) readDuration()
    }, 500)
    return () => {
      disposed = true
      clearInterval(poll)
      player.current?.destroy?.()
      player.current = null
    }
  }, [videoId])
  /** @param {number} t */
  const seek = (t) => player.current?.seekTo?.(t, true)
  return { holder, time, seek, playerDuration }
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} props.url
 * @param {() => void} props.onClose
 */
function ShareModal({ T, url, onClose }) {
  const [qr, setQr] = useState(/** @type {string|null} */ (null))
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    QRCode.toDataURL(url, { width: 380, margin: 1, color: { dark: '#0d1117', light: '#e6edf3' } })
      .then(setQr)
  }, [url])
  return (
    <div onClick={onClose} style={{
      position: 'fixed', inset: 0, background: 'rgba(0,0,0,.7)', display: 'flex',
      alignItems: 'center', justifyContent: 'center', zIndex: 10,
    }}>
      <div onClick={e => e.stopPropagation()} style={{
        background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 24,
        display: 'flex', flexDirection: 'column', gap: 14, alignItems: 'center', maxWidth: 460,
      }}>
        <div style={{ fontSize: 18, fontWeight: 700 }}>remix this — exact state, your phone</div>
        {qr && <img src={qr} alt="QR" style={{ borderRadius: 12, width: 320, maxWidth: '80vw' }} />}
        <button onClick={() => { navigator.clipboard.writeText(url); setCopied(true) }} style={{
          background: T.acc, color: T.accText, border: 'none',
          borderRadius: 8, padding: '10px 18px', fontSize: 14, fontWeight: 600,
        }}>{copied ? 'copied ✓' : 'copy link'}</button>
        <div style={{ fontSize: 11, color: T.muted, wordBreak: 'break-all', maxWidth: 400 }}>{url.slice(0, 90)}…</div>
      </div>
    </div>
  )
}

// ---------- transcript: reading surface AND creation surface ----------

const fmt = formatTimelineTime

/** @param {Theme} T @returns {import('react').CSSProperties} */
const chipStyle = (T) => ({
  background: `${T.acc}1f`, color: T.acc, border: `1px solid ${T.acc}44`, borderRadius: 5,
  fontSize: 11.5, fontWeight: 700, padding: '1px 6px', cursor: 'pointer',
  fontFamily: mono, fontVariantNumeric: 'tabular-nums', flexShrink: 0,
})

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {Chapter[]} props.chapters
 * @param {number} props.time
 * @param {(t: number) => void} props.seek
 */
function Chapters({ T, chapters, time, seek }) {
  const row = useRef(/** @type {HTMLDivElement|null} */ (null))
  const activeIdx = lastIndexWhere(chapters, c => c.start <= time)
  useEffect(() => {
    row.current?.querySelector(`[data-ch="${activeIdx}"]`)
      ?.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' })
  }, [activeIdx])
  return (
    <div ref={row} style={{
      display: 'flex', gap: 8, overflowX: 'auto', padding: '2px 0 8px', scrollbarWidth: 'thin',
    }}>
      {chapters.map((c, i) => (
        <button key={i} data-ch={i} onClick={() => seek(c.start)} style={{
          display: 'flex', gap: 7, alignItems: 'center', whiteSpace: 'nowrap',
          background: i === activeIdx ? `${T.acc}33` : T.panel,
          border: `1px solid ${i === activeIdx ? `${T.acc}66` : T.line}`,
          color: i === activeIdx ? T.text : T.muted,
          borderRadius: 8, padding: '5px 10px', fontSize: 12,
        }}>
          <span style={chipStyle(T)}>{fmt(c.start)}</span>
          {c.title.length > 42 ? c.title.slice(0, 40) + '…' : c.title}
        </button>
      ))}
    </div>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {TimedWidgetSpec[]} props.concepts
 * @param {Chapter[]} props.chapters
 * @param {TimedWidgetSpec|null} props.active
 * @param {(concept: TimedWidgetSpec) => void} props.onPick
 * @param {Set<number|undefined>} props.checked
 * @param {import('react').Dispatch<import('react').SetStateAction<Set<number|undefined>>>} props.setChecked
 */
function Moments({ T, concepts, chapters, active, onPick, checked, setChecked }) {
  const groups = useMemo(() => {
    const bounds = chapters.map(c => c.start)
    /** @type {Array<{ gi: number, title: string, items: TimedWidgetSpec[] }>} */
    const out = []
    concepts.forEach(c => {
      let gi = lastIndexWhere(bounds, b => b <= c.time)
      gi = Math.max(0, gi)
      if (!out.length || out[out.length - 1].gi !== gi) {
        out.push({ gi, title: chapters[gi]?.title ?? 'intro', items: [] })
      }
      out[out.length - 1].items.push(c)
    })
    return out
  }, [concepts, chapters])
  /** @param {number|undefined} t */
  const toggle = (t) => setChecked(s => {
    const next = new Set(s); next.has(t) ? next.delete(t) : next.add(t); return next
  })
  return (
    <div style={{ maxHeight: 340, overflowY: 'auto', background: T.panel, border: `1px solid ${T.line}`, borderRadius: 10, padding: '6px 8px' }}>
      {groups.map(g => (
        <div key={g.gi}>
          <div style={{ fontSize: 11, color: T.muted, textTransform: 'uppercase', letterSpacing: '.04em', padding: '8px 6px 3px' }}>{g.title}</div>
          {g.items.map(c => (
            <div key={conceptKey(c)} style={{
              display: 'flex', gap: 8, alignItems: 'center', padding: '4px 6px', borderRadius: 8,
              background: c === active ? `${T.acc}1f` : 'transparent', cursor: 'pointer',
            }}>
              <input type="checkbox" checked={checked.has(c.time)} onChange={() => toggle(c.time)}
                onClick={e => e.stopPropagation()} style={{ accentColor: T.acc }} />
              <span onClick={() => onPick(c)} style={{ display: 'flex', gap: 8, alignItems: 'center', flex: 1, minWidth: 0 }}>
                <Stamp T={T} t={c.time} onSeek={() => onPick(c)} />
                <span style={{ fontSize: 12, width: 16, textAlign: 'center', color: T.muted }}>{TYPE_ICON[c.widget] ?? '·'}</span>
                <span style={{ fontSize: 13, color: c === active ? T.text : T.sub, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {c.title}{c.user_made ? ' ✦' : ''}
                </span>
              </span>
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

// Shared with the study guide, which shows a fetched transcript the same way; there selecting a
// passage has nothing to mint into, so onAsk is optional and the hint changes with it.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {TranscriptCue[]} props.cues
 * @param {Chapter[]} [props.chapters]
 * @param {number} props.time
 * @param {(t: number) => void} props.seek
 * @param {(ask: AskTarget) => void} [props.onAsk]
 * @param {number} [props.maxHeight]
 */
export function Transcript({ T, cues, chapters = [], time, seek, onAsk, maxHeight = 300 }) {
  const box = useRef(/** @type {HTMLDivElement|null} */ (null))
  const [pinned, setPinned] = useState(true) // auto-follow playback

  // group cues into YouTube-style rows: [mm:ss chip] text — break at chapter bounds
  const rows = useMemo(() => {
    const bounds = chapters.map(c => c.start)
    /** @type {Array<{ start: number, ch: number, len: number, parts: Array<{ i: number, text: string }> }>} */
    const out = []
    /** @type {{ start: number, ch: number, len: number, parts: Array<{ i: number, text: string }> }|null} */
    let cur = null
    let nextBound = 0
    cues.forEach((c, i) => {
      while (nextBound < bounds.length && c.start >= bounds[nextBound]) nextBound++
      const chIdx = nextBound - 1
      if (!cur || cur.len > 150 || cur.ch !== chIdx) {
        cur = { start: c.start, ch: chIdx, len: 0, parts: [] }
        out.push(cur)
      }
      cur.parts.push({ i, text: c.text })
      cur.len += c.text.length + 1
    })
    return out
  }, [cues, chapters])

  const activeRow = useMemo(() => {
    let lo = 0, hi = rows.length - 1, ans = 0
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      if (rows[mid].start <= time) { ans = mid; lo = mid + 1 } else hi = mid - 1
    }
    return ans
  }, [rows, time])

  const [from, to] = [Math.max(0, activeRow - 60), Math.min(rows.length, activeRow + 120)]

  useEffect(() => {
    if (!pinned) return
    box.current?.querySelector(`[data-r="${activeRow}"]`)
      ?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [activeRow, pinned])

  const onMouseUp = () => {
    if (!onAsk) return
    const sel = window.getSelection()
    if (!sel) return
    const text = sel.toString().trim()
    if (!text || text.length < 4) return
    const node = /** @type {HTMLElement|null|undefined} */ (sel.anchorNode?.parentElement?.closest('[data-i]'))
    const i = node ? parseInt(node.dataset.i ?? '', 10) : null
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    setPinned(false)
    onAsk({ text, time: i != null ? cues[i].start : time, x: rect.left + rect.width / 2, y: rect.bottom })
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', margin: '10px 0 6px' }}>
        <span style={{ fontSize: 12, color: T.muted }}>
          {onAsk
            ? <>transcript — <b style={{ color: T.text }}>select any passage</b> to turn that moment into a widget</>
            : <>transcript — <b style={{ color: T.text }}>click a timestamp</b> to jump there; it follows the video</>}
        </span>
        {!pinned && (
          <button onClick={() => setPinned(true)} style={{
            background: 'none', border: `1px solid ${T.line}`, color: T.acc,
            borderRadius: 6, fontSize: 11, padding: '2px 8px',
          }}>↓ follow video</button>
        )}
      </div>
      {chapters.length > 0 && <Chapters T={T} chapters={chapters} time={time} seek={seek} />}
      <div ref={box} onMouseUp={onMouseUp} onWheel={() => setPinned(false)} style={{
        maxHeight, overflowY: 'auto', background: T.panel, border: `1px solid ${T.line}`,
        borderRadius: 10, padding: '8px 10px',
      }}>
        {rows.slice(from, to).map((r, j) => {
          const ri = from + j
          const isActive = ri === activeRow
          return (
            <div key={r.start} data-r={ri} style={{
              display: 'flex', gap: 10, alignItems: 'flex-start', padding: '5px 6px',
              borderRadius: 8, background: isActive ? `${T.acc}1f` : 'transparent',
            }}>
              <Stamp T={T} t={r.start} onSeek={seek} />
              <span style={{ fontSize: 13.5, lineHeight: 1.65, color: isActive ? T.text : T.sub }}>
                {r.parts.map(p => (
                  <span key={p.i} data-i={p.i}>{p.text}{' '}</span>
                ))}
              </span>
            </div>
          )
        })}
      </div>
    </div>
  )
}

// click-the-whiteboard: drag a box on the video, that region comes alive
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {(rect: RegionRect, done: () => void) => void} props.onRegion
 * @param {boolean} props.busy
 */
function TouchOverlay({ T, onRegion, busy }) {
  const box = useRef(/** @type {HTMLDivElement|null} */ (null))
  const dragRef = useRef(/** @type {DragBox|null} */ (null)) // {x0,y0,x1,y1} normalized — ref: updates synchronously
  const [, force] = useState(0)
  const rerender = () => force(n => n + 1)

  /** @param {import('react').MouseEvent<HTMLDivElement>} e @returns {[number, number]} */
  const norm = (e) => {
    const r = /** @type {HTMLDivElement} */ (box.current).getBoundingClientRect()
    return [
      Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1),
      Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1),
    ]
  }
  /** @param {import('react').MouseEvent<HTMLDivElement>} e */
  const down = (e) => {
    const [x, y] = norm(e)
    dragRef.current = { x0: x, y0: y, x1: x, y1: y }
    rerender()
  }
  /** @param {import('react').MouseEvent<HTMLDivElement>} e */
  const move = (e) => {
    if (!dragRef.current || busy) return
    const [x, y] = norm(e)
    dragRef.current = { ...dragRef.current, x1: x, y1: y }
    rerender()
  }
  const up = () => {
    const d = dragRef.current
    if (!d) return
    const rect = {
      x: Math.min(d.x0, d.x1),
      y: Math.min(d.y0, d.y1),
      w: Math.abs(d.x1 - d.x0),
      h: Math.abs(d.y1 - d.y0),
    }
    if (rect.w < 0.03 || rect.h < 0.03) { dragRef.current = null; rerender(); return }
    onRegion(rect, () => { dragRef.current = null; rerender() })
  }
  const drag = dragRef.current
  const sel = drag && {
    left: `${Math.min(drag.x0, drag.x1) * 100}%`,
    top: `${Math.min(drag.y0, drag.y1) * 100}%`,
    width: `${Math.abs(drag.x1 - drag.x0) * 100}%`,
    height: `${Math.abs(drag.y1 - drag.y0) * 100}%`,
  }
  return (
    <div ref={box} onMouseDown={down} onMouseMove={move} onMouseUp={up}
      style={{ position: 'absolute', inset: 0, zIndex: 5, cursor: 'crosshair', background: 'rgba(13,17,23,.25)' }}>
      <div style={{
        position: 'absolute', top: 8, left: '50%', transform: 'translateX(-50%)',
        background: `${T.panel}ee`, border: `1px solid ${T.acc}66`, color: T.text,
        borderRadius: 999, padding: '4px 14px', fontSize: 12, pointerEvents: 'none', whiteSpace: 'nowrap',
      }}>
        {busy ? '⚡ bringing that drawing to life…' : 'drag a box around any drawing, equation or number'}
      </div>
      {sel && (
        <div style={{
          position: 'absolute', ...sel, border: `2px solid ${T.acc}`, background: `${T.acc}22`,
          borderRadius: 6, boxShadow: busy ? `0 0 24px ${T.acc}aa` : 'none',
          animation: busy ? 'pulse 1.2s infinite' : 'none', pointerEvents: 'none',
        }} />
      )}
    </div>
  )
}


/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {AskTarget} props.ask
 * @param {() => void} props.onClose
 * @param {(intent: string) => void} props.onCreate
 * @param {boolean} props.busy
 */
function AskBox({ T, ask, onClose, onCreate, busy }) {
  const [intent, setIntent] = useState('')
  return (
    <div style={{
      position: 'fixed', left: Math.max(12, Math.min(ask.x - 190, window.innerWidth - 400)),
      top: Math.min(ask.y + 10, window.innerHeight - 220),
      width: 380, zIndex: 9, background: T.panel, border: `1px solid ${T.acc}66`,
      borderRadius: 12, padding: 14, display: 'flex', flexDirection: 'column', gap: 10,
      boxShadow: '0 8px 30px rgba(0,0,0,.5)',
    }}>
      <div style={{ fontSize: 12, color: T.muted, fontStyle: 'italic' }}>
        “{ask.text.slice(0, 140)}{ask.text.length > 140 ? '…' : ''}”
      </div>
      <input autoFocus value={intent} placeholder="what do you want to play with? (optional)"
        onChange={e => setIntent(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') onCreate(intent); if (e.key === 'Escape') onClose() }}
        style={{
          width: '100%', background: T.quote, color: T.text, border: `1px solid ${T.line}`,
          borderRadius: 8, padding: '9px 10px', fontSize: 13, textAlign: 'left',
        }} />
      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
        <button onClick={onClose} style={{ background: 'none', border: 'none', color: T.muted, fontSize: 13 }}>cancel</button>
        <button disabled={busy} onClick={() => onCreate(intent)} style={{
          background: busy ? T.line : T.acc, color: T.accText, border: 'none',
          borderRadius: 8, padding: '8px 16px', fontSize: 13, fontWeight: 600,
        }}>{busy ? 'reading that moment…' : '⚡ make it interactive'}</button>
      </div>
    </div>
  )
}

/** @param {Theme} T @returns {import('react').CSSProperties} */
const ccInput = (T) => ({ background: T.quote, border: `1px solid ${T.line}`, borderRadius: 6, color: T.text, padding: '6px 8px', fontSize: 12.5, outline: 'none', width: '100%', boxSizing: 'border-box' })

/** @param {Theme} T @returns {import('react').CSSProperties} */
const pillStyle = (T) => ({
  fontSize: 13, fontWeight: 500, border: `1px solid ${T.line}`, borderRadius: 999,
  padding: '7px 13px', cursor: 'pointer', background: 'transparent', whiteSpace: 'nowrap',
  lineHeight: 1.2,
})

// Which edge a popover hangs from depends on where its control sits: the account control is
// the leftmost in the header, so a right-anchored panel would run off the left of the screen.
/**
 * @param {Theme} T
 * @param {'left'|'right'} [align]
 * @returns {import('react').CSSProperties}
 */
const panelStyle = (T, align = 'right') => ({
  position: 'absolute', [align]: 0, top: '135%', zIndex: 30, background: T.panel,
  width: 'min(268px, calc(100vw - 24px))', maxHeight: 'min(70vh, 520px)', overflowY: 'auto',
  border: `1px solid ${T.line}`, borderRadius: 10, padding: 12, display: 'flex',
  flexDirection: 'column', gap: 9, boxShadow: '0 10px 30px #000a',
})

/** @param {Theme} T @returns {import('react').CSSProperties} */
const hint = (T) => ({ fontSize: 11, color: T.faint, lineHeight: 1.45 })

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {LabIdentity|null} props.identity
 * @param {(next: LabIdentity|null) => void} props.onIdentity
 * @param {FeatureFlags|null} props.flags
 * @param {(flags: FeatureFlags) => void} props.onFlags
 * @param {Me|null} props.me
 * @param {() => void} props.refreshMe
 * @param {() => void} props.onKeysChanged
 */
function AccountControl({ T, identity, onIdentity, flags, onFlags, me, refreshMe, onKeysChanged }) {
  const [open, setOpen] = useState(false)
  const [withEmail, setWithEmail] = useState(false)
  const [note, setNote] = useState('')
  // One ladder — guest, learner, team, admin — derived from the single account on the server.
  const role = me?.role || 'guest'
  const signedIn = role !== 'guest'
  const privileged = role === 'team' || role === 'admin'

  /** @param {boolean} guest_saves */
  const setGuestSaves = async (guest_saves) => {
    setNote('')
    const next = await fetch(P + '/api/flags', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` },
      body: JSON.stringify({ guest_saves }),
    }).then(r => r.json()).catch(() => ({ error: 'flags endpoint offline' }))
    if (next.error) { setNote(next.error); return }
    onFlags(next)
  }
  const badge = { guest: '🕶 guest', learner: '◕', team: '◕', admin: '★' }[role]
  const name = me?.email || identity?.handle || ''
  return (
    <span style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      <button onClick={() => setOpen(o => !o)} style={{ ...pillStyle(T), color: signedIn ? T.acc : T.muted }}>
        {signedIn ? `${badge} ${String(name).split('@')[0].slice(0, 16)}` : badge} ▾
      </button>
      {open && signedIn && (
        <div style={panelStyle(T, 'left')}>
          <div style={{ fontSize: 12, color: T.text }}>{name}</div>
          <div style={hint(T)}>
            Signed in as <b>{role}</b>. Your widgets save under your own name, and 8kEdu credits
            are available. Which engine runs them is a separate choice — local, your own key or
            plan, or 8kEdu — and you can change it any time.
          </div>
          {privileged && (
            <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, color: T.text, cursor: 'pointer' }}>
              <input type="checkbox" checked={!!flags?.guest_saves} onChange={e => setGuestSaves(e.target.checked)} />
              guests can save widgets
            </label>
          )}
          {privileged && (
            <div style={hint(T)}>
              Off means only signed-in members add to a video’s timeline. Guests keep generating
              widgets either way — theirs just stop being kept.
            </div>
          )}
          {note && <div style={{ fontSize: 11, color: '#f85149' }}>{note}</div>}
          <button onClick={async () => { await signOut(); onIdentity(null); refreshMe(); setOpen(false) }}
            style={{ background: 'transparent', color: T.muted, border: `1px solid ${T.line}`, borderRadius: 6, padding: 6, fontSize: 12, cursor: 'pointer' }}>
            sign out
          </button>
        </div>
      )}
      {open && !signedIn && (
        <div style={panelStyle(T, 'left')}>
          <div style={{ fontSize: 11.5, color: T.muted, lineHeight: 1.45 }}>
            {flags?.guest_saves
              ? 'Widgets you make are kept on this video’s timeline for everyone. Sign in to keep yours under your own name.'
              : 'Guest widgets aren’t being kept right now — sign in to save yours to the timeline.'}
          </div>
          <div style={{ fontSize: 11.5, color: T.muted, lineHeight: 1.45 }}>
            Add one of your own provider keys — no 8kEdu account needed.
          </div>
          <ProviderPicker T={T} token={identity?.token} onChange={onKeysChanged} />
          {!withEmail
            ? <button onClick={() => setWithEmail(true)}
                style={{ background: 'transparent', color: T.muted, border: 'none', fontSize: 11.5, cursor: 'pointer', textDecoration: 'underline' }}>
                other ways to sign in
              </button>
            : (
              <>
                <div style={hint(T)}>Use Google or an emailed link to save widgets under your own name.</div>
                <SignIn T={T} compact onIdentity={(/** @type {LabIdentity|null} */ next) => { onIdentity(next); refreshMe(); setOpen(false) }} />
              </>
            )}
          {note && <div style={{ fontSize: 11, color: '#f85149', lineHeight: 1.4 }}>{note}</div>}
        </div>
      )}
    </span>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {LabIdentity|null} props.identity
 * @param {boolean} props.cloud
 * @param {(cloud: boolean) => void} props.setCloud
 * @param {() => void} props.enableCloud
 * @param {Billing|null} props.billing
 * @param {() => void} props.refreshBilling
 * @param {(next: LabIdentity|null) => void} props.onIdentity
 * @param {string} props.source
 * @param {Engine[]} props.catalogue
 * @param {string} props.engineId
 * @param {string} props.modelId
 * @param {(next: { source: string, engine: string, model: string }) => void} props.onChoose
 * @param {() => void} props.onKeysChanged
 */
function CloudControl({ T, identity, cloud, setCloud, enableCloud, billing, refreshBilling, onIdentity,
                       source, catalogue, engineId, modelId, onChoose, onKeysChanged }) {
  const available = /** @type {Engine[]} */ (useMemo(() => enginesFor(source, catalogue), [source, catalogue]))
  const chosen = useMemo(() => available.find(e => e.id === engineId) || null, [available, engineId])
  const chosenModels = chosen?.models || []
  // Switching source must not leave the other source's engine selected, or the request would
  // name an engine this source cannot route.
  /** @param {string} next */
  const pickSource = (next) => {
    const first = /** @type {Engine[]} */ (enginesFor(next, catalogue)).find(e => e.available !== false)
    onChoose({ source: next, engine: first?.id || '', model: first?.model || '' })
  }
  /** @param {string} id */
  const pickEngine = (id) => {
    const e = available.find(x => x.id === id)
    onChoose({ source, engine: id, model: e?.models?.[0] || e?.model || '' })
  }
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState('')
  const [saving, setSaving] = useState(false)
  const [keyError, setKeyError] = useState('')
  const [epUrl, setEpUrl] = useState(''); const [epModel, setEpModel] = useState(''); const [epKey, setEpKey] = useState(''); const [epErr, setEpErr] = useState('')
  const authed = !!identity?.token
  const ep = billing?.cloud_endpoint
  const credits = billing?.credits
  const broke = cloud && authed && !billing?.has_own_key && !ep?.configured && typeof credits === 'number' && credits <= 0
  useEffect(() => { if (cloud && !authed) setOpen(true) }, [cloud, authed])
  /** @param {string} value */
  const saveKey = async (value) => {
    setSaving(true)
    try {
      const response = await fetch(P + '/api/openrouter-key', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` },
        body: JSON.stringify({ key: value }),
      })
      const result = await response.json()
      if (!result.ok) { setKeyError(result.error || 'could not use that key'); return }
      setKeyError(''); setKey(''); refreshBilling()
    } finally { setSaving(false) }
  }
  /** @param {boolean} clear */
  const saveEndpoint = async (clear) => {
    setSaving(true); setEpErr('')
    try {
      const body = clear ? { base_url: '' } : { base_url: epUrl.trim(), model: epModel.trim(), api_key: epKey.trim() }
      const r = await fetch(P + '/api/cloud-endpoint', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` }, body: JSON.stringify(body) })
      const d = await r.json()
      if (!d.ok) { setEpErr(d.error || 'could not set endpoint'); return }
      setEpUrl(''); setEpModel(''); setEpKey(''); refreshBilling()
    } finally { setSaving(false) }
  }
  const label = ep?.configured ? `⚡ ${ep.model || 'custom'}` : billing?.has_own_key ? '🔑 your key' : `◈ ${credits ?? '…'} credits`
  const srcLabel = SOURCE_LIST.find(x => x.id === source)?.label || '🖥 local'
  const shortModel = String(modelId || chosen?.model || '')
    .replace('mlx-community/', '').replace(/^.*\//, '').slice(0, 26)
  // A source with nothing behind it still generates widgets — the server falls back to its own
  // backend — but the learner is not getting what the label says, so say so in amber.
  const unready = !available.length
  const summary = unready
    ? `${srcLabel} · not connected`
    : `${srcLabel}${shortModel ? ` · ${shortModel}` : ''}`
  const tone = broke ? '#f85149' : unready ? '#d29922' : null

  return (
    <span style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      {/* One control for one decision. The source, the engine and the model used to be three
          pills side by side, plus a fourth that only restated them. */}
      <button onClick={() => setOpen(o => !o)} title="Where widgets are made"
        style={{ ...pillStyle(T), color: tone || T.text, borderColor: tone || T.line,
                 display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        {summary} <span style={{ color: T.faint }}>▾</span>
      </button>
      {open && (
        <div style={{ ...panelStyle(T), width: 'min(320px, calc(100vw - 24px))' }}>
          <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', color: T.faint }}>
            Where widgets are made
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {SOURCE_LIST.map(src => (
              <button key={src.id}
                onClick={() => { if (src.id === 'kedu') enableCloud(); pickSource(src.id) }}
                style={{ display: 'flex', alignItems: 'center', gap: 9, textAlign: 'left', width: '100%',
                         background: source === src.id ? T.acc : 'transparent',
                         color: source === src.id ? T.accText : T.text,
                         border: `1px solid ${source === src.id ? T.acc : T.line}`,
                         borderRadius: 8, padding: '8px 10px', fontSize: 13, cursor: 'pointer' }}>
                <span style={{ fontWeight: 600 }}>{src.label}</span>
                <span style={{ marginLeft: 'auto', fontSize: 11, opacity: .75 }}>{src.hint}</span>
              </button>
            ))}
          </div>

          {source === 'cloud' && (
            <>
              <div style={{ height: 1, background: T.line, margin: '2px 0' }} />
              <div style={{ fontSize: 11.5, color: T.muted }}>Your provider keys</div>
              <ProviderPicker T={T} token={identity?.token} onChange={onKeysChanged} />
            </>
          )}

          {available.length ? (
            <>
              <label style={{ fontSize: 11.5, color: T.muted }}>Engine</label>
              <select value={engineId} onChange={e => pickEngine(e.target.value)} style={ccInput(T)}>
                {available.map(e => (
                  <option key={e.id} value={e.id} disabled={e.available === false}>
                    {e.available === false ? `${e.label} (not running)` : e.label}
                  </option>))}
              </select>
              {!!chosenModels.length && (
                <>
                  <label style={{ fontSize: 11.5, color: T.muted }}>Model</label>
                  <select value={modelId} style={ccInput(T)}
                    onChange={e => onChoose({ source, engine: engineId, model: e.target.value })}>
                    {chosenModels.map(m => (
                      <option key={m} value={m}>
                        {/* a one-model-at-a-time router marks the resident one */}
                        {chosen?.model_labels?.[m] || String(m).replace(/^.*\//, '')}
                      </option>))}
                  </select>
                </>
              )}
            </>
          ) : (
            <div style={{ fontSize: 11.5, color: '#d29922', lineHeight: 1.45 }}>{emptyHint(source)}</div>
          )}

          {source === 'kedu' && !authed && (
            <div style={hint(T)}>
              8kEdu credits need the account — sign in with the control to the left. Your own
              machine or your own key needs no account at all.
            </div>
          )}
          {source === 'kedu' && authed && (
            <>
              <div style={{ height: 1, background: T.line, margin: '2px 0' }} />
              {ep?.configured
                ? <div style={{ fontSize: 11, color: T.acc }}>Inference → {ep.model || 'custom'} <span style={{ color: T.faint }}>({ep.base_url})</span></div>
                : <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: T.muted }}><span>Credits</span><b style={{ color: broke ? '#f85149' : T.acc }}>{credits ?? '…'}</b></div>}
              {billing?.is_admin && (
                <>
                  <div style={{ fontSize: 11.5, color: T.muted }}>Custom inference endpoint <span style={{ color: T.faint }}>(OpenAI-compatible)</span></div>
                  <input value={epUrl} onChange={e => setEpUrl(e.target.value)} placeholder="https://dgx.local:8000/v1" style={ccInput(T)} />
                  <input value={epModel} onChange={e => setEpModel(e.target.value)} placeholder="model name" style={ccInput(T)} />
                  <input value={epKey} onChange={e => setEpKey(e.target.value)} type="password" placeholder="api key (optional)" style={ccInput(T)} />
                  {epErr && <div style={{ fontSize: 11, color: '#f85149' }}>{epErr}</div>}
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button onClick={() => saveEndpoint(false)} disabled={saving || !epUrl} style={{ flex: 1, background: T.acc, color: T.accText, border: 'none', borderRadius: 6, padding: 6, fontSize: 12, cursor: epUrl ? 'pointer' : 'default', opacity: epUrl ? 1 : .5 }}>{saving ? 'saving…' : 'use this endpoint'}</button>
                    {ep?.configured && <button onClick={() => saveEndpoint(true)} style={{ background: 'transparent', color: T.muted, border: `1px solid ${T.line}`, borderRadius: 6, padding: '6px 8px', fontSize: 12, cursor: 'pointer' }}>clear</button>}
                  </div>
                  <div style={hint(T)}>Server-wide: drives live widgets and video processing for everyone until cleared.</div>
                </>
              )}
              <div style={hint(T)}>8kEdu runs on OpenRouter — 1 credit per generation. Your own key or machine is unmetered.</div>
            </>
          )}
          {source === 'cloud' && !unready && (
            <div style={hint(T)}>Billed to your own provider account, not to 8kEdu credits.</div>
          )}
        </div>
      )}
    </span>
  )
}

// A malformed VLM spec must never blank the whole app — catch render crashes and
// show a card the learner can act on (refine box below still works to regenerate).
/** @typedef {{ T: Theme, resetKey: string, children?: React.ReactNode }} WidgetBoundaryProps */
/** @typedef {{ err: Error|null }} WidgetBoundaryState */

/** @extends {React.Component<WidgetBoundaryProps, WidgetBoundaryState>} */
class WidgetBoundary extends React.Component {
  /** @param {WidgetBoundaryProps} props */
  constructor(props) { super(props); this.state = /** @type {WidgetBoundaryState} */ ({ err: null }) }
  /** @param {unknown} err @returns {WidgetBoundaryState} */
  static getDerivedStateFromError(err) { return { err: /** @type {Error} */ (err) } }
  /** @param {WidgetBoundaryProps} prev */
  componentDidUpdate(prev) { if (prev.resetKey !== this.props.resetKey && this.state.err) this.setState({ err: null }) }
  render() {
    if (this.state.err) {
      return (
        <div style={{ border: '1px solid #d29922aa', background: this.props.T.panel, borderLeft: '3px solid #d29922', borderRadius: 10, padding: '14px 16px', fontSize: 13, color: '#d29922' }}>
          ⚠ this widget's spec didn't render ({String(this.state.err?.message || this.state.err).slice(0, 90)}) —
          use the refine box below to edit it, or pick another moment.
        </div>
      )
    }
    return this.props.children
  }
}

// Why a requested analysis did not start (or failed), worded as what to do next.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {IngestProc} props.proc
 * @param {(next: LabIdentity|null) => void} props.onIdentity
 */
function IngestRefusal({ T, proc, onIdentity }) {
  const title = proc.signin ? 'Sign in to analyze this video'
    : proc.limit_reached ? 'Daily limit reached'
    : 'Analysis failed'
  const body = proc.signin
    ? 'Analyzing runs a paid vision model, so it takes a free account. Sign in with Google or email and this video starts as soon as you are back.'
    : proc.limit_reached
      ? `${proc.error}. Videos someone has already analyzed stay free to open and explore.`
      : proc.error || 'something went wrong'
  return (
    <div role="status" style={{ border: `1px solid ${proc.signin ? T.acc : '#f85149'}66`, borderRadius: 8, padding: '9px 12px' }}>
      <div style={{ fontWeight: 700, color: proc.signin ? T.acc : '#f85149' }}>{title}</div>
      <div style={{ color: T.muted, fontSize: 12.5, marginTop: 3, lineHeight: 1.45 }}>{body}</div>
      {proc.signin && <div style={{ marginTop: 10 }}><SignIn T={T} compact onIdentity={onIdentity} /></div>}
    </div>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {(instruction: string) => void} props.onRefine
 * @param {boolean} props.busy
 */
function RefineBox({ T, onRefine, busy }) {
  const [v, setV] = useState('')
  const send = () => { if (v.trim() && !busy) { onRefine(v.trim()); setV('') } }
  return (
    <div style={{ display: 'flex', gap: 6, marginTop: 2 }}>
      <input value={v} onChange={e => setV(e.target.value)} onKeyDown={e => e.key === 'Enter' && send()} disabled={busy}
        placeholder={busy ? 'refining…' : '✎ refine this widget — e.g. add a slider, use bigger numbers, explain it simpler'}
        style={{ flex: 1, background: T.quote, border: `1px solid ${T.line}`, borderRadius: 8, color: T.text, padding: '8px 11px', fontSize: 12.5, outline: 'none' }} />
      <button onClick={send} disabled={busy || !v.trim()}
        style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 8, padding: '8px 14px', fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap', cursor: (busy || !v.trim()) ? 'default' : 'pointer', opacity: (busy || !v.trim()) ? .6 : 1 }}>
        {busy ? '…' : 'apply edit'}
      </button>
    </div>
  )
}

/**
 * @param {object} props
 * @param {string} props.videoId
 * @param {string} props.role
 */
export function Lecture({ videoId, role }) {
  const roleCfg = ROLES[role]
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow(1080)
  const wide = useNarrow(1100) === false
  const [concepts, setConcepts] = useState(/** @type {TimedWidgetSpec[]} */ ([]))
  const [cues, setCues] = useState(/** @type {TranscriptCue[]} */ ([]))
  const [chapters, setChapters] = useState(/** @type {Chapter[]} */ ([]))
  const [metadata, setMetadata] = useState(/** @type {VideoMetadata|null} */ (null))
  const [selected, setSelected] = useState(/** @type {TimedWidgetSpec|null} */ (null))
  const [refinementRevision, setRefinementRevision] = useState(0)
  const [followVideo, setFollowVideo] = useState(true)
  const [shareUrl, setShareUrl] = useState(/** @type {string|null} */ (null))
  const [ask, setAsk] = useState(/** @type {AskTarget|null} */ (null))
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState(/** @type {string|null} */ (null))
  const [engine, setEngine] = useState(/** @type {EngineInfo|null} */ (null))
  const [railOpen] = /** @type {[boolean, (next: boolean) => void]} */ (useRailOpen())
  const [tab, setTab] = useState(roleCfg?.tab ?? 'transcript')
  const [checked, setChecked] = useState(/** @type {Set<number|undefined>} */ (new Set()))
  const [touchMode, setTouchMode] = useState(false)
  const liveParams = useRef(/** @type {WidgetParams|null} */ (null))
  const published = useRef(/** @type {string|null} */ (null))
  // `?t=` is how the extension hands over the moment a widget was minted from.
  const [linkedTime] = useState(() => Number(new URLSearchParams(location.search).get('t')) || 0)
  const { holder, time, seek, playerDuration } = useYouTube(videoId, linkedTime)
  const duration = useMemo(
    () => resolveTimelineDuration({
      ingestDuration: metadata?.duration,
      playerDuration,
      cues,
      chapters,
    }),
    [metadata?.duration, playerDuration, cues, chapters],
  )
  const meta = CATALOG.find(v => v.id === videoId)
  const kinds = useMemo(() => {
    /** @type {Record<string, number>} */
    const by = {}
    for (const c of concepts) if (c.widget && c.widget !== 'none') by[c.widget] = (by[c.widget] || 0) + 1
    return Object.entries(by).sort((a, b) => b[1] - a[1])
  }, [concepts])
  // A video counts as analyzed if its concepts.json actually loads — the hardcoded gallery
  // list is only the initial guess, so freshly-analyzed videos aren't stuck as "not analyzed".
  const [analyzed, setAnalyzed] = useState(INGESTED.includes(videoId))
  const [identity, setIdentity] = useState(/** @type {LabIdentity|null} */ (null))
  const [me, setMe] = useState(/** @type {Me|null} */ (null))  // the one answer about who you are — see /api/me
  const [featureFlags, setFeatureFlags] = useState(/** @type {FeatureFlags|null} */ (null))
  const [cloud, setCloud] = useState(false)
  const [billing, setBilling] = useState(/** @type {Billing|null} */ (null))
  // Shared with the browser extension through /api/prefs — see app/src/engines.js.
  const [source, setSource] = useState('local')
  const [catalogue, setCatalogue] = useState(/** @type {Engine[]} */ ([]))
  const [engineId, setEngineId] = useState('')
  const [modelId, setModelId] = useState('')
  const requestHeaders = useMemo(() => ({
    'Content-Type': 'application/json',
    ...(identity?.token ? { Authorization: `Bearer ${identity.token}` } : {}),
  }), [identity?.token])
  const refreshBilling = useCallback(() => {
    if (!identity?.token) { setBilling(null); return }
    fetch(P + '/api/billing', { headers: { Authorization: `Bearer ${identity.token}` } }).then(r => r.json()).then(setBilling).catch(() => setBilling(null))
  }, [identity?.token])
  const reloadEngines = useCallback(() => {
    jsonOr(P + '/api/engines', /** @type {EngineCatalogue} */ ({ engines: [] })).then(cat => setCatalogue(cat.engines || []))
  }, [])
  useEffect(() => {
    adoptChatGPTSession().then(found => found ? setIdentity(found) : restore().then(setIdentity))
  }, [])
  const refreshMe = useCallback(() => {
    fetch(P + '/api/me', {
      headers: identity?.token ? { Authorization: `Bearer ${identity.token}` } : {},
    }).then(r => r.json()).then(setMe).catch(() => setMe(null))
  }, [identity?.token])
  useEffect(() => { refreshMe() }, [refreshMe])
  useEffect(() => { refreshBilling() }, [refreshBilling])
  const enableCloud = async () => {
    // Try the existing session; if there's none, still open cloud so CloudControl can
    // offer the operator (8kedu) login — no Supabase guest sign-in required.
    const nextIdentity = identity?.token ? identity : await signInGuest()
    if (nextIdentity?.token) setIdentity(nextIdentity)
    setCloud(true)
  }
  /** @param {WidgetResponse} spec @returns {boolean} */
  const applyBilling = (spec) => {
    if (spec && spec.credits !== undefined) setBilling(b => ({ ...(b || {}), credits: spec.credits }))
    if (spec && spec.need_credits) { setToast(spec.error || 'out of credits — add your OpenRouter key or switch to local'); return true }
    return false
  }
  /** @param {{ save_error?: string }|null|undefined} spec */
  const noteSave = (spec) => { if (spec?.save_error) setToast(`not saved: ${spec.save_error}`) }

  useEffect(() => {
    fetch(P + '/api/info').then(r => r.json()).then(setEngine).catch(() => setEngine(null))
    jsonOr(P + '/api/flags', /** @type {FeatureFlags|null} */ (null)).then(setFeatureFlags)
  }, [])

  useEffect(() => {
    let alive = true
    Promise.all([
      jsonOr(P + '/api/engines', /** @type {EngineCatalogue} */ ({ engines: [] })),
      jsonOr(P + '/api/prefs', /** @type {Prefs} */ ({})),
    ])
      .then(([cat, prefs]) => {
        if (!alive) return
        setCatalogue(cat.engines || [])
        if (prefs.source) setSource(prefs.source)
        if (prefs.engine) setEngineId(prefs.engine)
        if (prefs.model) setModelId(prefs.model)
      })
    return () => { alive = false }
  }, [])

  // The 8kEdu source is the metered one, so the existing cloud flag follows it.
  useEffect(() => { setCloud(source === 'kedu') }, [source])

  const chooseEngine = useCallback((/** @type {{ source: string, engine: string, model: string }} */ next) => {
    setSource(next.source); setEngineId(next.engine); setModelId(next.model)
    fetch(P + '/api/prefs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(next),
    }).catch(() => {})
  }, [])

  // An explicit engine beats the cloud flag on the server, so sending it is what lets this page
  // reach siwc / byok / ollama at all — the flag alone could only say "metered or not".
  const engineBody = useMemo(
    () => (engineId ? { engine: engineId, model: modelId } : { cloud }),
    [engineId, modelId, cloud])
  // The assistant's chip used to read off /api/info's backend mode, so it said "cloud" while
  // the header said "your own". One choice, one wording, wherever it is shown.
  const engineSummary = useMemo(() => {
    const label = (SOURCE_LIST.find(x => x.id === source)?.label || '').replace(/^\S+\s/, '')
    if (!label) return null
    // A model saved from an earlier session outlives its engine, so naming it when the engine
    // is gone would promise something this request will not use.
    const picked = /** @type {Engine[]} */ (enginesFor(source, catalogue)).find(x => x.id === engineId)
    if (!picked) return `${label} · not connected`
    const name = String(modelId || picked.model || '').replace(/^.*\//, '').slice(0, 22)
    return name ? `${label} · ${name}` : label
  }, [source, engineId, modelId, catalogue])
  useEffect(() => {
    const remix = specFromHash()
    if (remix) { setSelected(remix); setFollowVideo(false) }
    const autoProcess = () => {
      // set by the landing "drop a video" box — start the agent without another click
      if (sessionStorage.getItem('8kedu-auto-process') === videoId) {
        sessionStorage.removeItem('8kedu-auto-process')
        processVideo()
      }
    }
    const controller = new AbortController()
    const { signal } = controller
    setConcepts([])
    const base = fetchBaseConcepts(videoId, signal)
    const saved = fetchSavedWidgets(videoId, signal, identity?.token)
    // The pipeline's concepts land on their own: a slow or rolled-back /api/saved-widgets
    // must never hold the timeline back.
    base.then(cs => { if (!signal.aborted) setConcepts(cur => mergeTimed(cs, generatedHere(cur))) })
    Promise.all([base, saved]).then(([cs, ss]) => {
      if (signal.aborted) return
      setConcepts(cur => mergeTimed(cs, [...ss, ...generatedHere(cur)]))
      if (cs.length || ss.length) setAnalyzed(true)
      else autoProcess()
    })
    fetchCues(videoId, signal).then(v => { if (!signal.aborted) setCues(v) })
    jsonArray(dataUrl(P, videoId, 'chapters.json'), { signal }).then(v => { if (!signal.aborted) setChapters(/** @type {Chapter[]} */ (v)) })
    jsonOr(dataUrl(P, videoId, 'metadata.json'), /** @type {VideoMetadata|null} */ (null), { signal }).then(v => { if (!signal.aborted) setMetadata(v) })
    return () => controller.abort()
  }, [videoId])

  // Signing in changes which rows come back marked as yours, so attribution is refetched on
  // its own — nothing else about the lecture changed, so the transcript and chapters stay put.
  useEffect(() => {
    if (!videoId) return undefined
    let alive = true
    fetchSavedWidgets(videoId, undefined, identity?.token)
      .then(ss => { if (alive && ss.length) setConcepts(cur => mergeTimed(cur, ss)) })
    return () => { alive = false }
  }, [videoId, identity?.token])

  const pinnedUntil = useRef(0)
  useEffect(() => {
    if (!followVideo || Date.now() < pinnedUntil.current) return
    const live = [...concepts].reverse().find(c => time >= c.time && time < c.time + 90)
    if (live && live !== selected) { setSelected(live); liveParams.current = null }
  }, [time, concepts, followVideo]) // eslint-disable-line react-hooks/exhaustive-deps

  const onState = useCallback((/** @type {WidgetParams} */ p) => { liveParams.current = p }, [])

  const share = () => {
    if (!selected) return
    const spec = { ...selected, params: liveParams.current ?? selected.params }
    const encoded = b64enc(spec)
    setShareUrl(`${location.origin}${location.pathname}#s=${encoded}`)
    // Best-effort: the link already carries the spec, so this only adds it to the community
    // feed. Guarded on the encoded spec so a second click doesn't duplicate the row.
    if (published.current === encoded) return
    published.current = encoded
    fetch(P + '/pub/artifact', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(identity?.token ? { Authorization: `Bearer ${identity.token}` } : {}),
      },
      body: JSON.stringify({
        video_id: videoId,
        t_s: spec.time ?? 0,
        widget: spec.widget ?? '',
        title: spec.title ?? '',
        spec,
      }),
    }).catch(() => {})
  }

  /**
   * @param {RegionRect} rect
   * @param {() => void} [done]
   */
  const askRegion = async (rect, done) => {
    setBusy(true)
    try {
      const iframe = document.querySelector('#player-box iframe')
      if (iframe instanceof HTMLIFrameElement) {
        iframe.contentWindow?.postMessage(JSON.stringify({ event: 'command', func: 'pauseVideo', args: '' }), '*')
      }
      const around = cues.filter(c => Math.abs(c.start - time) < 35).map(c => c.text).join(' ')
      const r = await fetch(P + '/api/region', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text: around, time, ...rect, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json()
      if (applyBilling(spec)) return
      if (spec.error) { setToast(`couldn't read that region: ${spec.error}`); return }
      if (spec.answer) {
        setSelected({ widget: 'answer', title: 'about that region', explanation: spec.answer, time: spec.time, user_made: true })
      } else {
        setConcepts(cs => mergeTimed(cs, [spec]))
        setSelected(spec)
        noteSave(spec)
      }
      setFollowVideo(false)
      setTouchMode(false)
    } catch {
      setToast('ask endpoint offline — run: uv run serve.py')
    } finally {
      setBusy(false)
      done?.()
      setTimeout(() => setToast(null), 4000)
    }
  }

  const upcoming = concepts.find(c => c.time > time)
  const suggestions = [
    'make a calculator from this moment',
    "explain what's on screen right now",
    'what would change if I doubled the main number?',
    ...(upcoming ? [`preview: ${(upcoming.title ?? '').slice(0, 36)}…`] : []),
  ]

  // The assistant has nothing to ground an answer in without cues. /api/transcript collects
  // one on a miss, so this is the learner asking for that fetch rather than it happening
  // silently — a live fetch costs the grabber service real bandwidth.
  const pullTranscript = useCallback(async () => {
    const got = await jsonOr(
      P + `/api/transcript?video=${encodeURIComponent(videoId)}`, /** @type {TranscriptResponse|null} */ (null))
    if (got && Array.isArray(got.cues) && got.cues.length) setCues(got.cues)
    else setToast('no transcript available for this lecture')
  }, [videoId])

  /** @param {string} question */
  const askGlobal = async (question) => {
    setBusy(true)
    try {
      const around = cues.filter(c => Math.abs(c.start - time) < 35).map(c => c.text).join(' ')
      const r = await fetch(P + '/api/widget', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text: around || question, time, ask: question, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json()
      if (applyBilling(spec)) return
      if (spec.error) { setToast(`no luck: ${spec.error}`); return }
      if (spec.answer) {
        setSelected({ widget: 'answer', title: question, explanation: spec.answer, time: spec.time, user_made: true })
        setFollowVideo(false)
        return
      }
      setConcepts(cs => mergeTimed(cs, [spec]))
      setSelected(spec)
      noteSave(spec)
      setFollowVideo(false)
    } catch {
      setToast('ask endpoint offline — run: uv run serve.py')
    } finally {
      setBusy(false)
      setTimeout(() => setToast(null), 4000)
    }
  }

  // Asking is not minting. The assistant used to answer by grepping the cues for the words the
  // student typed, so "can you summarize this video" matched nothing and the model was never
  // called at all. This sends the question to the engine the header names.
  /** @param {string} question */
  const askAssistant = async (question) => {
    const r = await fetch(P + '/api/widget', {
      method: 'POST',
      headers: requestHeaders,
      body: JSON.stringify({ video: videoId, time, ask: question, text: '', answer: true, cloud, ...engineBody }),
    })
    const spec = await r.json()
    if (spec.error) {
      // Same wall as the study guide: a guest who has run out of metered credits is being
      // asked for an account, so let the rail open one rather than reporting a dead end.
      const needSignIn = Boolean(spec.need_account) || (Boolean(spec.need_credits) && !identity?.token)
      const err = /** @type {Error & { needTranscript?: boolean, needSignIn?: boolean }} */ (
        new Error(needSignIn ? 'Sign in to ask this lecture.' : spec.error))
      err.needTranscript = Boolean(spec.need_transcript)
      err.needSignIn = needSignIn
      throw err
    }
    return spec.answer || ''
  }

  /** @param {{ text: string, time: number, ask?: string }} passage */
  const mintFromPassage = async ({ text, time: at, ask: intent }) => {
    setBusy(true)
    try {
      const r = await fetch(P + '/api/widget', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text, time: at, ask: intent, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json()
      if (applyBilling(spec)) return false
      if (spec.error) { setToast(`couldn't map that moment: ${spec.error}`); return false }
      setConcepts(cs => mergeTimed(cs, [spec]))
      setSelected(spec)
      noteSave(spec)
      setFollowVideo(false)
      return true
    } catch {
      setToast('ask endpoint offline — run: uv run serve.py')
      return false
    } finally {
      setBusy(false)
      setTimeout(() => setToast(null), 4000)
    }
  }

  /** @param {string} intent */
  const createWidget = async (intent) => {
    if (!ask) return
    if (await mintFromPassage({ text: ask.text, time: ask.time, ask: intent })) setAsk(null)
  }

  /** @param {string} instruction */
  const refineWidget = async (instruction) => {
    const cur = selected
    if (!cur) return
    setBusy(true)
    try {
      const around = cues.filter(c => Math.abs(c.start - (cur.time ?? time)) < 35).map(c => c.text).join(' ')
      const r = await fetch(P + '/api/widget', {
        method: 'POST', headers: requestHeaders,
        body: JSON.stringify(buildRefinementRequest({
          spec: cur, liveParams: liveParams.current, instruction,
          text: around || cur.title || '', time, video: videoId, cloud, ...engineBody,
          replaces: cur.id, replacesKey: conceptKey(cur),
        })),
      })
      const spec = await r.json()
      if (applyBilling(spec)) return
      if (spec.error) { setToast(`couldn't refine: ${spec.error}`); return }
      if (spec.answer) { setToast(String(spec.answer).slice(0, 150)); return }
      const refined = { ...spec, user_made: true }
      setConcepts(cs => mergeTimed(cs.filter(c => c !== cur), [refined]))
      setSelected(refined)
      setRefinementRevision(revision => nextRefinementRevision(revision, 'success'))
      noteSave(spec)
      liveParams.current = null
      setFollowVideo(false)
    } catch {
      setToast('ask endpoint offline — run: uv run serve.py')
    } finally {
      setBusy(false)
      setTimeout(() => setToast(null), 4000)
    }
  }

  const [proc, setProc] = useState(/** @type {IngestProc|null} */ (null))   // live ingest job: {state, step, widgets, error}
  const processVideo = async () => {
    setProc({ state: 'running', step: 'starting' })
    try {
      // The landing auto-starts this on mount, before the session has been restored into state.
      const token = identity?.token || (await restore())?.token
      const started = await fetch(P + '/api/ingest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ video: videoId }),
      }).then(r => r.json())
      // A refusal never becomes a job, so polling it would spin on "idle" forever.
      if (started.state === 'error') {
        // Signing in leaves the page (Google redirects), so remember to pick this back up.
        if (started.signin) sessionStorage.setItem('8kedu-auto-process', videoId)
        setProc(started)
        if (analyzed) { setToast(started.error); setTimeout(() => setToast(null), 5000) }
        return
      }
    } catch { setProc({ state: 'error', error: 'ingest endpoint offline — run serve.py' }); return }
    watchIngest()
  }
  const watchIngest = () => {
    const poll = setInterval(async () => {
      try {
        const s = await fetch(P + `/api/ingest/status?video=${videoId}`).then(r => r.json())
        setProc(s)
        if (s.state === 'done') {
          clearInterval(poll)
          const [cs, ss] = await Promise.all([fetchBaseConcepts(videoId), fetchSavedWidgets(videoId, undefined, identity?.token)])
          setConcepts(cur => mergeTimed(cs, [...ss, ...generatedHere(cur)]))
          if (cs.length || ss.length) setAnalyzed(true)
          jsonArray(dataUrl(P, videoId, 'transcript.json')).then(v => setCues(/** @type {TranscriptCue[]} */ (v)))
          jsonArray(dataUrl(P, videoId, 'chapters.json')).then(v => setChapters(/** @type {Chapter[]} */ (v)))
          jsonOr(dataUrl(P, videoId, 'metadata.json'), /** @type {VideoMetadata|null} */ (null)).then(setMetadata)
        } else if (s.state === 'error') { clearInterval(poll); setToast(`processing failed: ${s.error}`) }
      } catch { /* keep polling */ }
    }, 2500)
  }

  const active = selected
  const Widget = /** @type {React.ComponentType<{ params: WidgetParams, onState: (params: WidgetParams) => void }>|null} */ (
    /** @type {unknown} */ (useWidget(active?.widget)))

  const controls = (
    <span style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end', minWidth: 0 }}>
      <AccountControl T={T} identity={identity} onIdentity={setIdentity} flags={featureFlags} onFlags={setFeatureFlags} me={me} refreshMe={refreshMe}
        onKeysChanged={reloadEngines} />
      <CloudControl T={T} identity={identity} cloud={cloud} setCloud={setCloud} enableCloud={enableCloud} billing={billing} refreshBilling={refreshBilling} onIdentity={setIdentity}
        source={source} catalogue={catalogue} engineId={engineId} modelId={modelId} onChoose={chooseEngine}
        onKeysChanged={reloadEngines} />
      {roleCfg && (
        <span style={{ fontSize: 11.5, color: '#d2a8ff', border: '1px solid #8957e555', borderRadius: 999, padding: '3px 10px', whiteSpace: 'nowrap' }}>
          {roleCfg.icon} {roleCfg.label}
        </span>
      )}
      {/* an analyzed video still needs a way to re-fetch its keyframes; the panel below
          only renders before the first analysis, so this is the only route back */}
      {analyzed && !isUpload(videoId) && (proc?.state === 'running' ? (
        <span style={{ fontSize: 11.5, color: T.acc, display: 'inline-flex', alignItems: 'center', gap: 7, whiteSpace: 'nowrap' }}>
          <span className="kedu-spin" style={{ width: 11, height: 11, border: `2px solid ${T.acc}55`, borderTopColor: T.acc, borderRadius: '50%', display: 'inline-block' }} />
          {proc.step || 'starting'}…
        </span>
      ) : (
        <button onClick={processVideo} title="Re-download this lecture's keyframes and regenerate its widgets"
          style={{ ...pillStyle(T), color: T.muted }}>
          ⚡ Reprocess
        </button>
      ))}
    </span>
  )

  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
    <div style={{ maxWidth: 1860, margin: '0 auto', padding: '18px 24px 96px', display: 'grid',
      gridTemplateColumns: railOpen && wide && !touchMode ? 'minmax(0, 1fr) minmax(360px, 30%)' : 'minmax(0, 1fr)',
      gap: 18, alignItems: 'start', position: 'relative' }}>
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0 }}>
      <SurfaceBar T={T} right={controls} />

      <header style={{ marginTop: 10 }}>
        <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>
          8kEdu lab
        </div>
        <h1 style={{ fontSize: 'clamp(23px,3vw,33px)', letterSpacing: '-.03em', margin: '8px 0 0', textWrap: 'balance' }}>
          {meta?.title || metadata?.filename || `Lecture ${videoId}`}
        </h1>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
          {meta && <Pill T={T} color={T.acc}>{meta.channel}</Pill>}
          {meta && <Pill T={T}>{meta.tag}</Pill>}
          {kinds.map(([k, n]) => <Pill key={k} T={T} color={KIND_COLOR[k]}>{k} ×{n}</Pill>)}
        </div>
        <div style={{ color: T.sub, fontSize: 14, marginTop: 9, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span>
            {concepts.length} moment{concepts.length === 1 ? '' : 's'} · {chapters.length} chapter{chapters.length === 1 ? '' : 's'}
            {duration ? ` · ${formatTimelineTime(duration)}` : ''}
          </span>
          {/* the study guide plays and reads only YouTube-hosted lectures */}
          {!isUpload(videoId) && <button onClick={() => go(`view=study&v=${videoId}`)} style={{ background: 'transparent', border: `1px solid ${T.line}`,
            color: T.muted, borderRadius: 999, padding: '4px 11px', fontSize: 11.5, cursor: 'pointer' }}>read as a study guide →</button>}
          {!isUpload(videoId) && <a href={`https://www.youtube.com/watch?v=${videoId}`} target="_blank" rel="noreferrer"
            style={{ fontSize: 11.5, color: T.faint, textDecoration: 'none' }}>watch on YouTube ↗</a>}
        </div>
      </header>

      {/* widget workspace gets the bigger share — it's the product, the video is the source.
          Pointing at the screen inverts that: you cannot drag a box accurately around a figure
          in a quarter-width player, so touch mode gives the video the whole row. */}
      <div style={{ display: 'grid', gap: 18, alignItems: 'start',
        gridTemplateColumns: narrow || touchMode ? '1fr' : 'minmax(0, 1fr) minmax(0, 1.25fr)' }}>
        <div style={{ minWidth: 0 }}>
          <div id="player-box" style={{ borderRadius: 14, overflow: 'hidden', border: touchMode ? `1px solid ${T.acc}` : `1px solid ${T.line}` }}>
            <div ref={holder} />
            {touchMode && <TouchOverlay T={T} onRegion={askRegion} busy={busy} />}
            <button onClick={() => setTouchMode(m => !m)} style={{
              position: 'absolute', right: 10, bottom: 10, zIndex: 6,
              background: touchMode ? T.acc : `${T.panel}dd`, color: touchMode ? T.accText : T.text,
              border: `1px solid ${T.acc}66`, borderRadius: 999, padding: '6px 14px',
              fontSize: 12.5, fontWeight: 600,
            }}>{touchMode ? '✕ done' : '🎯 touch the screen'}</button>
          </div>

          <TimelineView theme={T} chapters={chapters} concepts={concepts} duration={duration} time={time}
            active={active} typeIcons={TYPE_ICON} typeColors={KIND_COLOR}
            onPick={(concept) => {
              setSelected(concept)
              liveParams.current = null
              setFollowVideo(true)
              pinnedUntil.current = Date.now() + 60000
              seek(concept.time)
            }} />
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10 }}>
            {['transcript', 'moments'].map(t => (
              <button key={t} onClick={() => setTab(t)} style={{
                background: tab === t ? `${T.acc}33` : 'none',
                border: `1px solid ${tab === t ? `${T.acc}66` : T.line}`,
                color: tab === t ? T.text : T.muted,
                borderRadius: 8, padding: '4px 12px', fontSize: 12.5,
              }}>{t === 'moments' ? `☰ moments (${concepts.length})` : 'transcript'}</button>
            ))}
            <span style={{ color: T.muted, fontSize: 11.5, marginLeft: 'auto' }}>gold ✦ = made by a viewer</span>
          </div>

          {checked.size > 0 && (
            <div style={{
              display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0 0', padding: '8px 10px',
              background: `${T.acc}14`, border: `1px solid ${T.acc}44`, borderRadius: 10, flexWrap: 'wrap',
            }}>
              <span style={{ fontSize: 12.5, color: T.text }}>{checked.size} selected →</span>
              {(/** @type {Array<[string, () => void]>} */ ([
                ['📓 notebook', () => download('educlaw-notes.ipynb',
                  buildNotebook(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes'), 'application/json')],
                ['📝 markdown', () => download('educlaw-notes.md',
                  buildMarkdown(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes', location.origin), 'text/markdown')],
                ['🖥 deck / pdf', () => {
                  const html = buildDeckHtml(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes')
                  window.open(URL.createObjectURL(new Blob([html], { type: 'text/html' })), '_blank')
                }],
                ['🃏 anki', () => Object.assign(document.createElement('a'),
                  { href: ankiUrl(P, videoId, [...checked]), download: '' }).click()],
              ])).sort(([a], [b]) =>
                (b === roleCfg?.primary ? 1 : 0) - (a === roleCfg?.primary ? 1 : 0)
              ).map(([label, fn]) => {
                const isPrimary = !roleCfg || label === roleCfg.primary
                return (
                  <button key={label} onClick={fn} style={{
                    background: isPrimary ? T.acc : 'none',
                    color: isPrimary ? T.accText : T.muted,
                    border: isPrimary ? 'none' : `1px solid ${T.line}`,
                    borderRadius: 8, padding: '6px 12px', fontSize: 12.5, fontWeight: 600,
                  }}>{label}</button>
                )
              })}
              <button onClick={() => setChecked(new Set())} style={{ background: 'none', border: 'none', color: T.muted, fontSize: 12 }}>clear</button>
            </div>
          )}
          {role === 'researcher' && (
            <div style={{ marginTop: 8, fontSize: 12, color: T.muted, border: `1px dashed ${T.line}`, borderRadius: 10, padding: '8px 12px' }}>
              🔬 researcher gateway — coming soon: trace a concept across lectures (cross-video graph), citation export, side-by-side sources
            </div>
          )}

          <div style={{ marginTop: 8 }}>
            {tab === 'moments' ? (
              <Moments T={T} concepts={concepts} chapters={chapters} active={selected}
                checked={checked} setChecked={setChecked}
                onPick={(c) => { setSelected(c); liveParams.current = null; setFollowVideo(true); pinnedUntil.current = Date.now() + 60000; seek(c.time) }} />
            ) : cues.length > 0 ? (
              <Transcript T={T} cues={cues} chapters={chapters} time={time} seek={seek} onAsk={setAsk} />
            ) : null}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0, position: 'sticky', top: 14 }}>
          {active ? (
            <div style={{ position: 'relative', border: `1px solid ${T.line}`, borderRadius: 14, background: `linear-gradient(180deg,${T.panel},${T.quote})`, padding: 14, display: 'flex', flexDirection: 'column', gap: 10, boxShadow: '0 12px 34px #0006' }}>
              {busy && (
                <div style={{ position: 'absolute', inset: 0, zIndex: 5, borderRadius: 14, background: `${T.solid}d8`, backdropFilter: 'blur(2px)', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 12 }}>
                  <span className="kedu-spin" style={{ width: 26, height: 26, border: `3px solid ${T.acc}55`, borderTopColor: T.acc, borderRadius: '50%' }} />
                  <div style={{ color: T.acc, fontWeight: 600, fontSize: 14 }}>regenerating this widget…</div>
                  <div style={{ fontSize: 12, color: T.muted }}>{engine?.mode === 'local' ? '~30s on the free local model' : 'a few seconds on the cloud model'}</div>
                </div>
              )}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontFamily: mono, fontSize: 10, letterSpacing: '.18em', textTransform: 'uppercase', color: T.acc, marginBottom: 4 }}>● live widget · {active.widget}</div>
                  <div style={{ fontSize: 17.5, fontWeight: 650, letterSpacing: '-.01em' }}>{active.title}</div>
                  <div style={{ fontSize: 13, color: T.muted, marginTop: 4, lineHeight: 1.5 }}>{active.explanation}</div>
                </div>
                <span style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'stretch' }}>
                <button onClick={share} style={{
                  background: T.acc, color: T.accText, border: 'none', borderRadius: 8,
                  padding: '8px 14px', fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap',
                }}>share remix</button>
                {Number.isFinite(active.time) && (
                  <a href={ankiUrl(P, videoId, [active.time])} download title="an Anki card: the quote, the explanation, the frame and a link back to this second"
                    style={{ border: `1px solid ${T.line}`, color: T.text, borderRadius: 8, padding: '6px 12px',
                      fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap', textDecoration: 'none', textAlign: 'center' }}>
                    Export to Anki</a>
                )}
                </span>
              </div>
              {Widget ? (
                <WidgetBoundary T={T} resetKey={widgetInstanceKey(active, refinementRevision)}>
                  <Widget key={widgetInstanceKey(active, refinementRevision)} params={active.params ?? {}} onState={onState} />
                </WidgetBoundary>
              ) : null}
              {Widget ? <RefineBox T={T} onRefine={refineWidget} busy={busy} /> : null}
              <div style={{ fontSize: 11, color: T.muted }}>
                {followVideo
                  ? <>extracted at {Math.floor((active.time ?? 0) / 60)}:{String(Math.floor((active.time ?? 0) % 60)).padStart(2, '0')} · {active.user_made ? 'asked for by a viewer' : 'spec by VLM'} · rendered live</>
                  : active.user_made
                    ? <>made from your selection · <button onClick={() => setFollowVideo(true)} style={{ background: 'none', border: 'none', color: T.acc, fontSize: 11, padding: 0, textDecoration: 'underline' }}>back to the lecture</button></>
                    : <>remixed spec — loaded from the link · <button onClick={() => setFollowVideo(true)} style={{ background: 'none', border: 'none', color: T.acc, fontSize: 11, padding: 0, textDecoration: 'underline' }}>back to the lecture</button></>}
              </div>
            </div>
          ) : busy ? (
            <div style={{ color: T.text, fontSize: 14, padding: '48px 30px', textAlign: 'center', border: `1px solid ${T.acc}55`, borderRadius: 14, background: T.quote, lineHeight: 1.7, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12 }}>
              <span className="kedu-spin" style={{ width: 28, height: 28, border: `3px solid ${T.acc}55`, borderTopColor: T.acc, borderRadius: '50%' }} />
              <div style={{ color: T.acc, fontWeight: 600 }}>the agent is building your widget…</div>
              <div style={{ fontSize: 12, color: T.muted }}>reading the keyframe + transcript, then writing an interactive spec · {engine?.mode === 'local' ? '~30s on the free local model (⚡ cloud is faster)' : 'a few seconds on the cloud model'}</div>
            </div>
          ) : (
            <div style={{ color: T.muted, fontSize: 12.5, padding: '10px 14px', border: `1px dashed ${T.line}`,
              borderRadius: 10, background: `${T.panel}88`, display: 'flex', alignItems: 'center', gap: 9 }}>
              <span style={{ fontSize: 14 }}>⚡</span>
              <span>play the lecture, or select a transcript passage and ask for the widget you want</span>
            </div>
          )}
        </div>
      </div>

      {ask && <AskBox T={T} ask={ask} busy={busy} onClose={() => setAsk(null)} onCreate={createWidget} />}
      {shareUrl && <ShareModal T={T} url={shareUrl} onClose={() => setShareUrl(null)} />}
      {!analyzed && isUpload(videoId) && (
        <div style={{ fontSize: 13, color: T.muted, border: `1px solid ${T.line}`, borderRadius: 10, padding: '14px 16px' }}>
          No widgets for this upload yet. If you just uploaded it, analysis may still be running — reload in a minute.
        </div>
      )}
      {!analyzed && !isUpload(videoId) && (
        <div style={{ fontSize: 13, border: `1px solid ${T.line}`, borderRadius: 10, padding: '14px 16px', display: 'flex', flexDirection: 'column', gap: 10, background: T.quote }}>
          {proc?.state === 'running' ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: T.acc }}>
              <span className="kedu-spin" style={{ width: 14, height: 14, border: `2px solid ${T.acc}55`, borderTopColor: T.acc, borderRadius: '50%', display: 'inline-block' }} />
              <span>agent working — <b>{proc.step || 'starting'}</b>… <span style={{ color: T.muted }}>(downloads the video, extracts keyframes, then a vision model turns each teachable moment into a widget)</span></span>
            </div>
          ) : (
            <>
              {proc?.state === 'error' && <IngestRefusal T={T} proc={proc}
                onIdentity={(next) => { setIdentity(next); processVideo() }} />}
              <div style={{ color: T.text }}>This video isn't analyzed yet. Let the agent process it — it ingests the transcript + keyframes and mints interactive widgets.</div>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                <button onClick={processVideo} style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 8, padding: '9px 16px', fontSize: 13, fontWeight: 700, cursor: 'pointer' }}>⚡ Process this video</button>
                <span style={{ color: T.faint, fontSize: 12 }}>~1–2 min · {engine ? (engine.mode === 'local' ? 'free local model' : 'cloud model') : 'model'}</span>
              </div>
            </>
          )}
        </div>
      )}
      <style>{`@keyframes kedu-spin{to{transform:rotate(360deg)}} .kedu-spin{animation:kedu-spin .8s linear infinite}
        input:focus{box-shadow:0 0 0 3px ${T.acc}40;transition:box-shadow .15s ease}
        button{transition:filter .12s ease,transform .1s ease}button:hover{filter:brightness(1.08)}button:active{transform:scale(.98)}`}</style>
      {proc?.state === 'done' && !analyzed && (
        <div style={{ color: T.acc, fontSize: 13 }}>done — {proc.widgets} widgets minted. reloading…</div>
      )}
      {toast && (
        <div style={{
          position: 'fixed', bottom: 20, left: '50%', transform: 'translateX(-50%)',
          background: '#3d1e1e', border: '1px solid #f85149', color: '#ffa198',
          borderRadius: 10, padding: '10px 18px', fontSize: 13, zIndex: 11,
        }}>{toast}</div>
      )}
    </div>
      <RightRail T={T} videoId={videoId} cues={cues} concepts={concepts} onSeek={seek}
        onMint={mintFromPassage} onGenerate={askGlobal} onAsk={askAssistant} suggestions={suggestions}
        at={time} onPullTranscript={pullTranscript}
        hidden={touchMode}
        engine={engineSummary} />
    </div>
    </AppShell>
  )
}
