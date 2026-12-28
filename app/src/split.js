// @ts-check

export const COLUMN_GAP = 18
export const MIN_WIDGET = 320
export const MIN_VIDEO = 380
export const MAX_WIDGET_SHARE = 0.65
const KEY = 'kedu.video.widget.width'

/**
 * @param {number} pageWidth
 * @returns {{ min: number, max: number }}
 */
export function widgetBounds(pageWidth) {
  const width = Number.isFinite(pageWidth) ? Math.max(0, pageWidth) : 0
  const available = Math.max(0, width - COLUMN_GAP)
  const max = Math.max(MIN_WIDGET, Math.min(available - MIN_VIDEO, Math.round(available * MAX_WIDGET_SHARE)))
  const min = Math.min(MIN_WIDGET, max)
  return { min, max }
}

/**
 * @param {unknown} width
 * @param {number} pageWidth
 * @returns {number}
 */
export function clampWidgetWidth(width, pageWidth) {
  const { min, max } = widgetBounds(pageWidth)
  const value = Number(width)
  return Math.round(Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : min)
}

/**
 * @param {number} pageWidth
 * @returns {number}
 */
export function defaultWidgetWidth(pageWidth) {
  const raw = Math.round(Math.min(580, Math.max(440, pageWidth * 0.10 + 394)))
  return clampWidgetWidth(raw, pageWidth)
}

/**
 * @param {Storage} [storage]
 * @returns {number | null}
 */
export function readWidgetWidth(storage = globalThis.localStorage) {
  try {
    const raw = storage?.getItem(KEY)
    if (!raw) return null
    const value = Number(raw)
    return Number.isFinite(value) ? value : null
  } catch { return null }
}

/**
 * @param {number} width
 * @param {Storage} [storage]
 */
export function writeWidgetWidth(width, storage = globalThis.localStorage) {
  try { storage?.setItem(KEY, String(Math.round(width))) } catch { /* private window */ }
}

/**
 * @param {Storage} [storage]
 */
export function clearWidgetWidth(storage = globalThis.localStorage) {
  try { storage?.removeItem(KEY) } catch { /* private window */ }
}
