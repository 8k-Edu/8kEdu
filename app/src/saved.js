// @ts-check
// Shared saved-video list for Explore and Library. Storage can throw (private windows,
// blocked site data), so every access is guarded.
export const SAVED_KEY = 'kedu.saved'

/** @typedef {{ getItem(key: string): string | null, setItem(key: string, value: string): void }} SavedStorage */

/** @returns {SavedStorage | undefined} */
const browserStorage = () => {
  try { return globalThis.localStorage } catch { return undefined }
}

/**
 * @param {unknown} value
 * @returns {string}
 */
const videoId = (value) => typeof value === 'string' ? value.trim() : ''

/**
 * @param {unknown} value
 * @returns {string[]}
 */
const cleanList = (value) => {
  /** @type {string[]} */
  const ids = []
  if (!Array.isArray(value)) return ids
  for (const item of value) {
    const id = videoId(item)
    if (id && !ids.includes(id)) ids.push(id)
  }
  return ids
}

/**
 * @param {SavedStorage | undefined} [storage]
 * @returns {string[]}
 */
export function readSaved(storage) {
  const store = storage ?? browserStorage()
  if (!store) return []
  try {
    return cleanList(JSON.parse(store.getItem(SAVED_KEY) || '[]'))
  } catch { return [] }
}

/**
 * @param {string[]} ids
 * @param {SavedStorage | undefined} [storage]
 * @returns {void}
 */
export function writeSaved(ids, storage) {
  const store = storage ?? browserStorage()
  if (!store) return
  try { store.setItem(SAVED_KEY, JSON.stringify(cleanList(ids))) } catch { /* private window */ }
}

/**
 * @param {string[]} ids
 * @param {unknown} vid
 * @returns {string[]}
 */
export function saveVideo(ids, vid) {
  const id = videoId(vid)
  if (!id || ids.includes(id)) return ids
  return [...ids, id]
}

/**
 * @param {string[]} ids
 * @param {unknown} vid
 * @returns {string[]}
 */
export function unsaveVideo(ids, vid) {
  const id = videoId(vid)
  return id && ids.includes(id) ? ids.filter(x => x !== id) : ids
}

/**
 * @param {string[]} ids
 * @param {unknown} vid
 * @returns {string[]}
 */
export function toggleSaved(ids, vid) {
  const id = videoId(vid)
  if (!id) return ids
  return ids.includes(id) ? unsaveVideo(ids, id) : saveVideo(ids, id)
}
