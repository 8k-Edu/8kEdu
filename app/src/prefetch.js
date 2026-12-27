// @ts-check
const P = import.meta.env.BASE_URL.replace(/\/$/, '')
const requested = new Set()

/** @param {string} vid */
export function prefetchVideo(vid) {
  if (!vid || requested.has(vid)) return
  requested.add(vid)
  void fetch(`${P}/api/catalog/video?vid=${encodeURIComponent(vid)}`).then(r => (r.ok ? r.text() : '')).catch(() => {})
}
