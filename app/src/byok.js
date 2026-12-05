export const FALLBACK_PROVIDERS = [
  { id: 'openai', label: 'OpenAI', prefix: 'sk-', vision: true,
    docs: 'https://platform.openai.com/api-keys', defaultModel: 'gpt-5' },
  { id: 'anthropic', label: 'Anthropic', prefix: 'sk-ant-', vision: true,
    docs: 'https://console.anthropic.com/settings/keys', defaultModel: 'claude-sonnet-4-5-20250929' },
  { id: 'gemini', label: 'Gemini', prefix: '', vision: true,
    docs: 'https://aistudio.google.com/apikey', defaultModel: 'gemini-3-pro-preview' },
  { id: 'openrouter', label: 'OpenRouter', prefix: 'sk-or-', vision: true,
    docs: 'https://openrouter.ai/keys', defaultModel: 'google/gemini-2.5-flash' },
  { id: 'opencode', label: 'OpenCode Console', prefix: '', vision: true,
    docs: 'https://opencode.ai/console', defaultModel: 'deepseek-v4.1-flash' },
]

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

export const fallbackProviders = () => FALLBACK_PROVIDERS.map(normaliseProvider)

export function keyState(body) {
  const listed = Array.isArray(body?.providers) ? body.providers : []
  const providers = listed.length ? listed.map(normaliseProvider) : fallbackProviders()
  const held = Array.isArray(body?.held)
    ? body.held
    : providers.filter(p => p.held).map(p => p.id)
  return { providers, held }
}

export const modelsFor = (p) => {
  const models = Array.isArray(p?.models) ? p.models : []
  return [...new Set([p?.defaultModel, ...models].filter(Boolean))]
}
