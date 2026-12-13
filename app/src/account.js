// @ts-check
// Rules for the sidebar's account menu, kept apart from the JSX so they can be tested without a
// DOM. Supabase rejects a password under six characters, so the form checks first and the error
// lands inline instead of after a round-trip.
export const MIN_PASSWORD = 6
export const MENU_WIDTH = 240

/**
 * @param {string} password
 * @param {string} confirm
 * @returns {string | null} what is wrong with the pair, or null when it can be saved
 */
export function checkPassword(password, confirm) {
  if (password.length < MIN_PASSWORD) return `use at least ${MIN_PASSWORD} characters`
  if (password !== confirm) return 'the two passwords do not match'
  return null
}

/**
 * Where the menu hangs, given the button it belongs to. The account sits at the bottom of the
 * sidebar, so the menu opens upward; the clamp keeps it on screen in the collapsed rail and on
 * a narrow window.
 * @param {{ left: number, top: number }} rect
 * @param {{ width: number, height: number }} viewport
 * @param {number} [width]
 * @returns {{ left: number, bottom: number }}
 */
export function menuAnchor(rect, viewport, width = MENU_WIDTH) {
  return {
    left: Math.max(8, Math.min(rect.left, viewport.width - width - 8)),
    bottom: viewport.height - rect.top + 8,
  }
}
