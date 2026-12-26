// @ts-check
// Where widgets are made. The dashboard and the browser extension are two faces of the same
// local server, so they offer the same three sources and the same engines inside each.
//
// The extension cannot import this file (it ships as an unbundled MV3 script), so the same
// table is repeated in extension/src/popup.js — change both together.

/** @typedef {'local' | 'cloud' | 'kedu'} SourceId */
/** @typedef {{ id: SourceId, label: string, hint: string }} Source */
/** @typedef {{ id: string }} Engine */

/** @type {Source[]} */
export const SOURCES = [
  { id: 'local', label: '🖥 local', hint: 'your own machine' },
  { id: 'cloud', label: '🔑 your own', hint: 'your own provider key' },
  { id: 'kedu', label: '☁ 8kEdu', hint: 'metered, uses credits' },
]

/** @type {Record<string, (id: string) => boolean>} */
export const ALLOW = {
  local: (id) => ['default', 'lmstudio', 'ollama'].includes(id),
  cloud: (id) => id === 'siwc' || id.startsWith('byok:'),
  kedu: (id) => ['default', 'openrouter'].includes(id),
}

/**
 * @param {string} source
 * @param {Engine[] | null | undefined} catalogue
 * @returns {Engine[]}
 */
export const enginesFor = (source, catalogue) =>
  (catalogue || []).filter((e) => ALLOW[source]?.(e.id))

/**
 * @param {string} source
 * @returns {string}
 */
export function emptyHint(source) {
  if (source === 'local') return 'Start LM Studio or Ollama, or run a local backend.'
  if (source === 'cloud') return 'Add an OpenAI, Anthropic, Gemini or OpenRouter key.'
  return 'Could not reach the 8kEdu server.'
}
