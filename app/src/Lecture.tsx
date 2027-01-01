import type { CSSProperties, ComponentType, Dispatch, PointerEvent as ReactPointerEvent, ReactNode, SetStateAction } from 'react'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import QRCode from 'qrcode'
import { Modal } from './Modal'
import { useWidget } from './PluginWidget'
import { ankiUrl, buildDeckHtml, buildMarkdown, buildNotebook, download, isLanguageVideo } from './exporters.js'
import { restore, signInGuest, signOut } from './supa.js'
import {
  FALLBACK_PLAYBACK_RATES, availableQualityLevels, captionTrackLabel, findActiveCaptionTrack,
  formatPlaybackRate, isCaptionTrackActive, normalizePlaybackRates, parseActiveCaption,
  parseCaptionTracks, playerShortcut, qualityLabel,
} from './player.js'
import { SignIn } from './SignIn'
import { ProviderPicker } from './ByokPanel'
import { useIdentity } from './identity'
import { dataUrl, isUpload } from './uploads.js'
import { Timeline } from './TimelineView'
import { conceptKey, hasTimelineDuration, latestPlayerDuration, mergeConcepts, resolveTimelineDuration } from './timeline.js'
import { buildRefinementRequest, nextRefinementRevision, widgetInstanceKey } from './refinement.js'
import { RightRail, useRailOpen } from './RightRail'
import AppShell from './Sidebar'
import { ALLOW, SOURCES, emptyHint, enginesFor, reconcileCloudEngine } from './engines.js'
import { encodeSpec, specFromHash } from './remix.js'
import {
  CATALOG, P, Pill, SurfaceBar, copyText, formatTimelineTime, go, mono, useRailMode, useTheme,
} from './surface'
import { Stamp } from './LiveWidget'
import { WIDGET_COLORS, WIDGET_ICONS, widgetColor, widgetIcon } from './widgets'
import { Discussion, RelatedVideos } from './VideoExtras'
import { ColumnResizer } from './ColumnResizer'
import { clampWidgetWidth, clearWidgetWidth, defaultWidgetWidth, readWidgetWidth, widgetBounds, writeWidgetWidth } from './split.js'

type Theme = import('./surface').Theme
type Chapter = import('./api-types').Chapter
type TranscriptCue = import('./api-types').TranscriptCue
type TranscriptResponse = import('./api-types').TranscriptResponse
type WidgetResponse = import('./api-types').WidgetResponse
type WidgetPayload = import('./api-types').WidgetPayload
type CatalogVideo = import('./api-types').CatalogVideo
type Identity = import('./api-types').Identity
type Me = import('./api-types').Me
type UserRole = import('./api-types').UserRole
type WidgetSpec = import('./refinement.js').WidgetSpec
type WidgetParams = import('./refinement.js').WidgetParams
type ExportedConcept = import('./exporters.js').ExportedConcept
type ChatGPTSession = import('./siwc.js').ChatGPTAuth
type ViewerIdentity = Identity | ChatGPTSession
type TimedWidgetSpec = WidgetSpec & { time: number }
type CaptionTrack = import('./player.js').CaptionTrack
type ActiveCaption = import('./player.js').ActiveCaption

interface Engine {
  id: string
  label?: string
  model?: string
  models?: string[]
  model_labels?: Record<string, string>
  available?: boolean
}

interface EngineCatalogue { engines?: Engine[] }

interface CloudEndpoint {
  configured?: boolean
  model?: string
  base_url?: string
}

interface Billing {
  credits?: number
  has_own_key?: boolean
  is_admin?: boolean
  cloud_endpoint?: CloudEndpoint
}

interface FeatureFlags { guest_saves?: boolean }
interface Prefs { source?: string; engine?: string; model?: string }
interface VideoMetadata { duration?: number; filename?: string; title?: string; channel?: string; subject?: string; target_language?: string }
interface EngineInfo { mode?: string }

interface IngestProc {
  state?: string
  step?: string
  error?: string
  widgets?: number
  signin?: boolean
  limit_reached?: boolean
}

interface AskTarget {
  text: string
  time: number
  x: number
  y: number
}

interface RegionRect { x: number; y: number; w: number; h: number }
interface DragBox { x0: number; y0: number; x1: number; y1: number }

interface PlayerApi {
  getCurrentTime?: () => number
  getDuration?: () => number
  seekTo?: (t: number, allowSeekAhead?: boolean) => void
  destroy?: () => void
  playVideo?: () => void
  pauseVideo?: () => void
  getPlayerState?: () => number
  isMuted?: () => boolean
  mute?: () => void
  unMute?: () => void
  getVolume?: () => number
  setVolume?: (volume: number) => void
  getPlaybackRate?: () => number
  setPlaybackRate?: (rate: number) => void
  getAvailablePlaybackRates?: () => number[]
  loadModule?: (module: string) => void
  unloadModule?: (module: string) => void
  getOption?: (module: string, option: string) => unknown
  setOption?: (module: string, option: string, value: unknown) => void
  getAvailableQualityLevels?: () => string[]
  setPlaybackQualityRange?: (min: string, max: string) => void
  setPlaybackQuality?: (quality: string) => void
  getPlaybackQuality?: () => string
}

interface PlayerEvent { target: PlayerApi; data?: number }

interface YouTubeApi {
  Player: new (element: HTMLElement, options: {
    videoId: string
    playerVars?: Record<string, number>
    events?: {
      onReady?: (event: PlayerEvent) => void
      onStateChange?: (event: PlayerEvent) => void
      onPlaybackRateChange?: (event: PlayerEvent) => void
      onApiChange?: (event: PlayerEvent) => void
    }
  }) => PlayerApi
}

interface RoleConfig { icon: string; label: string; tab: string; primary: string }

// fetch resolves on 404/500, so a rolled-back backend answering {"detail":"Not Found"} would
// otherwise flow straight into the timeline.
const jsonOr = async <T,>(url: string, fallback: T, init?: RequestInit): Promise<T> => {
  try {
    const r = await fetch(url, init)
    if (!r.ok) return fallback
    const body: unknown = await r.json()
    return body as T
  } catch { return fallback }
}

const jsonArray = async (url: string, init?: RequestInit): Promise<unknown[]> => {
  const body = await jsonOr<unknown>(url, [], init)
  return Array.isArray(body) ? body : []
}

const settledWithin = <T,>(promise: Promise<T>, ms: number, fallback: T): Promise<T> => {
  const timer = new Promise<T>(resolve => { setTimeout(() => resolve(fallback), ms) })
  return Promise.race([promise, timer])
}

const fetchSpecs = async (url: string, init?: RequestInit): Promise<WidgetSpec[]> =>
  (await jsonArray(url, init)) as WidgetSpec[]
const fetchBaseConcepts = (videoId: string, signal?: AbortSignal): Promise<WidgetSpec[]> =>
  fetchSpecs(dataUrl(P, videoId, 'concepts.json'), { signal })
// The static file only exists for a lecture ingest.py has processed. /api/transcript also
// collects one on demand, and without cues the assistant has nothing to ground an answer in —
// `grounded` is simply whether this array has anything in it.
async function fetchCues(videoId: string, signal?: AbortSignal): Promise<TranscriptCue[]> {
  const onDisk = (await jsonArray(dataUrl(P, videoId, 'transcript.json'), { signal })) as TranscriptCue[]
  if (onDisk.length) return onDisk
  const collected = await jsonOr<TranscriptResponse | null>(
    P + `/api/transcript?video=${encodeURIComponent(videoId)}`, null, { signal })
  return collected && Array.isArray(collected.cues) ? collected.cues : []
}
// Bounded: a backend that accepts the connection and never answers must not strand the
// caller waiting on both fetches before it can decide whether to auto-process.
// The token decides which rows come back marked as yours; without it everything reads as
// somebody else's, so the Moments filter would always be empty.
const fetchSavedWidgets = (videoId: string, signal?: AbortSignal, token?: string): Promise<WidgetSpec[]> => settledWithin(
  fetchSpecs(P + `/api/saved-widgets?video=${encodeURIComponent(videoId)}`, {
    signal, headers: token ? { Authorization: `Bearer ${token}` } : {},
  }), 8000, [])

const generatedHere = (concepts: TimedWidgetSpec[]): TimedWidgetSpec[] => concepts.filter(c => c.user_made)

// Pipeline specs always carry the second they were extracted from, but WidgetSpec keeps it
// optional; the cast records that assumption for everything downstream.
const mergeTimed = (base: WidgetSpec[], saved: WidgetSpec[]): TimedWidgetSpec[] =>
  mergeConcepts(base, saved) as TimedWidgetSpec[]

// exporters.js types the pipeline shape (params required, explanation required); a lecture concept
// is the same data with those fields optional, so the assertion runs one way only.
const asExported = (specs: TimedWidgetSpec[]): ExportedConcept[] => specs

// WidgetPayload is what /api/widget returns; the video page renders it as a spec.
const toTimedSpec = (spec: WidgetPayload): TimedWidgetSpec => ({
  ...spec,
  time: spec.time,
  params: spec.params as WidgetParams,
})

// Timeline's onPick accepts any WidgetSpec; the video page only ever hands it timed specs, which is
// what this narrower surface records.
interface TimelineProps {
  theme: Theme
  chapters: Chapter[]
  concepts: TimedWidgetSpec[]
  duration: number | null
  time: number
  active: TimedWidgetSpec | null
  typeIcons: Record<string, string>
  typeColors: Record<string, string>
  onPick: (concept: TimedWidgetSpec) => void
  onSeek?: (time: number) => void
  variant?: 'page' | 'player'
}

const TimelineView = Timeline as unknown as ComponentType<TimelineProps>

// Array.prototype.findLastIndex needs lib ES2023; the app compiles against ES2022.
const lastIndexWhere = <T,>(items: T[], match: (item: T) => boolean): number => {
  for (let i = items.length - 1; i >= 0; i--) if (match(items[i])) return i
  return -1
}

const ROLES: Record<string, RoleConfig> = {
  student: { icon: '🎓', label: 'student', tab: 'transcript', primary: '📓 notebook' },
  teacher: { icon: '👩‍🏫', label: 'teacher', tab: 'moments', primary: '🖥 deck / pdf' },
  creator: { icon: '✍️', label: 'creator', tab: 'moments', primary: '📝 markdown' },
  researcher: { icon: '🔬', label: 'researcher', tab: 'transcript', primary: '📓 notebook' },
}

const SOURCE_LIST = SOURCES

const INGESTED = CATALOG.map(v => v.id)

// An uploaded file has no YouTube player, so a plain <video> stands in behind the slice of the
// YT.Player interface useYouTube relies on.
function fileVideoPlayer(
  holder: HTMLDivElement | null | undefined,
  src: string,
  startAt: number,
  onDuration: (api: PlayerApi) => void,
  onStateChange: (event: PlayerEvent) => void,
): PlayerApi {
  const video = document.createElement('video')
  Object.assign(video, { src, controls: true, preload: 'metadata', playsInline: true })
  Object.assign(video.style, { width: '100%', aspectRatio: '16 / 9', display: 'block', background: '#000' })
  const api: PlayerApi = {
    getCurrentTime: () => video.currentTime,
    getDuration: () => video.duration,
    seekTo: (t) => { video.currentTime = t },
    destroy: () => video.remove(),
    playVideo: () => { void video.play().catch(() => {}) },
    pauseVideo: () => { video.pause() },
    getPlayerState: () => (video.paused ? 2 : 1),
    isMuted: () => video.muted,
    mute: () => { video.muted = true },
    unMute: () => { video.muted = false },
    getVolume: () => video.volume * 100,
    setVolume: (v) => { video.volume = Math.min(1, Math.max(0, v / 100)) },
  }
  const emitState = () => onStateChange({ target: api, data: api.getPlayerState?.() })
  video.addEventListener('play', emitState)
  video.addEventListener('pause', emitState)
  video.addEventListener('ended', () => onStateChange({ target: api, data: 0 }))
  video.addEventListener('loadedmetadata', () => {
    onDuration(api)
    if (startAt > 0) video.currentTime = startAt
  })
  holder?.appendChild(video)
  return api
}

const sameActiveCaption = (a: ActiveCaption | null, b: ActiveCaption | null): boolean =>
  a === b || (Boolean(a) && Boolean(b) && a?.languageCode === b?.languageCode && (a?.kind ?? '') === (b?.kind ?? ''))

const sameCaptionTracks = (a: CaptionTrack[], b: CaptionTrack[]): boolean =>
  a.length === b.length && a.every((track, i) =>
    track.key === b[i].key && track.displayName === b[i].displayName && track.languageName === b[i].languageName)

function useYouTube(videoId: string, startAt: number): {
  holder: import('react').RefObject<HTMLDivElement | null>
  time: number
  seek: (t: number) => void
  seekBy: (delta: number) => void
  playerDuration: number | null
  playing: boolean
  muted: boolean
  volume: number
  togglePlay: () => void
  pause: () => void
  toggleMute: () => void
  setVolume: (volume: number) => void
  adjustVolume: (delta: number) => void
  playbackRate: number
  playbackRates: number[]
  setPlaybackRate: (rate: number) => void
  captionsSupported: boolean
  captionTracks: CaptionTrack[]
  activeCaption: ActiveCaption | null
  setCaptionTrack: (track: CaptionTrack | null) => void
  toggleCaptions: () => void
  qualityLevels: string[]
  quality: string
  setQuality: (quality: string) => void
} {
  // The iframe API mounts itself on window, which the DOM lib does not declare.
  const yt = window as Window & { YT?: YouTubeApi; onYouTubeIframeAPIReady?: () => void }
  const holder = useRef<HTMLDivElement | null>(null)
  const player = useRef<PlayerApi | null>(null)
  const [time, setTime] = useState(0)
  const [playerDuration, setPlayerDuration] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const [muted, setMuted] = useState(false)
  const [volume, setVolumeState] = useState(100)
  const [playbackRate, setPlaybackRateState] = useState(1)
  const [playbackRates, setPlaybackRates] = useState<number[]>(FALLBACK_PLAYBACK_RATES)
  const [captionsSupported, setCaptionsSupported] = useState(false)
  const [captionTracks, setCaptionTracks] = useState<CaptionTrack[]>([])
  const [activeCaption, setActiveCaption] = useState<ActiveCaption | null>(null)
  const [qualityLevels, setQualityLevels] = useState<string[]>([])
  const [quality, setQualityState] = useState('auto')
  const playerDurationRef = useRef<number | null>(null)
  const seekLockRef = useRef<{ target: number; until: number } | null>(null)
  const captionLockRef = useRef<{ active: ActiveCaption | null; until: number } | null>(null)
  const captionTracksRef = useRef<CaptionTrack[]>([])
  const activeCaptionRef = useRef<ActiveCaption | null>(null)
  const lastCaptionRef = useRef<string | null>(null)
  const timeRef = useRef(0)
  const mutedRef = useRef(false)
  const volumeRef = useRef(100)
  const playingRef = useRef(false)
  playingRef.current = playing
  timeRef.current = time
  mutedRef.current = muted
  volumeRef.current = volume
  activeCaptionRef.current = activeCaption
  useEffect(() => {
    let disposed = false
    let durationPolls = 0
    let captionPolls = 0
    playerDurationRef.current = null
    setPlayerDuration(null)
    setPlaying(false)
    setMuted(false)
    setVolumeState(100)
    seekLockRef.current = null
    captionLockRef.current = null
    captionTracksRef.current = []
    activeCaptionRef.current = null
    lastCaptionRef.current = null
    setPlaybackRateState(1)
    setPlaybackRates(FALLBACK_PLAYBACK_RATES)
    setCaptionsSupported(false)
    setCaptionTracks([])
    setActiveCaption(null)
    setQualityLevels([])
    setQualityState('auto')
    const readDuration = (target: PlayerApi | null | undefined = player.current) => {
      const nextDuration = target?.getDuration?.()
      const currentDuration = playerDurationRef.current
      const acceptedDuration = latestPlayerDuration(currentDuration, nextDuration)
      if (acceptedDuration === currentDuration) return
      playerDurationRef.current = acceptedDuration
      setPlayerDuration(acceptedDuration)
    }
    const readRates = (target: PlayerApi | null | undefined = player.current) => {
      if (!target) return
      try {
        setPlaybackRates(prev => {
          const rates = normalizePlaybackRates(target.getAvailablePlaybackRates?.())
          return prev.length === rates.length && prev.every((rate, i) => rate === rates[i]) ? prev : rates
        })
      } catch { /* the fallback list stays */ }
      try {
        const rate = target.getPlaybackRate?.()
        if (typeof rate === 'number' && Number.isFinite(rate) && rate > 0) setPlaybackRateState(rate)
      } catch { /* ignore */ }
    }
    const readQuality = (target: PlayerApi | null | undefined = player.current) => {
      if (!target) return
      const levels = availableQualityLevels(target)
      setQualityLevels(prev => prev.length === levels.length && prev.every((level, i) => level === levels[i]) ? prev : levels)
      if (!levels.length) return
      try {
        const current = target.getPlaybackQuality?.()
        if (typeof current === 'string' && current) setQualityState(current)
      } catch { /* ignore */ }
    }
    const readCaptions = (target: PlayerApi | null | undefined = player.current) => {
      if (!target || typeof target.getOption !== 'function') return
      let rawTracks: unknown
      let rawTrack: unknown
      try {
        rawTracks = target.getOption('captions', 'tracklist')
      } catch { return }
      const tracks = parseCaptionTracks(rawTracks)
      captionTracksRef.current = tracks
      setCaptionTracks(prev => sameCaptionTracks(prev, tracks) ? prev : tracks)
      try {
        rawTrack = target.getOption('captions', 'track')
      } catch { return }
      const detected = parseActiveCaption(rawTrack)
      const lock = captionLockRef.current
      if (lock) {
        if (Date.now() < lock.until) {
          if (!sameActiveCaption(detected, lock.active)) return
        }
        captionLockRef.current = null
      }
      activeCaptionRef.current = detected
      setActiveCaption(prev => sameActiveCaption(prev, detected) ? prev : detected)
    }
    const applyState = (state: number | undefined) => {
      if (state === 1) setPlaying(true)
      else if (state === 0 || state === 2 || state === 5) setPlaying(false)
    }
    const boot = () => {
      if (disposed || !holder.current) return
      const api = yt.YT as YouTubeApi
      player.current = new api.Player(holder.current, {
        videoId,
        // `start` alone only takes effect once playback begins, so a paused player would sit on
        // the poster frame at 0:00. Seeking on ready moves the playhead and renders the real
        // frame, which is the point of arriving from a widget.
        playerVars: {
          controls: 0,
          rel: 0,
          playsinline: 1,
          iv_load_policy: 3,
          start: Math.max(0, Math.floor(startAt || 0)),
        },
        events: {
          onReady: (event) => {
            readDuration(event.target)
            applyState(event.target.getPlayerState?.())
            readRates(event.target)
            readQuality(event.target)
            const canCaptions = typeof event.target.getOption === 'function' && typeof event.target.setOption === 'function'
            setCaptionsSupported(canCaptions)
            if (canCaptions) {
              try { event.target.loadModule?.('captions') } catch { /* captions stay unavailable */ }
              readCaptions(event.target)
            }
            const at = Math.max(0, Math.floor(startAt || 0))
            if (at > 0) event.target.seekTo?.(at, true)
          },
          onStateChange: (event) => {
            applyState(event.data)
            if (event.data === 1) {
              readDuration(event.target)
              readCaptions(event.target)
            }
          },
          onPlaybackRateChange: (event) => {
            if (typeof event.data === 'number' && Number.isFinite(event.data) && event.data > 0) {
              setPlaybackRateState(event.data)
            }
          },
          onApiChange: (event) => {
            readCaptions(event.target)
            readRates(event.target)
          },
        },
      })
    }
    if (isUpload(videoId)) {
      const onStateChange = (event: PlayerEvent) => applyState(event.data)
      player.current = fileVideoPlayer(holder.current, dataUrl(P, videoId, 'video'), startAt, readDuration, onStateChange)
    } else if (yt.YT?.Player) boot()
    else {
      const s = document.createElement('script')
      s.src = 'https://www.youtube.com/iframe_api'
      document.head.appendChild(s)
      yt.onYouTubeIframeAPIReady = boot
    }
    const poll = setInterval(() => {
      const cur = player.current
      const t = cur?.getCurrentTime?.()
      if (typeof t === 'number' && Number.isFinite(t)) {
        const lock = seekLockRef.current
        if (!lock || Date.now() > lock.until || Math.abs(t - lock.target) <= 2) {
          if (lock && Date.now() <= lock.until) seekLockRef.current = null
          timeRef.current = t
          setTime(t)
        }
      }
      applyState(cur?.getPlayerState?.())
      if (typeof cur?.isMuted === 'function') setMuted(Boolean(cur.isMuted()))
      const currentVolume = cur?.getVolume?.()
      if (typeof currentVolume === 'number' && Number.isFinite(currentVolume)) setVolumeState(currentVolume)
      durationPolls += 1
      if (!hasTimelineDuration(playerDurationRef.current) || durationPolls % 10 === 0) readDuration()
      captionPolls += 1
      if (captionPolls % 2 === 0) {
        readCaptions(cur)
        readRates(cur)
        readQuality(cur)
      }
    }, 500)
    return () => {
      disposed = true
      clearInterval(poll)
      player.current?.destroy?.()
      player.current = null
    }
  }, [videoId])
  const seek = useCallback((t: number) => {
    if (!Number.isFinite(t)) return
    const clamped = Math.max(0, t)
    timeRef.current = clamped
    setTime(clamped)
    seekLockRef.current = { target: clamped, until: Date.now() + 1200 }
    player.current?.seekTo?.(clamped, true)
  }, [])
  const seekBy = useCallback((delta: number) => {
    if (!Number.isFinite(delta)) return
    const active = player.current
    const current = active?.getCurrentTime?.()
    const base = typeof current === 'number' && Number.isFinite(current) ? current : timeRef.current
    seek(base + delta)
  }, [seek])
  const pause = useCallback(() => {
    player.current?.pauseVideo?.()
    setPlaying(false)
  }, [])
  const togglePlay = useCallback(() => {
    const active = player.current
    if (!active) return
    if (playingRef.current) {
      active.pauseVideo?.()
      setPlaying(false)
    } else {
      active.playVideo?.()
      setPlaying(true)
    }
  }, [])
  const toggleMute = useCallback(() => {
    const active = player.current
    if (!active) return
    const nextMuted = !(active.isMuted?.() ?? mutedRef.current)
    if (nextMuted) active.mute?.()
    else active.unMute?.()
    mutedRef.current = nextMuted
    setMuted(nextMuted)
  }, [])
  const setVolume = useCallback((next: number) => {
    const clamped = Math.min(100, Math.max(0, next))
    const active = player.current
    active?.setVolume?.(clamped)
    volumeRef.current = clamped
    setVolumeState(clamped)
    if (clamped === 0) {
      active?.mute?.()
      mutedRef.current = true
      setMuted(true)
    } else if (mutedRef.current) {
      active?.unMute?.()
      mutedRef.current = false
      setMuted(false)
    }
  }, [])
  const adjustVolume = useCallback((delta: number) => {
    if (!Number.isFinite(delta)) return
    const raw = player.current?.getVolume?.()
    const base = typeof raw === 'number' && Number.isFinite(raw) ? raw : volumeRef.current
    setVolume(Math.min(100, Math.max(0, base + delta)))
  }, [setVolume])
  const setPlaybackRate = useCallback((rate: number) => {
    if (!Number.isFinite(rate) || rate <= 0) return
    const active = player.current
    if (typeof active?.setPlaybackRate !== 'function') return
    try { active.setPlaybackRate(rate) } catch { return }
    setPlaybackRateState(rate)
  }, [])
  const setCaptionTrack = useCallback((track: CaptionTrack | null) => {
    const active = player.current
    if (!active || typeof active.setOption !== 'function') return
    if (track && !track.languageCode) return
    const value = track ? { languageCode: track.languageCode } : {}
    const apply = (target: PlayerApi): boolean => {
      if (typeof target.setOption !== 'function') return false
      try {
        target.setOption('captions', 'track', value)
        return true
      } catch { return false }
    }
    let applied = apply(active)
    if (!applied) {
      try { active.loadModule?.('captions') } catch { /* ignore */ }
      applied = apply(active)
      if (!applied && track) {
        setTimeout(() => {
          if (player.current !== active) return
          try { active.setOption?.('captions', 'track', value) } catch { /* ignore */ }
        }, 300)
      }
    }
    if (!applied && !track) {
      try { active.unloadModule?.('captions') } catch { /* ignore */ }
    }
    if (track) lastCaptionRef.current = track.key
    const next = track
      ? (track.kind ? { languageCode: track.languageCode, kind: track.kind } : { languageCode: track.languageCode })
      : null
    activeCaptionRef.current = next
    setActiveCaption(next)
    captionLockRef.current = { active: next, until: Date.now() + 1500 }
  }, [])
  const toggleCaptions = useCallback(() => {
    const current = activeCaptionRef.current
    if (current) {
      setCaptionTrack(null)
      return
    }
    const tracks = captionTracksRef.current
    if (!tracks.length) return
    const previous = lastCaptionRef.current
    setCaptionTrack((previous && tracks.find(track => track.key === previous)) || tracks[0])
  }, [setCaptionTrack])
  const setQuality = useCallback((level: string) => {
    if (!level) return
    const active = player.current
    if (!active) return
    try {
      if (typeof active.setPlaybackQualityRange === 'function') active.setPlaybackQualityRange(level, level)
      else if (typeof active.setPlaybackQuality === 'function') active.setPlaybackQuality(level)
      else return
    } catch { return }
    setQualityState(level)
  }, [])
  return {
    holder, time, seek, seekBy, playerDuration, playing, muted, volume,
    togglePlay, pause, toggleMute, setVolume, adjustVolume,
    playbackRate, playbackRates, setPlaybackRate,
    captionsSupported, captionTracks, activeCaption, setCaptionTrack, toggleCaptions,
    qualityLevels, quality, setQuality,
  }
}

interface ShareModalProps {
  T: Theme
  url: string
  onClose: () => void
}

function ShareModal({ T, url, onClose }: ShareModalProps) {
  const [qr, setQr] = useState<string | null>(null)
  const [copied, setCopied] = useState<'idle' | 'ok' | 'error'>('idle')
  const closeRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    void QRCode.toDataURL(url, { width: 380, margin: 1, color: { dark: '#0d1117', light: '#e6edf3' } })
      .then(setQr).catch(() => setQr(null))
  }, [url])
  const copy = async () => {
    const ok = await copyText(url)
    setCopied(ok ? 'ok' : 'error')
    setTimeout(() => setCopied('idle'), 1600)
  }
  return (
    <Modal label="Share remix" onClose={onClose}
      initialFocusRef={closeRef}
      overlayStyle={{ background: 'rgba(0,0,0,.7)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}
      panelStyle={{
        background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 24,
        display: 'flex', flexDirection: 'column', gap: 14, alignItems: 'center', maxWidth: 460,
      }}>
      <div style={{ width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
        <div style={{ fontSize: 18, fontWeight: 700 }}>remix this — exact state, your phone</div>
        <button ref={closeRef} onClick={onClose} aria-label="close" style={{ background: 'none', border: 'none', color: T.muted, fontSize: 22, cursor: 'pointer' }}>×</button>
      </div>
      {qr && <img src={qr} alt="QR" style={{ borderRadius: 12, width: 320, maxWidth: '80vw' }} />}
      <button onClick={() => { void copy() }} style={{
        background: T.acc, color: T.accText, border: 'none',
        borderRadius: 8, padding: '10px 18px', fontSize: 14, fontWeight: 600,
      }}>{copied === 'ok' ? 'copied ✓' : copied === 'error' ? 'copy failed' : 'copy link'}</button>
      <div style={{ fontSize: 11, color: T.muted, wordBreak: 'break-all', maxWidth: 400 }}>{url.slice(0, 90)}…</div>
    </Modal>
  )
}

// ---------- transcript: reading surface AND creation surface ----------

const fmt = formatTimelineTime

const chipStyle = (T: Theme): CSSProperties => ({
  background: `${T.acc}1f`, color: T.acc, border: `1px solid ${T.acc}44`, borderRadius: 5,
  fontSize: 11.5, fontWeight: 700, padding: '1px 6px', cursor: 'pointer',
  fontFamily: mono, fontVariantNumeric: 'tabular-nums', flexShrink: 0,
})

interface ChaptersProps {
  T: Theme
  chapters: Chapter[]
  time: number
  seek: (t: number) => void
}

function Chapters({ T, chapters, time, seek }: ChaptersProps) {
  const row = useRef<HTMLDivElement | null>(null)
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

interface MomentsProps {
  T: Theme
  concepts: TimedWidgetSpec[]
  chapters: Chapter[]
  active: TimedWidgetSpec | null
  onPick: (concept: TimedWidgetSpec) => void
  checked: Set<number>
  setChecked: Dispatch<SetStateAction<Set<number>>>
}

function Moments({ T, concepts, chapters, active, onPick, checked, setChecked }: MomentsProps) {
  const groups = useMemo(() => {
    const bounds = chapters.map(c => c.start)
    const out: Array<{ gi: number; title: string; items: TimedWidgetSpec[] }> = []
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
  const toggle = (t: number) => setChecked(s => {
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
                <span style={{ fontSize: 12, width: 16, textAlign: 'center', color: T.muted }}>{widgetIcon(c.widget) ?? '·'}</span>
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
interface TranscriptProps {
  T: Theme
  cues: TranscriptCue[]
  chapters?: Chapter[]
  time: number
  seek: (t: number) => void
  onAsk?: (ask: AskTarget) => void
  maxHeight?: number
}

interface TranscriptRow {
  start: number
  ch: number
  len: number
  parts: Array<{ i: number; text: string }>
}

export function Transcript({ T, cues, chapters = [], time, seek, onAsk, maxHeight = 300 }: TranscriptProps) {
  const box = useRef<HTMLDivElement | null>(null)
  const [pinned, setPinned] = useState(true) // auto-follow playback

  // group cues into YouTube-style rows: [mm:ss chip] text — break at chapter bounds
  const rows = useMemo(() => {
    const bounds = chapters.map(c => c.start)
    const out: TranscriptRow[] = []
    let cur: TranscriptRow | null = null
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
    const el = box.current
    const row = el?.querySelector<HTMLElement>(`[data-r="${activeRow}"]`)
    if (!el || !row) return
    el.scrollTo({ top: row.offsetTop - el.clientHeight / 2 + row.clientHeight / 2, behavior: 'smooth' })
  }, [activeRow, pinned])

  const onMouseUp = () => {
    if (!onAsk) return
    const sel = window.getSelection()
    if (!sel) return
    const text = sel.toString().trim()
    if (!text || text.length < 4) return
    const node = sel.anchorNode?.parentElement?.closest('[data-i]') as HTMLElement | null | undefined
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
      <div ref={box} onMouseUp={onMouseUp} onWheel={() => setPinned(false)} onTouchMove={() => setPinned(false)} style={{
        position: 'relative', maxHeight, overflowY: 'auto', background: T.panel, border: `1px solid ${T.line}`,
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
interface TouchOverlayProps {
  T: Theme
  onRegion: (rect: RegionRect, done: () => void) => void
  busy: boolean
}

function TouchOverlay({ T, onRegion, busy }: TouchOverlayProps) {
  const box = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<DragBox | null>(null) // {x0,y0,x1,y1} normalized — ref: updates synchronously
  const [, force] = useState(0)
  const rerender = () => force(n => n + 1)

  const norm = (e: ReactPointerEvent<HTMLDivElement>): [number, number] => {
    const r = box.current!.getBoundingClientRect()
    return [
      Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1),
      Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1),
    ]
  }
  const down = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (busy) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const [x, y] = norm(e)
    dragRef.current = { x0: x, y0: y, x1: x, y1: y }
    rerender()
  }
  const move = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragRef.current || busy) return
    const [x, y] = norm(e)
    dragRef.current = { ...dragRef.current, x1: x, y1: y }
    rerender()
  }
  const up = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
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
  const cancel = () => { dragRef.current = null; rerender() }
  const drag = dragRef.current
  const sel: CSSProperties | null = drag ? {
    left: `${Math.min(drag.x0, drag.x1) * 100}%`,
    top: `${Math.min(drag.y0, drag.y1) * 100}%`,
    width: `${Math.abs(drag.x1 - drag.x0) * 100}%`,
    height: `${Math.abs(drag.y1 - drag.y0) * 100}%`,
  } : null
  return (
    <div ref={box} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={cancel}
      style={{ position: 'absolute', inset: 0, zIndex: 5, cursor: 'crosshair', touchAction: 'none', background: 'rgba(13,17,23,.25)' }}>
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


interface AskBoxProps {
  T: Theme
  ask: AskTarget
  onClose: () => void
  onCreate: (intent: string) => void
  busy: boolean
}

function AskBox({ T, ask, onClose, onCreate, busy }: AskBoxProps) {
  const [intent, setIntent] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const width = Math.min(380, window.innerWidth - 24)
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    const down = (e: PointerEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) onClose()
    }
    addEventListener('keydown', key)
    document.addEventListener('pointerdown', down)
    return () => { removeEventListener('keydown', key); document.removeEventListener('pointerdown', down) }
  }, [onClose])
  return (
    <div ref={box} style={{
      position: 'fixed',
      left: Math.max(12, Math.min(ask.x - width / 2, window.innerWidth - width - 12)),
      top: Math.max(12, Math.min(ask.y + 10, window.innerHeight - 220)),
      width, zIndex: 9, background: T.panel, border: `1px solid ${T.acc}66`,
      borderRadius: 12, padding: 14, display: 'flex', flexDirection: 'column', gap: 10,
      boxShadow: '0 8px 30px rgba(0,0,0,.5)',
    }}>
      <div style={{ fontSize: 12, color: T.muted, fontStyle: 'italic' }}>
        “{ask.text.slice(0, 140)}{ask.text.length > 140 ? '…' : ''}”
      </div>
      <input autoFocus value={intent} placeholder="what do you want to play with? (optional)"
        onChange={e => setIntent(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !busy) onCreate(intent); if (e.key === 'Escape') onClose() }}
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

const ccInput = (T: Theme): CSSProperties => ({ background: T.quote, border: `1px solid ${T.line}`, borderRadius: 6, color: T.text, padding: '6px 8px', fontSize: 12.5, outline: 'none', width: '100%', boxSizing: 'border-box' })

const pillStyle = (T: Theme): CSSProperties => ({
  fontSize: 13, fontWeight: 500, border: `1px solid ${T.line}`, borderRadius: 999,
  padding: '7px 13px', cursor: 'pointer', background: 'transparent', whiteSpace: 'nowrap',
  lineHeight: 1.2,
})

// Which edge a popover hangs from depends on where its control sits: the account control is
// the leftmost in the header, so a right-anchored panel would run off the left of the screen.
const panelStyle = (T: Theme, align: 'left' | 'right' = 'right'): CSSProperties => ({
  position: 'absolute', [align]: 0, top: '135%', zIndex: 30, background: T.panel,
  width: 'min(268px, calc(100vw - 24px))', maxHeight: 'min(70vh, 520px)', overflowY: 'auto',
  border: `1px solid ${T.line}`, borderRadius: 10, padding: 12, display: 'flex',
  flexDirection: 'column', gap: 9, boxShadow: '0 10px 30px #000a',
})

const hint = (T: Theme): CSSProperties => ({ fontSize: 11, color: T.faint, lineHeight: 1.45 })

function usePopover(open: boolean, onOpenChange: (open: boolean) => void) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const down = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onOpenChange(false)
    }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onOpenChange(false) }
    document.addEventListener('pointerdown', down)
    addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', down); removeEventListener('keydown', key) }
  }, [open, onOpenChange])
  return ref
}

interface AccountControlProps {
  T: Theme
  open: boolean
  onOpenChange: (open: boolean) => void
  identity: ViewerIdentity | null
  onIdentity: (next: ViewerIdentity | null) => void
  flags: FeatureFlags | null
  onFlags: (flags: FeatureFlags) => void
  me: Me | null
  refreshMe: () => void
  onKeysChanged: (providerId: string) => void
}

function AccountControl({ T, open, onOpenChange, identity, onIdentity, flags, onFlags, me, refreshMe, onKeysChanged }: AccountControlProps) {
  const popover = usePopover(open, onOpenChange)
  const [withEmail, setWithEmail] = useState(false)
  const [note, setNote] = useState('')
  // One ladder — guest, learner, team, admin — derived from the single account on the server.
  const role: UserRole = me?.role || 'guest'
  const signedIn = role !== 'guest'
  const privileged = role === 'team' || role === 'admin'

  const setGuestSaves = async (guest_saves: boolean) => {
    setNote('')
    const next = await fetch(P + '/api/flags', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` },
      body: JSON.stringify({ guest_saves }),
    }).then(r => r.json() as Promise<FeatureFlags & { error?: string }>)
      .catch((): FeatureFlags & { error?: string } => ({ error: 'flags endpoint offline' }))
    if (next.error) { setNote(next.error); return }
    onFlags(next)
  }
  const badge = ({ guest: '🕶 guest', learner: '◕', team: '◕', admin: '★' } as Record<UserRole, string>)[role]
  const name = me?.email || identity?.handle || ''
  return (
    <span ref={popover} style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      <button onClick={() => onOpenChange(!open)} aria-haspopup="menu" aria-expanded={open} style={{ ...pillStyle(T), color: signedIn ? T.acc : T.muted }}>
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
          <button onClick={async () => { await signOut(); onIdentity(null); refreshMe(); onOpenChange(false) }}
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
                <SignIn T={T} compact onIdentity={(next: ViewerIdentity | null) => { onIdentity(next); refreshMe(); onOpenChange(false) }} />
              </>
            )}
          {note && <div style={{ fontSize: 11, color: '#f85149', lineHeight: 1.4 }}>{note}</div>}
        </div>
      )}
    </span>
  )
}

interface CloudControlProps {
  T: Theme
  open: boolean
  onOpenChange: (open: boolean) => void
  identity: ViewerIdentity | null
  cloud: boolean
  setCloud: (cloud: boolean) => void
  enableCloud: () => void
  billing: Billing | null
  refreshBilling: () => void
  onIdentity: (next: ViewerIdentity | null) => void
  source: string
  catalogue: Engine[]
  engineId: string
  modelId: string
  onChoose: (next: { source: string; engine: string; model: string }) => void
  onKeysChanged: (providerId: string) => void
}

function CloudControl({ T, open, onOpenChange, identity, cloud, setCloud, enableCloud, billing, refreshBilling, onIdentity,
                       source, catalogue, engineId, modelId, onChoose, onKeysChanged }: CloudControlProps) {
  const available = useMemo(() => enginesFor(source, catalogue) as Engine[], [source, catalogue])
  const chosen = useMemo(() => available.find(e => e.id === (engineId || 'default')) || null, [available, engineId])
  const chosenModels = chosen?.models || []
  // Switching source must not leave the other source's engine selected, or the request would
  // name an engine this source cannot route. Re-picking the one you are on keeps its engine:
  // that click used to replace a BYOK choice with local/default.
  const current = available.some(e => e.id === engineId)
  const pickSource = (next: string) => {
    if (next === source && current) return
    const first = (enginesFor(next, catalogue) as Engine[]).find(e => e.available !== false)
    onChoose({ source: next, engine: first?.id || '', model: first?.model || '' })
  }
  const pickEngine = (id: string) => {
    const e = available.find(x => x.id === id)
    onChoose({ source, engine: id, model: e?.models?.[0] || e?.model || '' })
  }
  const popover = usePopover(open, onOpenChange)
  const [key, setKey] = useState('')
  const [saving, setSaving] = useState(false)
  const [keyError, setKeyError] = useState('')
  const [epUrl, setEpUrl] = useState(''); const [epModel, setEpModel] = useState(''); const [epKey, setEpKey] = useState(''); const [epErr, setEpErr] = useState('')
  const authed = !!identity?.token
  const ep = billing?.cloud_endpoint
  const credits = billing?.credits
  const broke = cloud && authed && !billing?.has_own_key && !ep?.configured && typeof credits === 'number' && credits <= 0
  useEffect(() => { if (cloud && !authed) onOpenChange(true) }, [cloud, authed, onOpenChange])
  const saveKey = async (value: string) => {
    setSaving(true)
    try {
      const response = await fetch(P + '/api/openrouter-key', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` },
        body: JSON.stringify({ key: value }),
      })
      const result = await response.json() as { ok?: boolean; error?: string }
      if (!result.ok) { setKeyError(result.error || 'could not use that key'); return }
      setKeyError(''); setKey(''); refreshBilling()
    } finally { setSaving(false) }
  }
  const saveEndpoint = async (clear: boolean) => {
    setSaving(true); setEpErr('')
    try {
      const body = clear ? { base_url: '' } : { base_url: epUrl.trim(), model: epModel.trim(), api_key: epKey.trim() }
      const r = await fetch(P + '/api/cloud-endpoint', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${identity?.token}` }, body: JSON.stringify(body) })
      const d = await r.json() as { ok?: boolean; error?: string }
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
    <span ref={popover} style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      {/* One control for one decision. The source, the engine and the model used to be three
          pills side by side, plus a fourth that only restated them. */}
      <button onClick={() => onOpenChange(!open)} aria-haspopup="dialog" aria-expanded={open} title="Where widgets are made"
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
interface WidgetBoundaryProps { T: Theme; resetKey: string; children?: ReactNode }
interface WidgetBoundaryState { err: Error | null }

class WidgetBoundary extends React.Component<WidgetBoundaryProps, WidgetBoundaryState> {
  constructor(props: WidgetBoundaryProps) { super(props); this.state = { err: null } }
  static getDerivedStateFromError(err: unknown): WidgetBoundaryState { return { err: err as Error } }
  componentDidUpdate(prev: WidgetBoundaryProps) { if (prev.resetKey !== this.props.resetKey && this.state.err) this.setState({ err: null }) }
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
interface IngestRefusalProps {
  T: Theme
  proc: IngestProc
  onIdentity: (next: ViewerIdentity | null) => void
}

function IngestRefusal({ T, proc, onIdentity }: IngestRefusalProps) {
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

interface RefineBoxProps {
  T: Theme
  onRefine: (instruction: string) => void
  busy: boolean
}

function RefineBox({ T, onRefine, busy }: RefineBoxProps) {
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

interface PlayerControlsProps {
  T: Theme
  visible: boolean
  playing: boolean
  time: number
  duration: number
  muted: boolean
  volume: number
  touchMode: boolean
  playbackRate: number
  playbackRates: number[]
  captionsSupported: boolean
  captionTracks: CaptionTrack[]
  activeCaption: ActiveCaption | null
  qualityLevels: string[]
  quality: string
  fullscreen: boolean
  chapters: Chapter[]
  concepts: TimedWidgetSpec[]
  active: TimedWidgetSpec | null
  typeIcons: Record<string, string>
  typeColors: Record<string, string>
  onPick: (concept: TimedWidgetSpec) => void
  onTogglePlay: () => void
  onSeek: (t: number) => void
  onToggleMute: () => void
  onVolume: (v: number) => void
  onToggleTouch: () => void
  onPlaybackRate: (rate: number) => void
  onToggleCaptions: () => void
  onSelectCaption: (track: CaptionTrack | null) => void
  onQuality: (level: string) => void
  onToggleFullscreen: () => void
  onMenuChange: (open: boolean) => void
}

function PlayerControls({
  T, visible, playing, time, duration, muted, volume, touchMode,
  playbackRate, playbackRates, captionsSupported, captionTracks, activeCaption,
  qualityLevels, quality, fullscreen, chapters, concepts, active, typeIcons, typeColors, onPick,
  onTogglePlay, onSeek, onToggleMute, onVolume, onToggleTouch,
  onPlaybackRate, onToggleCaptions, onSelectCaption, onQuality, onToggleFullscreen, onMenuChange,
}: PlayerControlsProps) {
  const [openMenu, setOpenMenu] = useState<'settings' | 'captions' | null>(null)
  const [settingsView, setSettingsView] = useState<'main' | 'speed' | 'captions' | 'quality'>('main')
  const menuRef = useRef<HTMLDivElement | null>(null)
  const settingsBtnRef = useRef<HTMLButtonElement | null>(null)
  const captionsBtnRef = useRef<HTMLButtonElement | null>(null)
  const returnFocusRef = useRef<HTMLButtonElement | null>(null)
  const openMenuRef = useRef<'settings' | 'captions' | null>(null)

  const closeMenu = useCallback((refocus: boolean) => {
    if (openMenuRef.current === null) return
    openMenuRef.current = null
    setOpenMenu(null)
    setSettingsView('main')
    onMenuChange(false)
    if (refocus) {
      const target = returnFocusRef.current
      returnFocusRef.current = null
      target?.focus()
    }
  }, [onMenuChange])

  const openMenuAt = useCallback((kind: 'settings' | 'captions', trigger: HTMLButtonElement | null) => {
    returnFocusRef.current = trigger
    openMenuRef.current = kind
    setOpenMenu(kind)
    if (kind === 'settings') setSettingsView('main')
    onMenuChange(true)
  }, [onMenuChange])

  useEffect(() => {
    if (!openMenu) return undefined
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target instanceof Node ? e.target : null
      if (!target) return
      if (menuRef.current?.contains(target)) return
      if (settingsBtnRef.current?.contains(target)) return
      if (captionsBtnRef.current?.contains(target)) return
      closeMenu(false)
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation()
      closeMenu(true)
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [openMenu, closeMenu])

  useEffect(() => {
    if (!openMenu) return
    const menu = menuRef.current
    if (!menu) return
    const checked = menu.querySelector<HTMLButtonElement>('[data-menu-item][aria-checked="true"]:not(:disabled)')
    const first = menu.querySelector<HTMLButtonElement>('[data-menu-item]:not(:disabled)')
    ;(checked || first)?.focus()
  }, [openMenu, settingsView])

  useEffect(() => () => {
    if (openMenuRef.current === null) return
    openMenuRef.current = null
    onMenuChange(false)
  }, [onMenuChange])

  if (!visible) return null
  const captionsOn = Boolean(activeCaption)
  const activeTrack = findActiveCaptionTrack(captionTracks, activeCaption)
  const captionValue = captionsOn ? (activeTrack ? captionTrackLabel(activeTrack) : activeCaption?.languageCode || 'On') : 'Off'
  const speedLabel = formatPlaybackRate(playbackRate)
  const qualityValue = qualityLevels.length ? qualityLabel(quality) : 'Auto'
  const buttonStyle: CSSProperties = {
    background: 'rgba(0,0,0,.45)', color: '#fff', border: '1px solid rgba(255,255,255,.3)',
    borderRadius: 8, padding: '4px 8px', fontSize: 12.5, lineHeight: 1.4, cursor: 'pointer', whiteSpace: 'nowrap',
  }
  const activeButtonStyle: CSSProperties = {
    ...buttonStyle, background: T.acc, color: T.accText, borderColor: T.acc,
  }
  const menuItemStyle: CSSProperties = {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, width: '100%',
    textAlign: 'left', background: 'transparent', color: 'inherit', border: 'none', borderRadius: 6,
    padding: '7px 9px', fontSize: 12.5, cursor: 'pointer', fontFamily: 'inherit',
  }
  const menuHeadingStyle: CSSProperties = {
    fontSize: 10.5, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase',
    color: 'rgba(255,255,255,.55)', padding: '5px 9px 3px',
  }

  const onMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return
    const items = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('[data-menu-item]:not(:disabled)'))
    if (!items.length) return
    e.preventDefault()
    const current = document.activeElement instanceof HTMLButtonElement ? items.indexOf(document.activeElement) : -1
    if (e.key === 'Home') { items[0]?.focus(); return }
    if (e.key === 'End') { items[items.length - 1]?.focus(); return }
    const step = e.key === 'ArrowDown' ? 1 : -1
    const next = current < 0 ? 0 : (current + step + items.length) % items.length
    items[next]?.focus()
  }

  const renderCaptionItems = () => (
    <>
      <button type="button" role="menuitemradio" aria-checked={!captionsOn} data-menu-item
        className="kedu-player-menu-item"
        onClick={() => { onSelectCaption(null); closeMenu(true) }} style={menuItemStyle}>
        <span>Off</span>
        {!captionsOn && <span aria-hidden="true">✓</span>}
      </button>
      {!captionTracks.length && (
        <div role="menuitem" aria-disabled="true" style={{ ...menuItemStyle, cursor: 'default', opacity: .6 }}>
          No captions available
        </div>
      )}
      {captionTracks.map(track => {
        const selected = isCaptionTrackActive(captionTracks, activeCaption, track)
        return (
          <button key={track.key} type="button" role="menuitemradio" aria-checked={selected} data-menu-item
            className="kedu-player-menu-item"
            onClick={() => { onSelectCaption(track); closeMenu(true) }} style={menuItemStyle}>
            <span style={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {captionTrackLabel(track)}
              </span>
              <span style={{ fontSize: 10.5, opacity: .65 }}>
                {track.languageCode}{track.kind === 'asr' ? ' · auto-generated' : ''}
              </span>
            </span>
            {selected && <span aria-hidden="true">✓</span>}
          </button>
        )
      })}
    </>
  )

  const renderBack = (title: string) => (
    <button type="button" role="menuitem" data-menu-item className="kedu-player-menu-item"
      onClick={() => setSettingsView('main')} style={{ ...menuItemStyle, fontWeight: 600 }}>
      <span aria-hidden="true">‹</span>
      <span style={{ flex: 1, marginLeft: 4 }}>{title}</span>
    </button>
  )

  const renderSettingsMain = () => (
    <>
      <div style={menuHeadingStyle}>Settings</div>
      <button type="button" role="menuitem" data-menu-item className="kedu-player-menu-item"
        onClick={() => setSettingsView('speed')} style={menuItemStyle}>
        <span>Playback speed</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, opacity: .85 }}>
          {speedLabel}<span aria-hidden="true">›</span>
        </span>
      </button>
      <button type="button" role="menuitem" data-menu-item disabled={!captionsSupported}
        className="kedu-player-menu-item"
        onClick={() => setSettingsView('captions')}
        style={{ ...menuItemStyle, ...(!captionsSupported ? { opacity: .5, cursor: 'default' } : {}) }}>
        <span>Captions</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, opacity: .85 }}>
          {captionsSupported ? captionValue : 'Unavailable'}<span aria-hidden="true">›</span>
        </span>
      </button>
      {qualityLevels.length ? (
        <button type="button" role="menuitem" data-menu-item className="kedu-player-menu-item"
          onClick={() => setSettingsView('quality')} style={menuItemStyle}>
          <span>Quality</span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, opacity: .85 }}>
            {qualityValue}<span aria-hidden="true">›</span>
          </span>
        </button>
      ) : (
        <div role="menuitem" aria-disabled="true" style={{ ...menuItemStyle, cursor: 'default' }}>
          <span>Quality</span>
          <span style={{ opacity: .7 }}>Auto</span>
        </div>
      )}
    </>
  )

  const renderSettingsMenu = () => {
    if (settingsView === 'speed') {
      return (
        <>
          {renderBack('Playback speed')}
          {playbackRates.map(rate => {
            const selected = Math.abs(rate - playbackRate) < 0.001
            return (
              <button key={rate} type="button" role="menuitemradio" aria-checked={selected} data-menu-item
                className="kedu-player-menu-item"
                onClick={() => { onPlaybackRate(rate); closeMenu(true) }} style={menuItemStyle}>
                <span>{formatPlaybackRate(rate)}</span>
                {selected && <span aria-hidden="true">✓</span>}
              </button>
            )
          })}
        </>
      )
    }
    if (settingsView === 'captions') {
      return <>{renderBack('Captions')}{renderCaptionItems()}</>
    }
    if (settingsView === 'quality' && qualityLevels.length) {
      return (
        <>
          {renderBack('Quality')}
          {qualityLevels.map(level => {
            const selected = quality === level
            return (
              <button key={level} type="button" role="menuitemradio" aria-checked={selected} data-menu-item
                className="kedu-player-menu-item"
                onClick={() => { onQuality(level); closeMenu(true) }} style={menuItemStyle}>
                <span>{qualityLabel(level)}</span>
                {selected && <span aria-hidden="true">✓</span>}
              </button>
            )
          })}
        </>
      )
    }
    return renderSettingsMain()
  }

  return (
    <>
      <div className="kedu-player-controls" style={{
        position: 'absolute', left: 0, right: 0, bottom: 0, zIndex: 7,
        padding: '28px 10px 8px', background: 'linear-gradient(transparent, rgba(0,0,0,.72))',
        display: 'flex', flexDirection: 'column', gap: 6, minWidth: 0,
      }}>
        <style>{`
          .kedu-player-ctl:focus-visible,.kedu-player-range:focus-visible,.kedu-player-menu-item:focus-visible,.kedu-player-controls [data-timeline-plot]:focus-visible,.kedu-player-controls [data-timeline-tick]:focus-visible{outline:2px solid ${T.acc};outline-offset:2px}
          .kedu-player-ctl:hover:not(:disabled){filter:brightness(1.15)}
          .kedu-player-ctl:disabled{opacity:.45;cursor:default}
          .kedu-player-menu-item:hover:not(:disabled){background:rgba(255,255,255,.14)}
        `}</style>
        <TimelineView theme={T} chapters={chapters} concepts={concepts} duration={duration} time={time}
          active={active} typeIcons={typeIcons} typeColors={typeColors}
          variant="player" onSeek={onSeek} onPick={onPick} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, rowGap: 6, flexWrap: 'wrap', color: '#fff', fontSize: 12, minWidth: 0 }}>
          <button type="button" className="kedu-player-ctl" onClick={onTogglePlay}
            aria-label={playing ? 'Pause video' : 'Play video'} title={playing ? 'Pause (k)' : 'Play (k)'} style={buttonStyle}>
            {playing ? '❚❚' : '▶'}
          </button>
          <span style={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
            {formatTimelineTime(time)} / {formatTimelineTime(duration)}
          </span>
          <button type="button" className="kedu-player-ctl" onClick={onToggleMute}
            aria-label={muted ? 'Unmute' : 'Mute'} title={muted ? 'Unmute (m)' : 'Mute (m)'} style={buttonStyle}>
            {muted || volume === 0 ? '🔇' : '🔊'}
          </button>
          <input type="range" className="kedu-player-range" aria-label="Volume" title="Volume" min={0} max={100} step={1}
            value={muted ? 0 : Math.round(volume)}
            onChange={e => onVolume(Number(e.target.value))}
            style={{ width: 56, margin: 0, accentColor: T.acc, cursor: 'pointer' }} />
          <span style={{ flex: '1 1 8px', minWidth: 0 }} />
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'wrap', rowGap: 6, minWidth: 0 }}>
            <button type="button" className="kedu-player-ctl" onClick={onToggleTouch}
              aria-label={touchMode ? 'Finish touching the screen' : 'Touch the screen to ask about a region'}
              title={touchMode ? 'Finish touching the screen' : 'Touch the screen to ask about a region'}
              style={touchMode ? activeButtonStyle : buttonStyle}>
              {touchMode ? '✕ done' : '🎯 touch the screen'}
            </button>
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              <button type="button" className="kedu-player-ctl" onClick={onToggleCaptions}
                disabled={!captionsSupported}
                aria-label={captionsOn ? 'Turn captions off' : 'Turn captions on'}
                aria-pressed={captionsOn} title="Captions (c)"
                style={{
                  ...(captionsOn ? activeButtonStyle : buttonStyle),
                  borderTopRightRadius: 0, borderBottomRightRadius: 0,
                }}>
                CC
              </button>
              <button type="button" ref={captionsBtnRef} className="kedu-player-ctl"
                disabled={!captionsSupported}
                onClick={() => openMenu === 'captions' ? closeMenu(false) : openMenuAt('captions', captionsBtnRef.current)}
                aria-label="Caption language" title="Caption language"
                aria-haspopup="menu" aria-expanded={openMenu === 'captions'} aria-controls="kedu-player-menu"
                style={{
                  ...buttonStyle, padding: '4px 5px', marginLeft: -1,
                  borderTopLeftRadius: 0, borderBottomLeftRadius: 0,
                }}>
                ▾
              </button>
            </span>
            <button type="button" ref={settingsBtnRef} className="kedu-player-ctl"
              onClick={() => openMenu === 'settings' ? closeMenu(false) : openMenuAt('settings', settingsBtnRef.current)}
              aria-label="Settings" title="Settings"
              aria-haspopup="menu" aria-expanded={openMenu === 'settings'} aria-controls="kedu-player-menu"
              style={buttonStyle}>
              ⚙ {speedLabel}
            </button>
            <button type="button" className="kedu-player-ctl" onClick={onToggleFullscreen}
              aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}
              title={fullscreen ? 'Exit full screen (f)' : 'Full screen (f)'} style={buttonStyle}>
              {fullscreen ? '⤡' : '⤢'}
            </button>
          </span>
        </div>
      </div>
      {openMenu && (
        <div ref={menuRef} id="kedu-player-menu" role="menu"
          aria-label={openMenu === 'settings' ? 'Settings' : 'Captions'}
          onKeyDown={onMenuKeyDown}
          style={{
            position: 'absolute', right: 8, bottom: 108, zIndex: 8,
            width: 232, maxWidth: 'calc(100% - 16px)', maxHeight: 'calc(100% - 96px)', overflowY: 'auto',
            background: 'rgba(20,20,20,.96)', color: '#fff', border: '1px solid rgba(255,255,255,.18)',
            borderRadius: 10, padding: 6, boxShadow: '0 10px 30px rgba(0,0,0,.55)',
            display: 'flex', flexDirection: 'column', gap: 1,
          }}>
          {openMenu === 'settings' ? renderSettingsMenu() : renderCaptionItems()}
        </div>
      )}
    </>
  )
}

interface LectureProps {
  videoId: string
  role: string | null
}

export function Lecture({ videoId, role }: LectureProps) {
  const roleCfg = role ? ROLES[role] : undefined
  const [T, theme, setTheme] = useTheme()
  const docked = useRailMode() === 'dock'
  const [pageWidth, setPageWidth] = useState(() => window.innerWidth)
  const pageRef = useRef<HTMLDivElement | null>(null)
  const [concepts, setConcepts] = useState<TimedWidgetSpec[]>([])
  const [cues, setCues] = useState<TranscriptCue[]>([])
  const [chapters, setChapters] = useState<Chapter[]>([])
  const [metadata, setMetadata] = useState<VideoMetadata | null>(null)
  const [catalogCard, setCatalogCard] = useState<CatalogVideo | null>(null)
  const [selected, setSelected] = useState<TimedWidgetSpec | null>(null)
  const [refinementRevision, setRefinementRevision] = useState(0)
  const [followVideo, setFollowVideo] = useState(true)
  const [shareUrl, setShareUrl] = useState<string | null>(null)
  const [ask, setAsk] = useState<AskTarget | null>(null)
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [engine, setEngine] = useState<EngineInfo | null>(null)
  const [railOpen] = useRailOpen()
  const [tab, setTab] = useState<'transcript' | 'moments' | null>(null)
  const [checked, setChecked] = useState<Set<number>>(new Set())
  const [touchMode, setTouchMode] = useState(false)
  const liveParams = useRef<WidgetParams | null>(null)
  const published = useRef<string | null>(null)
  // `?t=` is how the extension hands over the moment a widget was minted from.
  const [linkedTime] = useState(() => Number(new URLSearchParams(location.search).get('t')) || 0)
  const {
    holder, time, seek, seekBy, playerDuration, playing, muted, volume,
    togglePlay, pause, toggleMute, setVolume, adjustVolume,
    playbackRate, playbackRates, setPlaybackRate,
    captionsSupported, captionTracks, activeCaption, setCaptionTrack, toggleCaptions,
    qualityLevels, quality, setQuality,
  } = useYouTube(videoId, linkedTime)
  const uploadVideo = isUpload(videoId)
  const playerBoxRef = useRef<HTMLDivElement | null>(null)
  const [controlsVisible, setControlsVisible] = useState(true)
  const [fullscreen, setFullscreen] = useState(false)
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const playingRef = useRef(playing)
  playingRef.current = playing
  const pointerTypeRef = useRef('mouse')
  const keyboardNavRef = useRef(false)
  const playerMenuOpen = useRef(false)
  const skipSurfaceClick = useRef(false)
  const revealControls = useCallback((autoHide: boolean) => {
    setControlsVisible(true)
    if (hideTimer.current) clearTimeout(hideTimer.current)
    hideTimer.current = autoHide ? setTimeout(() => setControlsVisible(false), 2500) : null
  }, [])
  const keyboardFocusInside = useCallback(() => {
    const el = document.activeElement
    return keyboardNavRef.current && el instanceof HTMLElement &&
      Boolean(playerBoxRef.current?.contains(el)) && el.matches(':focus-visible')
  }, [])
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Tab') keyboardNavRef.current = true }
    document.addEventListener('keydown', onKeyDown, true)
    return () => document.removeEventListener('keydown', onKeyDown, true)
  }, [])
  const shouldAutoHide = useCallback(
    () => playingRef.current && !keyboardFocusInside() && !playerMenuOpen.current,
    [keyboardFocusInside],
  )
  const onPlayerMenuChange = useCallback((open: boolean) => {
    playerMenuOpen.current = open
    if (open) {
      if (hideTimer.current) { clearTimeout(hideTimer.current); hideTimer.current = null }
      setControlsVisible(true)
    } else {
      revealControls(shouldAutoHide())
    }
  }, [revealControls, shouldAutoHide])
  useEffect(() => {
    if (!uploadVideo) revealControls(shouldAutoHide())
    return undefined
  }, [playing, fullscreen, revealControls, shouldAutoHide, uploadVideo])
  useEffect(() => () => {
    if (hideTimer.current) { clearTimeout(hideTimer.current); hideTimer.current = null }
  }, [])
  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === playerBoxRef.current)
    sync()
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  const toggleFullscreen = useCallback(() => {
    const box = playerBoxRef.current
    if (!box) return
    if (document.fullscreenElement === box) {
      try {
        void document.exitFullscreen().catch(() => {})
      } catch { /* ignore */ }
      return
    }
    if (typeof box.requestFullscreen !== 'function') return
    try {
      void box.requestFullscreen().catch(() => {})
    } catch { /* ignore */ }
  }, [])
  const onSurfaceClick = () => {
    if (skipSurfaceClick.current) { skipSurfaceClick.current = false; return }
    playerBoxRef.current?.focus({ preventScroll: true })
    if (pointerTypeRef.current === 'touch') {
      revealControls(shouldAutoHide())
      return
    }
    togglePlay()
    revealControls(!playingRef.current && !keyboardFocusInside())
  }
  // The body splits only while the column can afford it: a docked rail plus a 1.25fr widget
  // workspace left the player 347px wide at 1440 and 240px at 1200, too small to read or point at.
  useEffect(() => {
    const node = pageRef.current
    if (!node) return undefined
    const ro = new ResizeObserver(([entry]) => setPageWidth(Math.round(entry.contentRect.width)))
    ro.observe(node)
    return () => ro.disconnect()
  }, [])
  const splitBody = !touchMode && pageWidth >= 1000
  const splitExtras = !touchMode && pageWidth >= 640
  const [savedWidgetWidth, setSavedWidgetWidth] = useState<number | null>(() => readWidgetWidth())
  const widgetLimits = widgetBounds(pageWidth)
  const widgetCol = splitBody ? clampWidgetWidth(savedWidgetWidth ?? defaultWidgetWidth(pageWidth), pageWidth) : 0
  const videoColWidth = splitBody ? Math.max(0, pageWidth - 18 - widgetCol) : pageWidth
  const relatedCol = Math.round(Math.min(312, Math.max(240, videoColWidth - 18 - 260)))
  const resizeWidget = (next: number) => {
    const clamped = clampWidgetWidth(next, pageWidth)
    setSavedWidgetWidth(clamped)
    writeWidgetWidth(clamped)
  }
  const resetWidgetWidth = () => { setSavedWidgetWidth(null); clearWidgetWidth() }
  const duration = useMemo(
    () => resolveTimelineDuration({
      ingestDuration: metadata?.duration,
      playerDuration,
      cues,
      chapters,
    }),
    [metadata?.duration, playerDuration, cues, chapters],
  )
  const handlePlayerKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (uploadVideo) return
    const target = e.target instanceof Element ? e.target : null
    if (target?.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="menu"]')) return
    if ((e.key === ' ' || e.key === 'Spacebar' || e.key === 'Space' || e.key === 'Enter') &&
      target?.closest('button, a, [role="menuitem"], [role="menuitemradio"]')) return
    const action = playerShortcut(e.key, e)
    if (!action) return
    e.preventDefault()
    switch (action.type) {
      case 'togglePlay': togglePlay(); break
      case 'seekBy': seekBy(action.seconds); break
      case 'volumeBy': adjustVolume(action.delta); break
      case 'toggleMute': toggleMute(); break
      case 'toggleFullscreen': toggleFullscreen(); break
      case 'toggleCaptions': toggleCaptions(); break
      case 'seekPercent': if (duration && duration > 0) seek(duration * action.percent / 100); break
    }
  }
  const meta = CATALOG.find(v => v.id === videoId)
  const title = meta?.title || catalogCard?.title || metadata?.title || metadata?.filename || ''
  const channel = meta?.channel || catalogCard?.channel_name || metadata?.channel || ''
  const kinds = useMemo(() => {
    const by: Record<string, number> = {}
    for (const c of concepts) if (c.widget && c.widget !== 'none') by[c.widget] = (by[c.widget] || 0) + 1
    return Object.entries(by).sort((a, b) => b[1] - a[1])
  }, [concepts])
  // A video counts as analyzed if its concepts.json actually loads — the hardcoded gallery
  // list is only the initial guess, so freshly-analyzed videos aren't stuck as "not analyzed".
  const [analyzed, setAnalyzed] = useState(INGESTED.includes(videoId))
  const [signed, setIdentity] = useIdentity()
  const identity: ViewerIdentity | null = signed ?? null
  const [me, setMe] = useState<Me | null>(null)  // the one answer about who you are — see /api/me
  const [featureFlags, setFeatureFlags] = useState<FeatureFlags | null>(null)
  const [cloud, setCloud] = useState(false)
  const [headerPanel, setHeaderPanel] = useState<'account' | 'cloud' | null>(null)
  const openAccount = useCallback((open: boolean) => setHeaderPanel(open ? 'account' : null), [])
  const openCloud = useCallback((open: boolean) => setHeaderPanel(open ? 'cloud' : null), [])
  const [billing, setBilling] = useState<Billing | null>(null)
  // Shared with the browser extension through /api/prefs — see app/src/engines.js.
  const [source, setSource] = useState('local')
  const [catalogue, setCatalogue] = useState<Engine[]>([])
  const [engineId, setEngineId] = useState('')
  const [modelId, setModelId] = useState('')
  const requestHeaders = useMemo(() => ({
    'Content-Type': 'application/json',
    ...(identity?.token ? { Authorization: `Bearer ${identity.token}` } : {}),
  }), [identity?.token])
  const chooseEngine = useCallback((next: { source: string; engine: string; model: string }) => {
    setSource(next.source); setEngineId(next.engine); setModelId(next.model)
    fetch(P + '/api/prefs', {
      method: 'POST', headers: requestHeaders, body: JSON.stringify(next),
    }).catch(() => {})
  }, [requestHeaders])
  const refreshBilling = useCallback(() => {
    if (!identity?.token) { setBilling(null); return }
    fetch(P + '/api/billing', { headers: { Authorization: `Bearer ${identity.token}` } })
      .then(r => r.json() as Promise<Billing | null>).then(setBilling).catch(() => setBilling(null))
  }, [identity?.token])
  const loadEngines = useCallback(() =>
    jsonOr<EngineCatalogue>(P + '/api/engines', { engines: [] }, { headers: requestHeaders })
      .then(cat => cat.engines || []), [requestHeaders])
  const reloadEngines = useCallback(() => {
    void loadEngines().then(setCatalogue)
  }, [loadEngines])
  useEffect(() => { reloadEngines() }, [reloadEngines])
  const onKeysChanged = useCallback((providerId: string) => {
    void loadEngines().then(list => {
      setCatalogue(list)
      const next = reconcileCloudEngine(source, list, engineId, providerId)
      if (next) chooseEngine(next)
    })
  }, [loadEngines, source, engineId, chooseEngine])
  const refreshMe = useCallback(() => {
    fetch(P + '/api/me', {
      headers: identity?.token ? { Authorization: `Bearer ${identity.token}` } : {},
    }).then(r => r.json() as Promise<Me | null>).then(setMe).catch(() => setMe(null))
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
  const applyBilling = (spec: WidgetResponse): boolean => {
    const credits = spec.credits
    if (credits !== undefined) setBilling(b => ({ ...(b || {}), credits }))
    if (spec.need_credits) { setToast(spec.error || 'out of credits — add your OpenRouter key or switch to local'); return true }
    return false
  }
  const noteSave = (spec: { save_error?: string } | null | undefined) => {
    if (spec?.save_error) setToast(`not saved: ${spec.save_error}`)
  }

  useEffect(() => {
    fetch(P + '/api/info').then(r => r.json() as Promise<EngineInfo | null>).then(setEngine).catch(() => setEngine(null))
    void jsonOr<FeatureFlags | null>(P + '/api/flags', null).then(setFeatureFlags)
  }, [])

  const applyPrefs = useCallback((prefs: Prefs) => {
    // An empty answer is "nothing chosen yet", not "choose local": keep the server default.
    if (!prefs.source) return
    setSource(prefs.source)
    setEngineId(prefs.engine || '')
    setModelId(prefs.model || '')
  }, [])

  useEffect(() => {
    let alive = true
    void jsonOr<Prefs>(P + '/api/prefs', {}, { headers: requestHeaders })
      .then(prefs => { if (alive) applyPrefs(prefs) })
    return () => { alive = false }
  }, [applyPrefs, requestHeaders])

  useEffect(() => {
    const next = reconcileCloudEngine(source, catalogue, engineId)
    if (next) chooseEngine(next)
  }, [source, catalogue, engineId, chooseEngine])

  // The extension is the other face of this one choice, so a switch made there has to land in a
  // dashboard that is already open — otherwise the chip keeps naming the engine it booted with.
  useEffect(() => {
    const sync = () => {
      if (document.visibilityState === 'hidden') return
      void jsonOr<Prefs>(P + '/api/prefs', {}, { headers: requestHeaders }).then(applyPrefs)
    }
    addEventListener('focus', sync)
    document.addEventListener('visibilitychange', sync)
    return () => { removeEventListener('focus', sync); document.removeEventListener('visibilitychange', sync) }
  }, [applyPrefs, requestHeaders])

  // The 8kEdu source is the metered one, so the existing cloud flag follows it.
  useEffect(() => { setCloud(source === 'kedu') }, [source])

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
    // is gone would promise something this request will not use. No pick means the server
    // default, which is an engine with a name of its own.
    const picked = (enginesFor(source, catalogue) as Engine[]).find(x => x.id === (engineId || 'default'))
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
        void processVideo()
      }
    }
    const controller = new AbortController()
    const { signal } = controller
    setConcepts([])
    setCatalogCard(null)
    if (!isUpload(videoId)) {
      void jsonOr<CatalogVideo | null>(
        P + '/api/catalog/video?vid=' + encodeURIComponent(videoId), null, { signal })
        .then(card => { if (!signal.aborted) setCatalogCard(card) })
    }
    const base = fetchBaseConcepts(videoId, signal)
    const saved = fetchSavedWidgets(videoId, signal, identity?.token)
    // The pipeline's concepts land on their own: a slow or rolled-back /api/saved-widgets
    // must never hold the timeline back.
    void base.then(cs => { if (!signal.aborted) setConcepts(cur => mergeTimed(cs, generatedHere(cur))) })
    void Promise.all([base, saved]).then(([cs, ss]) => {
      if (signal.aborted) return
      setConcepts(cur => mergeTimed(cs, [...ss, ...generatedHere(cur)]))
      if (cs.length || ss.length) setAnalyzed(true)
      else autoProcess()
    })
    void fetchCues(videoId, signal).then(v => { if (!signal.aborted) setCues(v) })
    void jsonArray(dataUrl(P, videoId, 'chapters.json'), { signal }).then(v => { if (!signal.aborted) setChapters(v as Chapter[]) })
    void jsonOr<VideoMetadata | null>(dataUrl(P, videoId, 'metadata.json'), null, { signal }).then(v => { if (!signal.aborted) setMetadata(v) })
    return () => controller.abort()
  }, [videoId])

  // Signing in changes which rows come back marked as yours, so attribution is refetched on
  // its own — nothing else about the lecture changed, so the transcript and chapters stay put.
  useEffect(() => {
    if (!videoId) return undefined
    let alive = true
    void fetchSavedWidgets(videoId, undefined, identity?.token)
      .then(ss => { if (alive && ss.length) setConcepts(cur => mergeTimed(cur, ss)) })
    return () => { alive = false }
  }, [videoId, identity?.token])

  const pinnedUntil = useRef(0)
  useEffect(() => {
    if (!followVideo || Date.now() < pinnedUntil.current) return
    const live = [...concepts].reverse().find(c => time >= c.time && time < c.time + 90)
    if (live && live !== selected) { setSelected(live); liveParams.current = null }
  }, [time, concepts, followVideo]) // eslint-disable-line react-hooks/exhaustive-deps

  const onState = useCallback((p: WidgetParams) => { liveParams.current = p }, [])

  const share = () => {
    if (!selected) return
    const spec = { ...selected, params: liveParams.current ?? selected.params }
    const encoded = encodeSpec(spec)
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

  const askRegion = async (rect: RegionRect, done?: () => void) => {
    setBusy(true)
    try {
      pause()
      const around = cues.filter(c => Math.abs(c.start - time) < 35).map(c => c.text).join(' ')
      const r = await fetch(P + '/api/region', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text: around, time, ...rect, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json() as WidgetResponse
      if (applyBilling(spec)) return
      if (spec.error !== undefined) { setToast(`couldn't read that region: ${spec.error}`); return }
      if (spec.answer !== undefined) {
        setSelected({ widget: 'answer', title: 'about that region', explanation: spec.answer, time: spec.time, user_made: true })
      } else {
        const concept = toTimedSpec(spec)
        setConcepts(cs => mergeTimed(cs, [concept]))
        setSelected(concept)
        noteSave(spec)
      }
      setFollowVideo(false)
    } catch {
      setToast('ask endpoint offline — run: uv run serve.py')
    } finally {
      setTouchMode(false)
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
    const got = await jsonOr<TranscriptResponse | null>(
      P + `/api/transcript?video=${encodeURIComponent(videoId)}`, null)
    if (got && Array.isArray(got.cues) && got.cues.length) setCues(got.cues)
    else setToast('no transcript available for this lecture')
  }, [videoId])

  const askGlobal = async (question: string) => {
    setBusy(true)
    try {
      const around = cues.filter(c => Math.abs(c.start - time) < 35).map(c => c.text).join(' ')
      const r = await fetch(P + '/api/widget', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text: around || question, time, ask: question, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json() as WidgetResponse
      if (applyBilling(spec)) return
      if (spec.error !== undefined) { setToast(`no luck: ${spec.error}`); return }
      if (spec.answer !== undefined) {
        setSelected({ widget: 'answer', title: question, explanation: spec.answer, time: spec.time, user_made: true })
        setFollowVideo(false)
        return
      }
      const concept = toTimedSpec(spec)
      setConcepts(cs => mergeTimed(cs, [concept]))
      setSelected(concept)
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
  const askAssistant = async (question: string) => {
    const r = await fetch(P + '/api/widget', {
      method: 'POST',
      headers: requestHeaders,
      body: JSON.stringify({ video: videoId, time, ask: question, text: '', answer: true, cloud, ...engineBody }),
    })
    const spec = await r.json() as WidgetResponse
    if (spec.error !== undefined) {
      // Same wall as the study guide: a guest who has run out of metered credits is being
      // asked for an account, so let the rail open one rather than reporting a dead end.
      const needSignIn = Boolean(spec.need_account) || (Boolean(spec.need_credits) && !identity?.token)
      const err = new Error(needSignIn ? 'Sign in to ask this lecture.' : spec.error) as
        Error & { needTranscript?: boolean; needSignIn?: boolean }
      err.needTranscript = Boolean(spec.need_transcript)
      err.needSignIn = needSignIn
      throw err
    }
    return spec.answer || ''
  }

  const mintFromPassage = async ({ text, time: at, ask: intent }: { text: string; time: number; ask?: string }) => {
    setBusy(true)
    try {
      const r = await fetch(P + '/api/widget', {
        method: 'POST',
        headers: requestHeaders,
        body: JSON.stringify({ text, time: at, ask: intent, video: videoId, cloud, ...engineBody }),
      })
      const spec = await r.json() as WidgetResponse
      if (applyBilling(spec)) return false
      if (spec.error !== undefined) { setToast(`couldn't map that moment: ${spec.error}`); return false }
      const payload = spec as WidgetPayload
      const concept = toTimedSpec(payload)
      setConcepts(cs => mergeTimed(cs, [concept]))
      setSelected(concept)
      noteSave(payload)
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

  const createWidget = async (intent: string) => {
    if (!ask) return
    if (await mintFromPassage({ text: ask.text, time: ask.time, ask: intent })) setAsk(null)
  }

  const refineWidget = async (instruction: string) => {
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
      const spec = await r.json() as WidgetResponse
      if (applyBilling(spec)) return
      if (spec.error !== undefined) { setToast(`couldn't refine: ${spec.error}`); return }
      if (spec.answer !== undefined) { setToast(String(spec.answer).slice(0, 150)); return }
      const refined: TimedWidgetSpec = { ...toTimedSpec(spec), user_made: true }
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

  const [proc, setProc] = useState<IngestProc | null>(null)   // live ingest job: {state, step, widgets, error}
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => () => { if (pollRef.current) clearInterval(pollRef.current) }, [])
  const processVideo = async () => {
    setProc({ state: 'running', step: 'starting' })
    try {
      // The landing auto-starts this on mount, before the session has been restored into state.
      const token = identity?.token || (await restore())?.token
      const started = await fetch(P + '/api/ingest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ video: videoId }),
      }).then(r => r.json() as Promise<IngestProc>)
      // A refusal never becomes a job, so polling it would spin on "idle" forever.
      if (started.state === 'error') {
        // Signing in leaves the page (Google redirects), so remember to pick this back up.
        if (started.signin) sessionStorage.setItem('8kedu-auto-process', videoId)
        setProc(started)
        if (analyzed) { setToast(started.error ?? null); setTimeout(() => setToast(null), 5000) }
        return
      }
    } catch { setProc({ state: 'error', error: 'ingest endpoint offline — run serve.py' }); return }
    watchIngest()
  }
  const watchIngest = () => {
    if (pollRef.current) clearInterval(pollRef.current)
    const stop = () => {
      if (pollRef.current) clearInterval(pollRef.current)
      pollRef.current = null
    }
    const pollOnce = async () => {
      try {
        const s = await fetch(P + `/api/ingest/status?video=${videoId}`).then(r => r.json() as Promise<IngestProc>)
        setProc(s)
        if (s.state === 'done') {
          stop()
          const [cs, ss] = await Promise.all([fetchBaseConcepts(videoId), fetchSavedWidgets(videoId, undefined, identity?.token)])
          setConcepts(cur => mergeTimed(cs, [...ss, ...generatedHere(cur)]))
          if (cs.length || ss.length) setAnalyzed(true)
          void jsonArray(dataUrl(P, videoId, 'transcript.json')).then(v => setCues(v as TranscriptCue[]))
          void jsonArray(dataUrl(P, videoId, 'chapters.json')).then(v => setChapters(v as Chapter[]))
          void jsonOr<VideoMetadata | null>(dataUrl(P, videoId, 'metadata.json'), null).then(setMetadata)
        } else if (s.state === 'error') { stop(); setToast(`processing failed: ${s.error}`) }
      } catch { /* keep polling */ }
    }
    pollRef.current = setInterval(() => { void pollOnce() }, 2500)
  }

  const active = selected
  const related = catalogCard?.related ?? []
  const Widget = useWidget(active?.widget)
  const onTimelinePick = useCallback((concept: TimedWidgetSpec) => {
    setSelected(concept)
    liveParams.current = null
    setFollowVideo(true)
    pinnedUntil.current = Date.now() + 60000
    seek(concept.time)
  }, [seek])

  const exportActions: Array<[string, () => void]> = [
    ['📓 notebook', () => download('educlaw-notes.ipynb',
      buildNotebook(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes'), 'application/json')],
    ['📝 markdown', () => download('educlaw-notes.md',
      buildMarkdown(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes', location.origin), 'text/markdown')],
    ['🖥 deck / pdf', () => {
      const html = buildDeckHtml(asExported(concepts.filter(c => checked.has(c.time))), videoId, 'Interactive lecture notes')
      window.open(URL.createObjectURL(new Blob([html], { type: 'text/html' })), '_blank')
    }],
  ]
  if (isLanguageVideo(metadata)) {
    exportActions.push(['🃏 anki', () => Object.assign(document.createElement('a'),
      { href: ankiUrl(P, videoId, [...checked]), download: '' }).click()])
  }

  const controls = (
    <span style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end', minWidth: 0 }}>
      <AccountControl T={T} open={headerPanel === 'account'} onOpenChange={openAccount} identity={identity} onIdentity={setIdentity} flags={featureFlags} onFlags={setFeatureFlags} me={me} refreshMe={refreshMe}
        onKeysChanged={onKeysChanged} />
      <CloudControl T={T} open={headerPanel === 'cloud'} onOpenChange={openCloud} identity={identity} cloud={cloud} setCloud={setCloud} enableCloud={enableCloud} billing={billing} refreshBilling={refreshBilling} onIdentity={setIdentity}
        source={source} catalogue={catalogue} engineId={engineId} modelId={modelId} onChoose={chooseEngine}
        onKeysChanged={onKeysChanged} />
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
      gridTemplateColumns: railOpen && docked && !touchMode ? 'minmax(0, 1fr) minmax(340px, 380px)' : 'minmax(0, 1fr)',
      gap: 18, alignItems: 'start', position: 'relative' }}>
    <div ref={pageRef} style={{ display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0 }}>
      <SurfaceBar T={T} right={controls} />

      <header style={{ marginTop: 10 }}>
        {title && (
          <h1 style={{ fontSize: 'clamp(23px,3vw,33px)', letterSpacing: '-.03em', margin: '0', textWrap: 'balance' }}>
            {title}
          </h1>
        )}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
          {channel && <Pill T={T} color={T.acc}>{channel}</Pill>}
          {meta?.tag && <Pill T={T}>{meta.tag}</Pill>}
          {kinds.map(([k, n]) => <Pill key={k} T={T} color={widgetColor(k)}>{k} ×{n}</Pill>)}
        </div>
        <div style={{ color: T.sub, fontSize: 14, marginTop: 9, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span>
            {concepts.length} moment{concepts.length === 1 ? '' : 's'} · {chapters.length} chapter{chapters.length === 1 ? '' : 's'}
            {duration ? ` · ${formatTimelineTime(duration)}` : ''}
          </span>
          {/* the study guide plays and reads only YouTube-hosted lectures */}
          {!isUpload(videoId) && <button onClick={() => go(`view=study&v=${videoId}`)} style={{ background: 'transparent', border: `1px solid ${T.line}`,
            color: T.muted, borderRadius: 999, padding: '4px 11px', fontSize: 11.5, cursor: 'pointer' }}>read as a study guide →</button>}
        </div>
      </header>

      {/* widget workspace gets the bigger share — it's the product, the video is the source.
          Pointing at the screen inverts that: you cannot drag a box accurately around a figure
          in a quarter-width player, so touch mode gives the video the whole row. The split also
          waits until the column is wide enough to carry it (see pageRef above). */}
      <div style={{ display: 'grid', gap: 18, alignItems: 'start', position: 'relative',
        gridTemplateColumns: splitBody ? `minmax(0, 1fr) ${widgetCol}px` : '1fr' }}>
        <div style={{ minWidth: 0 }}>
          <div id="player-box" ref={playerBoxRef} tabIndex={uploadVideo ? undefined : 0}
            aria-label={uploadVideo ? undefined : 'Video player'}
            onKeyDown={handlePlayerKeyDown}
            onPointerMove={() => revealControls(shouldAutoHide())}
            onPointerDown={(e) => {
              keyboardNavRef.current = false
              const target = e.target instanceof Element ? e.target : null
              if (!uploadVideo && !target?.closest('input, textarea, select, button, a, [contenteditable]:not([contenteditable="false"]), [role="menu"], [role="menuitem"], [role="menuitemradio"], [role="slider"]')) {
                playerBoxRef.current?.focus({ preventScroll: true })
              }
              revealControls(false)
            }}
            onPointerUp={() => revealControls(shouldAutoHide())}
            onPointerLeave={() => {
              if (shouldAutoHide()) {
                if (hideTimer.current) { clearTimeout(hideTimer.current); hideTimer.current = null }
                setControlsVisible(false)
              }
            }}
            onFocus={(e) => {
              const target = e.target instanceof Element ? e.target : null
              revealControls(target?.matches(':focus-visible') ? false : shouldAutoHide())
            }}
            onBlur={(e) => {
              const next = e.relatedTarget instanceof Node ? e.relatedTarget : null
              if (!e.currentTarget.contains(next)) revealControls(shouldAutoHide())
            }}
            style={{
              position: 'relative', background: '#000', borderRadius: 14, overflow: 'hidden',
              border: touchMode ? `1px solid ${T.acc}` : `1px solid ${T.line}`,
            }}>
            <style>{`
              #player-box iframe{pointer-events:none}
              #player-box > .kedu-player-controls{top:auto;width:auto !important;height:auto !important}
              #player-box:focus-visible{outline:2px solid ${T.acc};outline-offset:2px}
            `}</style>
            <div ref={holder} />
            {!uploadVideo && (
              <>
                <div aria-hidden="true" onClick={onSurfaceClick}
                  onDoubleClick={() => toggleFullscreen()}
                  onPointerDown={(e) => {
                    pointerTypeRef.current = e.pointerType
                    if (playerMenuOpen.current) skipSurfaceClick.current = true
                  }}
                  style={{ position: 'absolute', inset: 0, zIndex: 3, cursor: 'pointer' }} />
                <PlayerControls T={T} visible={touchMode || controlsVisible} playing={playing}
                  time={time} duration={playerDuration ?? duration ?? 0} muted={muted} volume={volume}
                  touchMode={touchMode} playbackRate={playbackRate} playbackRates={playbackRates}
                  captionsSupported={captionsSupported} captionTracks={captionTracks} activeCaption={activeCaption}
                  qualityLevels={qualityLevels} quality={quality} fullscreen={fullscreen}
                  chapters={chapters} concepts={concepts} active={active}
                  typeIcons={WIDGET_ICONS} typeColors={WIDGET_COLORS} onPick={onTimelinePick}
                  onTogglePlay={togglePlay} onSeek={seek} onToggleMute={toggleMute}
                  onVolume={setVolume} onToggleTouch={() => setTouchMode(m => !m)}
                  onPlaybackRate={setPlaybackRate} onToggleCaptions={toggleCaptions}
                  onSelectCaption={setCaptionTrack} onQuality={setQuality}
                  onToggleFullscreen={toggleFullscreen} onMenuChange={onPlayerMenuChange} />
              </>
            )}
            {uploadVideo && (
              <button type="button" onClick={() => setTouchMode(m => !m)}
                aria-label={touchMode ? 'Finish touching the screen' : 'Touch the screen to ask about a region'}
                style={{
                  position: 'absolute', right: 10, top: 10, zIndex: 6,
                  background: touchMode ? T.acc : `${T.panel}dd`, color: touchMode ? T.accText : T.text,
                  border: `1px solid ${T.acc}66`, borderRadius: 999, padding: '6px 14px',
                  fontSize: 12.5, fontWeight: 600,
                }}>{touchMode ? '✕ done' : '🎯 touch the screen'}</button>
            )}
            {touchMode && <TouchOverlay T={T} onRegion={askRegion} busy={busy} />}
          </div>

          {uploadVideo && (
            <TimelineView theme={T} chapters={chapters} concepts={concepts} duration={duration} time={time}
              active={active} typeIcons={WIDGET_ICONS} typeColors={WIDGET_COLORS}
              onPick={(concept) => {
                setSelected(concept)
                liveParams.current = null
                setFollowVideo(true)
                pinnedUntil.current = Date.now() + 60000
                seek(concept.time)
              }} />
          )}
          <div style={{ marginTop: 8, display: 'grid', gap: 18, alignItems: 'start',
            gridTemplateColumns: splitExtras && related.length > 0 ? `minmax(0, 1fr) ${relatedCol}px` : '1fr' }}>
            <div style={{ minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                {(['transcript', 'moments'] as const).map(t => (
                  <button key={t} onClick={() => setTab(cur => cur === t ? null : t)} aria-expanded={tab === t} style={{
                    background: tab === t ? `${T.acc}33` : 'none',
                    border: `1px solid ${tab === t ? `${T.acc}66` : T.line}`,
                    color: tab === t ? T.text : T.muted,
                    borderRadius: 8, padding: '4px 12px', fontSize: 12.5, cursor: 'pointer',
                  }}>{t === 'moments' ? `☰ moments (${concepts.length})` : `${tab === 'transcript' ? '▾' : '▸'} transcript`}</button>
                ))}
              </div>

              {checked.size > 0 && (
                <div style={{
                  display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0 0', padding: '8px 10px',
                  background: `${T.acc}14`, border: `1px solid ${T.acc}44`, borderRadius: 10, flexWrap: 'wrap',
                }}>
                  <span style={{ fontSize: 12.5, color: T.text }}>{checked.size} selected →</span>
                  {exportActions.sort(([a], [b]) =>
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

              {tab === 'transcript' && cues.length > 0 && (
                <div style={{ marginTop: 8 }}>
                  <Transcript T={T} cues={cues} chapters={chapters} time={time} seek={seek} onAsk={setAsk} />
                </div>
              )}
              {tab === 'moments' && (
                <div style={{ marginTop: 8 }}>
                  <Moments T={T} concepts={concepts} chapters={chapters} active={selected}
                    checked={checked} setChecked={setChecked}
                    onPick={(c) => { setSelected(c); liveParams.current = null; setFollowVideo(true); pinnedUntil.current = Date.now() + 60000; seek(c.time) }} />
                </div>
              )}
              {catalogCard && (catalogCard.mentions?.length ?? 0) > 0 && (
                <Discussion T={T} mentions={catalogCard.mentions} />
              )}
            </div>
            {related.length > 0 && <RelatedVideos T={T} related={related} />}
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
                {isLanguageVideo(metadata) && Number.isFinite(active.time) && (
                  <a href={ankiUrl(P, videoId, [active.time])} download title="an Anki card: the quote, the explanation, the frame and a link back to this second"
                    style={{ border: `1px solid ${T.line}`, color: T.text, borderRadius: 8, padding: '6px 12px',
                      fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap', textDecoration: 'none', textAlign: 'center' }}>
                    Export to Anki</a>
                )}
                </span>
              </div>
              {Widget ? (
                <WidgetBoundary T={T} resetKey={widgetInstanceKey(active, refinementRevision)}>
                  <Widget key={widgetInstanceKey(active, refinementRevision)} params={active.params ?? {}} onState={(state) => onState(state as WidgetParams)} />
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
        {splitBody && (
          <ColumnResizer T={T} left={videoColWidth} width={widgetCol}
            min={widgetLimits.min} max={widgetLimits.max}
            onResize={resizeWidget} onReset={resetWidgetWidth} />
        )}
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
                onIdentity={(next) => { setIdentity(next); void processVideo() }} />}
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
