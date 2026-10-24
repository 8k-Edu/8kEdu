// Where widgets are made. The dashboard and the browser extension are two faces of the same
// local server, so they offer the same three sources and the same engines inside each.
//
// The extension cannot import this file (it ships as an unbundled MV3 script), so the same
// table is repeated in extension/src/popup.js — change both together.
export const SOURCES = [
  { id: 'local', label: '🖥 local', hint: 'your own machine' },
  { id: 'cloud', label: '🔑 your own', hint: 'your ChatGPT plan or API key' },
  { id: 'kedu', label: '☁ 8kEdu', hint: 'metered, uses credits' },
]

export const ALLOW = {
  local: (id) => ['default', 'lmstudio', 'ollama'].includes(id),
  cloud: (id) => id === 'siwc' || id.startsWith('byok:'),
  kedu: (id) => ['default', 'openrouter'].includes(id),
}

export const enginesFor = (source, catalogue) =>
  (catalogue || []).filter((e) => ALLOW[source]?.(e.id))

export function emptyHint(source) {
  if (source === 'local') return 'Start LM Studio or Ollama, or run a local backend.'
  if (source === 'cloud') return 'Connect ChatGPT or add an API key in the extension popup.'
  return 'Could not reach the 8kEdu server.'
}
