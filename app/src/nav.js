// The app's top-level destinations. Each is a query string for go() in surface.jsx, so a deep
// link and a sidebar click land on the same URL.
export const DEFAULT_LECTURE = 'kCc8FmEb1nY'

export const NAV_ITEMS = [
  { id: 'home', label: 'Home', icon: '⌂', query: '' },
  { id: 'explore', label: 'Explore', icon: '◎', query: 'view=explore' },
  { id: 'feeds', label: 'Feeds', icon: '≋', query: 'view=explore&feeds=1' },
  { id: 'library', label: 'Library', icon: '▤', query: 'view=library' },
  { id: 'guides', label: 'Study guides', icon: '❏', query: 'view=guides' },
  { id: 'lab', label: 'Lab', icon: '⚗', query: `v=${DEFAULT_LECTURE}` },  // see labQuery
]

// Older surfaces that stay reachable but do not earn a top-level slot.
export const MORE_ITEMS = [
  { id: 'learn', label: 'Learn a subject', icon: '✎', query: 'view=learn' },
  { id: 'community', label: 'Community', icon: '⑃', query: 'view=community' },
  { id: 'agent', label: 'Agent live', icon: '●', query: 'view=agent' },
  { id: 'graph', label: 'Concept graph', icon: '⌬', query: 'view=graph' },
  { id: 'about', label: 'About 8kEdu', icon: 'ⓘ', query: 'view=about' },
]

const VIEW_TO_ITEM = {
  explore: 'explore', library: 'library', guides: 'guides', study: 'guides', concept: 'guides',
  learn: 'learn', community: 'community', agent: 'agent', graph: 'graph', perf: 'graph', about: 'about',
}

export function activeItem(search) {
  const p = new URLSearchParams(search)
  const view = p.get('view')
  if (view === 'explore' && p.get('feeds')) return 'feeds'
  if (view) return VIEW_TO_ITEM[view] || null
  return p.get('v') ? 'lab' : 'home'
}

const LECTURE_KEY = 'kedu.lastLecture'
const isVideoId = (v) => typeof v === 'string' && /^[\w-]{11}$/.test(v)

// The lab item reopens the lecture you were last in rather than always the sample.
export function labQuery(search, storage = globalThis.localStorage) {
  const here = new URLSearchParams(search).get('v')
  if (isVideoId(here)) {
    try { storage?.setItem(LECTURE_KEY, here) } catch { /* private window */ }
    return `v=${here}`
  }
  let last = null
  try { last = storage?.getItem(LECTURE_KEY) } catch { /* private window */ }
  return `v=${isVideoId(last) ? last : DEFAULT_LECTURE}`
}

const COLLAPSE_KEY = 'kedu.sidebar.collapsed'

export function readCollapsed(storage = globalThis.localStorage) {
  try { return storage?.getItem(COLLAPSE_KEY) === '1' } catch { return false }
}

export function writeCollapsed(value, storage = globalThis.localStorage) {
  try { storage?.setItem(COLLAPSE_KEY, value ? '1' : '0') } catch { /* private window */ }
}

export const RAIL_WIDTH = { open: 216, collapsed: 64 }
export const NARROW_PX = 760
