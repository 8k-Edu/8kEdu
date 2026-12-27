// @ts-check
/** @typedef {import('./surface').TimedWidgetSpec} TimedWidgetSpec */

/** @param {unknown} obj */
export const encodeSpec = (obj) => btoa(unescape(encodeURIComponent(JSON.stringify(obj))))

/** @param {string} s */
export const decodeSpec = (s) => JSON.parse(decodeURIComponent(escape(atob(s))))

/** @returns {TimedWidgetSpec | null} */
export function specFromHash() {
  const m = location.hash.match(/#s=(.+)/)
  if (!m) return null
  try { return /** @type {TimedWidgetSpec} */ (decodeSpec(m[1])) } catch { return null }
}
