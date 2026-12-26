// @ts-check
// The app's top-level destinations. Each is a query string for go() in surface.tsx, so a deep
// link and a sidebar click land on the same URL.
import { videoFromLocation } from './route.js'
/**
 * @typedef {{ id: string, label: string, icon: string, query: string }} NavItem
 * @typedef {{ open: number, collapsed: number, min: number, max: number }} RailWidth
 * @typedef {{ getItem(key: string): string | null, setItem(key: string, value: string): void }} WebStorage
 */

export const DEFAULT_LECTURE = 'kCc8FmEb1nY'

/** @type {NavItem[]} */
export const NAV_ITEMS = [
  { id: 'home', label: 'Home', icon: '⌂', query: '' },
  { id: 'explore', label: 'Explore', icon: '◎', query: 'view=explore' },
  { id: 'feeds', label: 'Feeds', icon: '≋', query: 'view=explore&feeds=1' },
  { id: 'library', label: 'Library', icon: '▤', query: 'view=library' },
  { id: 'guides', label: 'Study guides', icon: '❏', query: 'view=guides' },
  { id: 'lab', label: 'Lab', icon: '⚗', query: `v=${DEFAULT_LECTURE}` },  // see labQuery
]

// Older surfaces that stay reachable but do not earn a top-level slot.
/** @type {NavItem[]} */
export const MORE_ITEMS = [
  { id: 'learn', label: 'Learn a subject', icon: '✎', query: 'view=learn' },
  { id: 'community', label: 'Community', icon: '⑃', query: 'view=community' },
  { id: 'agent', label: 'Agent live', icon: '●', query: 'view=agent' },
  { id: 'graph', label: 'Concept graph', icon: '⌬', query: 'view=graph' },
  { id: 'about', label: 'About 8kEdu', icon: 'ⓘ', query: 'view=about' },
]

/** @type {Record<string, string>} */
const VIEW_TO_ITEM = {
  explore: 'explore', library: 'library', guides: 'guides', study: 'guides', concept: 'guides',
  learn: 'learn', community: 'community', agent: 'agent', graph: 'graph', perf: 'graph', about: 'about',
}

/**
 * @param {string} search
 * @param {string} [pathname]
 * @returns {string | null}
 */
export function activeItem(search, pathname = '') {
  const p = new URLSearchParams(search)
  const view = p.get('view')
  if (view === 'explore' && p.get('feeds')) return 'feeds'
  if (view) return VIEW_TO_ITEM[view] || null
  return videoFromLocation(pathname, search) ? 'lab' : 'home'
}

const LECTURE_KEY = 'kedu.lastLecture'

/**
 * @param {unknown} v
 * @returns {v is string}
 */
export const isVideoId = (v) => typeof v === 'string' && /^[\w-]{11}$/.test(v)

// The lab item reopens the lecture you were last in rather than always the sample.
/**
 * @param {string} search
 * @param {WebStorage} [storage]
 * @param {string} [pathname]
 * @returns {string}
 */
export function labQuery(search, storage = globalThis.localStorage, pathname = '') {
  const here = videoFromLocation(pathname, search)
  if (isVideoId(here)) {
    try { storage?.setItem(LECTURE_KEY, here) } catch { /* private window */ }
    return `v=${here}`
  }
  let last = null
  try { last = storage?.getItem(LECTURE_KEY) } catch { /* private window */ }
  return `v=${isVideoId(last) ? last : DEFAULT_LECTURE}`
}

const COLLAPSE_KEY = 'kedu.sidebar.collapsed'

/**
 * @param {WebStorage} [storage]
 * @returns {boolean}
 */
export function readCollapsed(storage = globalThis.localStorage) {
  try { return storage?.getItem(COLLAPSE_KEY) === '1' } catch { return false }
}

/**
 * @param {boolean} value
 * @param {WebStorage} [storage]
 * @returns {void}
 */
export function writeCollapsed(value, storage = globalThis.localStorage) {
  try { storage?.setItem(COLLAPSE_KEY, value ? '1' : '0') } catch { /* private window */ }
}

/** @type {RailWidth} */
export const RAIL_WIDTH = { open: 216, collapsed: 64, min: 180, max: 380 }

// The dragged width and whether the sidebar is hidden outright, both remembered per browser.
// Storage can throw (private windows, blocked site data), so every access is guarded.
const WIDTH_KEY = 'kedu.sidebar.width'
const HIDDEN_KEY = 'kedu.sidebar.hidden'

/**
 * @param {unknown} w
 * @returns {number}
 */
export const clampWidth = (w) => Math.round(Math.min(RAIL_WIDTH.max, Math.max(RAIL_WIDTH.min, Number(w) || RAIL_WIDTH.open)))

/**
 * @param {WebStorage} [storage]
 * @returns {number}
 */
export function readWidth(storage = globalThis.localStorage) {
  try { return clampWidth(storage?.getItem(WIDTH_KEY) ?? RAIL_WIDTH.open) } catch { return RAIL_WIDTH.open }
}

/**
 * @param {unknown} value
 * @param {WebStorage} [storage]
 * @returns {void}
 */
export function writeWidth(value, storage = globalThis.localStorage) {
  try { storage?.setItem(WIDTH_KEY, String(clampWidth(value))) } catch { /* private window */ }
}

/**
 * @param {WebStorage} [storage]
 * @returns {boolean}
 */
export function readHidden(storage = globalThis.localStorage) {
  try { return storage?.getItem(HIDDEN_KEY) === '1' } catch { return false }
}

/**
 * @param {boolean} value
 * @param {WebStorage} [storage]
 * @returns {void}
 */
export function writeHidden(value, storage = globalThis.localStorage) {
  try { storage?.setItem(HIDDEN_KEY, value ? '1' : '0') } catch { /* private window */ }
}

// Dragging the edge past this collapses the sidebar to its icon rail instead of a cramped width.
export const COLLAPSE_BELOW = 130
export const NARROW_PX = 760
// Below this a docked assistant leaves the reader too little page; between the two it floats.
export const RAIL_DOCK_PX = 1200

/**
 * The assistant's shape at a viewport width. A 1080-wide portrait monitor is wide enough to
 * float the panel, so it must not be mistaken for a phone and get a full-width sheet (8KE-82).
 * @param {number} width
 * @returns {'sheet' | 'float' | 'dock'}
 */
export function railMode(width) {
  if (!(width >= NARROW_PX)) return 'sheet'
  return width >= RAIL_DOCK_PX ? 'dock' : 'float'
}
