// @ts-check

/** @typedef {import('./refinement.js').WidgetSpec} WidgetSpec */

/**
 * @typedef {Object} TimelinePoint
 * @property {number|null} [start]
 * @property {number|null} [end]
 */

// `typeof` is redundant with Number.isFinite at runtime; it lets TS narrow to number.
/**
 * @param {unknown} value
 * @returns {value is number}
 */
const isFiniteNumber = (value) => typeof value === 'number' && Number.isFinite(value)

/**
 * @param {unknown} value
 * @returns {value is number}
 */
const isFinitePositive = (value) => isFiniteNumber(value) && value > 0

/**
 * @param {TimelinePoint[]} items
 * @returns {number|null}
 */
const maxEndpoint = (items) => {
  const endpoints = items
    .map(item => item?.end ?? item?.start)
    .filter(isFinitePositive)
  return endpoints.length ? Math.max(...endpoints) : null
}

/**
 * @param {{
 *   ingestDuration?: number|null,
 *   playerDuration?: number|null,
 *   cues?: TimelinePoint[]|null,
 *   chapters?: TimelinePoint[]|null,
 * }} [options]
 * @returns {number|null}
 */
export function resolveTimelineDuration({
  ingestDuration,
  playerDuration,
  cues = [],
  chapters = [],
} = {}) {
  if (isFinitePositive(ingestDuration)) return ingestDuration
  const cueEnd = maxEndpoint(Array.isArray(cues) ? cues : [])
  const chapterEnd = maxEndpoint(Array.isArray(chapters) ? chapters : [])
  const endpoints = [playerDuration, cueEnd, chapterEnd].filter(isFinitePositive)
  return endpoints.length ? Math.max(...endpoints) : null
}

/**
 * @param {unknown} duration
 * @returns {duration is number}
 */
export function hasTimelineDuration(duration) {
  return isFinitePositive(duration)
}

/**
 * @param {number|null|undefined} currentDuration
 * @param {number|null|undefined} nextDuration
 * @returns {number|null}
 */
export function latestPlayerDuration(currentDuration, nextDuration) {
  if (!isFinitePositive(nextDuration)) return isFinitePositive(currentDuration) ? currentDuration : null
  if (!isFinitePositive(currentDuration)) return nextDuration
  return Math.max(currentDuration, nextDuration)
}

/**
 * @param {number} value
 * @param {number} min
 * @param {number} max
 * @returns {number}
 */
const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

/**
 * @param {number|null|undefined} time
 * @param {number|null|undefined} duration
 * @returns {number|null}
 */
export function timelineTickPercent(time, duration) {
  if (!hasTimelineDuration(duration) || !isFiniteNumber(time)) return null
  return (clamp(time, 0, duration) / duration) * 100
}

/**
 * @param {number} clientX
 * @param {{ left: number, width: number }} rect
 * @param {number|null|undefined} duration
 * @returns {number|null}
 */
export function timelineSeekTime(clientX, rect, duration) {
  if (!hasTimelineDuration(duration) || !rect.width || !isFiniteNumber(clientX)) return null
  return clamp((clientX - rect.left) / rect.width, 0, 1) * duration
}

/**
 * @param {number|null|undefined} time
 * @param {number|null|undefined} duration
 * @returns {number|null}
 */
export function timelinePlayheadPercent(time, duration) {
  if (!hasTimelineDuration(duration) || !isFiniteNumber(time)) return null
  return (clamp(time, 0, duration) / duration) * 100
}

/**
 * @param {TimelinePoint|null|undefined} chapter
 * @param {number|null|undefined} duration
 * @returns {{ left: number, width: number } | null}
 */
export function chapterTimelineRange(chapter, duration) {
  if (!hasTimelineDuration(duration) || !chapter || !isFiniteNumber(chapter.start)) return null
  const rawEnd = chapter.end == null ? duration : chapter.end
  if (!isFiniteNumber(rawEnd)) return null
  const start = clamp(chapter.start, 0, duration)
  const end = clamp(rawEnd, 0, duration)
  return {
    left: (start / duration) * 100,
    width: (Math.max(0, end - start) / duration) * 100,
  }
}

/**
 * @param {WidgetSpec} concept
 * @param {boolean} isActive
 * @param {Record<string, string>} [typeColors]
 * @returns {{ background: string, boxShadow: string }}
 */
export function timelineTickAppearance(concept, isActive, typeColors = {}) {
  const typeColor = typeColors[concept.widget]
  return {
    background: concept.user_made ? '#e3b341' : (typeColor ?? '#6e7681'),
    boxShadow: isActive ? `0 0 10px ${typeColor ?? '#2f81f7'}` : 'none',
  }
}

/**
 * @param {unknown} value
 * @returns {WidgetSpec[]}
 */
const asArray = (value) => (Array.isArray(value) ? value : [])

/**
 * @param {WidgetSpec|null|undefined} concept
 * @returns {string}
 */
const fallbackKey = (concept) => `${concept?.widget}@${Math.round(concept?.time ?? 0)}`

/**
 * @param {WidgetSpec|null|undefined} concept
 * @returns {string}
 */
export function conceptKey(concept) {
  return concept?.id ?? fallbackKey(concept)
}

// Pipeline concepts (data/<video>/concepts.json) carry no id, so a saved widget claims the
// slot it occupies by widget+second, or by an explicit replaces_key when a refinement
// changed the widget type. See agent/widget_store.py for where the ids come from.
/**
 * @param {unknown} base
 * @param {unknown} saved
 * @returns {WidgetSpec[]}
 */
export function mergeConcepts(base, saved) {
  const savedConcepts = asArray(saved)
  /** @type {Set<string>} */
  const shadowed = new Set()
  for (const concept of savedConcepts) {
    shadowed.add(fallbackKey(concept))
    if (concept.replaces_key) shadowed.add(concept.replaces_key)
  }
  /** @type {Map<string, WidgetSpec>} */
  const byKey = new Map()
  for (const concept of asArray(base)) {
    if (shadowed.has(fallbackKey(concept)) || shadowed.has(conceptKey(concept))) continue
    byKey.set(conceptKey(concept), concept)
  }
  for (const concept of savedConcepts) byKey.set(conceptKey(concept), concept)
  return [...byKey.values()].sort((a, b) => (a.time ?? 0) - (b.time ?? 0))
}

/**
 * @param {number|null|undefined} time
 * @returns {string}
 */
export function formatTimelineTime(time) {
  const seconds = Math.max(0, Math.floor(isFiniteNumber(time) ? time : 0))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const remainder = seconds % 60
  return hours
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`
    : `${minutes}:${String(remainder).padStart(2, '0')}`
}
