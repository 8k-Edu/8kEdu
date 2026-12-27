// @ts-check
/**
 * @typedef {{ from: string }} HistoryEntry
 */

/**
 * @param {string} search
 * @returns {string}
 */
const normalize = (search) => {
  const raw = String(search || '').replace(/^\?/, '')
  if (!raw) return ''
  const params = new URLSearchParams(raw)
  const sorted = [...params.entries()].sort((a, b) => {
    if (a[0] !== b[0]) return a[0] < b[0] ? -1 : 1
    return a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0
  })
  return new URLSearchParams(sorted).toString()
}

/**
 * @param {string} search
 * @returns {HistoryEntry}
 */
export const entryFor = (search) => ({ from: search })

/**
 * @param {string} a
 * @param {string} b
 * @returns {boolean}
 */
export const sameSearch = (a, b) => normalize(a) === normalize(b)

/**
 * @param {unknown} state
 * @param {string} here
 * @returns {string | null}
 */
export const backTarget = (state, here) => {
  if (typeof state !== 'object' || state === null) return null
  const from = /** @type {{ from?: unknown }} */ (state).from
  if (typeof from !== 'string') return null
  if (sameSearch(from, here)) return null
  return from
}

/**
 * @param {string | null | undefined} from
 * @returns {string}
 */
export const backLabel = (from) => {
  if (typeof from !== 'string') return 'back'
  const raw = from.replace(/^\?/, '')
  if (!raw) return 'Home'
  const p = new URLSearchParams(raw)
  const view = p.get('view')
  if (view === 'explore') return p.get('feeds') ? 'Feeds' : 'Explore'
  if (view === 'study') return 'study guide'
  if (view === 'library') return p.get('watch') ? 'the video' : 'the list'
  if (view === 'quality') return 'EDU-METER'
  if (view === 'guides') return 'Study guides'
  if (view === 'about') return 'About'
  if (view === 'concept') return 'concept'
  if (view === 'learn') return 'Learn'
  if (view === 'community') return 'Community'
  if (view === 'agent') return 'Agent live'
  if (view === 'graph') return 'Concept graph'
  if (view === 'perf') return 'Perf'
  if (view === 'embed') return 'embed'
  if (p.has('v')) return 'the lecture'
  return 'back'
}

/**
 * @param {string | null | undefined} from
 * @returns {string}
 */
export const backText = (from) => {
  const label = backLabel(from)
  return label === 'back' ? '← back' : `← back to ${label}`
}
