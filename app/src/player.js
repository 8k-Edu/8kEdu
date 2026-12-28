// @ts-check

export const FALLBACK_PLAYBACK_RATES = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2]

/**
 * @typedef {Object} CaptionTrack
 * @property {string} key
 * @property {string} languageCode
 * @property {string} [displayName]
 * @property {string} [languageName]
 * @property {string} [kind]
 */

/**
 * @typedef {Object} ActiveCaption
 * @property {string} languageCode
 * @property {string} [kind]
 */

/**
 * @typedef {{type:'togglePlay'}|{type:'seekBy', seconds:number}|{type:'volumeBy', delta:number}|{type:'toggleMute'}|{type:'toggleFullscreen'}|{type:'toggleCaptions'}|{type:'seekPercent', percent:number}} PlayerAction
 */

/**
 * @typedef {Object} QualityCapableApi
 * @property {() => unknown} [getAvailableQualityLevels]
 * @property {(min: string, max: string) => void} [setPlaybackQualityRange]
 * @property {(quality: string) => void} [setPlaybackQuality]
 */

/**
 * @param {unknown} value
 * @returns {value is number}
 */
const isFinitePositive = value => typeof value === 'number' && Number.isFinite(value) && value > 0

/**
 * @param {unknown} raw
 * @returns {number[]}
 */
export const normalizePlaybackRates = raw => {
  if (!Array.isArray(raw)) return [...FALLBACK_PLAYBACK_RATES]
  const rates = [...new Set(raw.filter(isFinitePositive))].sort((a, b) => a - b)
  return rates.length ? rates : [...FALLBACK_PLAYBACK_RATES]
}

/**
 * @param {number} rate
 * @returns {string}
 */
export const formatPlaybackRate = rate => isFinitePositive(rate) ? `${Number(rate.toFixed(2))}x` : '1x'

const QUALITY_LABELS = /** @type {Record<string, string>} */ ({
  highres: '4K',
  hd2160: '2160p',
  hd1440: '1440p',
  hd1080: '1080p',
  hd720: '720p',
  large: '480p',
  medium: '360p',
  small: '240p',
  tiny: '144p',
  auto: 'Auto',
  default: 'Auto',
})

/**
 * @param {string|null|undefined} level
 * @returns {string}
 */
export const qualityLabel = level => {
  if (typeof level !== 'string' || !level) return 'Auto'
  return QUALITY_LABELS[level] || level
}

// YouTube removed quality selection from the IFrame API, so only enable it when a player
// actually reports levels and exposes a setter.
/**
 * @param {QualityCapableApi|null|undefined} api
 * @returns {string[]}
 */
export const availableQualityLevels = api => {
  if (!api) return []
  const canSet = typeof api.setPlaybackQualityRange === 'function' || typeof api.setPlaybackQuality === 'function'
  if (typeof api.getAvailableQualityLevels !== 'function' || !canSet) return []
  try {
    const raw = api.getAvailableQualityLevels()
    if (!Array.isArray(raw)) return []
    return [...new Set(raw.filter((level) => typeof level === 'string' && level && level !== 'auto' && level !== 'default'))]
  } catch {
    return []
  }
}

/**
 * @param {unknown} raw
 * @returns {CaptionTrack[]}
 */
export const parseCaptionTracks = raw => {
  if (!Array.isArray(raw)) return []
  /** @type {CaptionTrack[]} */
  const tracks = []
  const seen = new Set()
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const record = /** @type {Record<string, unknown>} */ (item)
    const languageCode = typeof record.languageCode === 'string' ? record.languageCode.trim() : ''
    if (!languageCode) continue
    const displayName = typeof record.displayName === 'string' && record.displayName.trim() ? record.displayName.trim() : undefined
    const languageName = typeof record.languageName === 'string' && record.languageName.trim() ? record.languageName.trim() : undefined
    const kind = typeof record.kind === 'string' && record.kind.trim() ? record.kind.trim() : undefined
    const key = `${languageCode}:${kind || ''}:${displayName || languageName || ''}`
    if (seen.has(key)) continue
    seen.add(key)
    tracks.push({
      key,
      languageCode,
      ...(displayName ? { displayName } : {}),
      ...(languageName ? { languageName } : {}),
      ...(kind ? { kind } : {}),
    })
  }
  return tracks
}

/**
 * @param {unknown} raw
 * @returns {ActiveCaption|null}
 */
export const parseActiveCaption = raw => {
  if (typeof raw === 'string') return raw.trim() ? { languageCode: raw.trim() } : null
  if (!raw || typeof raw !== 'object') return null
  const record = /** @type {Record<string, unknown>} */ (raw)
  const languageCode = typeof record.languageCode === 'string' ? record.languageCode.trim() : ''
  if (!languageCode) return null
  const kind = typeof record.kind === 'string' && record.kind.trim() ? record.kind.trim() : undefined
  return kind ? { languageCode, kind } : { languageCode }
}

/**
 * @param {CaptionTrack} track
 * @returns {string}
 */
export const captionTrackLabel = track => track.displayName || track.languageName || track.languageCode

/**
 * @param {CaptionTrack[]} tracks
 * @param {ActiveCaption|null} active
 * @returns {CaptionTrack|null}
 */
export const findActiveCaptionTrack = (tracks, active) => {
  if (!active) return null
  const exact = tracks.find(t => t.languageCode === active.languageCode && (t.kind || '') === (active.kind || ''))
  return exact || tracks.find(t => t.languageCode === active.languageCode) || null
}

/**
 * @param {CaptionTrack[]} tracks
 * @param {ActiveCaption|null} active
 * @param {CaptionTrack} track
 * @returns {boolean}
 */
export const isCaptionTrackActive = (tracks, active, track) => {
  const activeTrack = findActiveCaptionTrack(tracks, active)
  return activeTrack ? activeTrack.key === track.key : Boolean(active && active.languageCode === track.languageCode)
}

/**
 * @param {string} key
 * @param {{ctrlKey?: boolean, metaKey?: boolean, altKey?: boolean}} [modifiers]
 * @returns {PlayerAction|null}
 */
export const playerShortcut = (key, { ctrlKey = false, metaKey = false, altKey = false } = {}) => {
  if (ctrlKey || metaKey || altKey) return null
  if (key === ' ' || key === 'Spacebar' || key === 'Space') return { type: 'togglePlay' }
  const lower = key.length === 1 ? key.toLowerCase() : key
  switch (lower) {
    case 'k': return { type: 'togglePlay' }
    case 'j': return { type: 'seekBy', seconds: -10 }
    case 'l': return { type: 'seekBy', seconds: 10 }
    case 'ArrowLeft': return { type: 'seekBy', seconds: -5 }
    case 'ArrowRight': return { type: 'seekBy', seconds: 5 }
    case 'ArrowUp': return { type: 'volumeBy', delta: 5 }
    case 'ArrowDown': return { type: 'volumeBy', delta: -5 }
    case 'm': return { type: 'toggleMute' }
    case 'f': return { type: 'toggleFullscreen' }
    case 'c': return { type: 'toggleCaptions' }
  }
  if (key.length === 1 && key >= '0' && key <= '9') return { type: 'seekPercent', percent: Number(key) * 10 }
  return null
}
