// @ts-check

/**
 * A provider as the server sends it. Older servers omit most fields, so only id is required.
 *
 * @typedef {Object} ProviderRecord
 * @property {string} id
 * @property {string} [label]
 * @property {string} [prefix]
 * @property {string} [docs]
 * @property {boolean} [vision]
 * @property {string[]} [models]
 * @property {string} [default_model]
 * @property {string} [defaultModel]
 * @property {string} [model]
 * @property {boolean} [held]
 */

/**
 * @typedef {Object} Provider
 * @property {string} id
 * @property {string} label
 * @property {string} prefix
 * @property {string} docs
 * @property {boolean} vision
 * @property {string[]} models
 * @property {string} defaultModel
 * @property {boolean} held
 */

/** @type {ProviderRecord[]} */
export const FALLBACK_PROVIDERS = [
  { id: 'openai', label: 'OpenAI', prefix: 'sk-', vision: true,
    docs: 'https://platform.openai.com/api-keys', defaultModel: 'gpt-5' },
  { id: 'anthropic', label: 'Anthropic', prefix: 'sk-ant-', vision: true,
    docs: 'https://console.anthropic.com/settings/keys', defaultModel: 'claude-sonnet-4-5-20250929' },
  { id: 'gemini', label: 'Gemini', prefix: '', vision: true,
    docs: 'https://aistudio.google.com/apikey', defaultModel: 'gemini-helium' },
  { id: 'openrouter', label: 'OpenRouter', prefix: 'sk-or-', vision: true,
    docs: 'https://openrouter.ai/keys', defaultModel: 'nvidia/nemotron-3.5-super-vl:free' },
  { id: 'opencode', label: 'OpenCode Console', prefix: '', vision: true,
    docs: 'https://opencode.ai/console', defaultModel: 'deepseek-v4.1-flash' },
]

/**
 * @param {ProviderRecord} p
 * @returns {Provider}
 */
export const normaliseProvider = (p) => {
  const known = FALLBACK_PROVIDERS.find(f => f.id === p.id)
  return {
    id: p.id,
    label: p.label || p.id,
    prefix: p.prefix ?? known?.prefix ?? '',
    docs: p.docs || known?.docs || '',
    vision: typeof p.vision === 'boolean' ? p.vision : known?.vision === true,
    models: Array.isArray(p.models) ? p.models : [],
    defaultModel: p.default_model || p.model || known?.defaultModel || '',
    held: p.held === true,
  }
}

/**
 * @returns {Provider[]}
 */
export const fallbackProviders = () => FALLBACK_PROVIDERS.map(normaliseProvider)

/**
 * @param {unknown} body
 * @returns {{ providers: Provider[], held: string[] }}
 */
export function keyState(body) {
  const source = /** @type {{ providers?: ProviderRecord[], held?: string[] } | null | undefined} */ (body)
  const listedProviders = source?.providers
  const listed = Array.isArray(listedProviders) ? listedProviders : []
  const providers = listed.length ? listed.map(normaliseProvider) : fallbackProviders()
  const listedHeld = source?.held
  const held = Array.isArray(listedHeld)
    ? listedHeld
    : providers.filter(p => p.held).map(p => p.id)
  return { providers, held }
}

/**
 * @param {string|null|undefined} value
 * @returns {value is string}
 */
const isPresent = (value) => Boolean(value)

/**
 * @param {Partial<ProviderRecord>|null|undefined} p
 * @returns {string[]}
 */
export const modelsFor = (p) => {
  const models = Array.isArray(p?.models) ? p.models : []
  return [...new Set([p?.defaultModel, ...models].filter(isPresent))]
}
