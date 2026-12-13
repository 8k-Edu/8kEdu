// @ts-check
// One definition of the modes, the storage keys and the three read-only calls the popup and the
// side panel both make. Each surface owns only its own DOM; everything they must agree on —
// storage contract, endpoints, credit ceiling — lives here so the two cannot drift.
window.KeduConfig = /** @returns {KeduConfig} */ (() => {
  // Where widgets are made is one choice with three answers. "local" and "your own" are the
  // same machine — API keys are held in that process — so only 8kEdu talks to a remote.
  const OWN = { api: 'http://localhost:8756', app: 'http://localhost:5173' }
  // The hosted dashboard moved to its own domain; its API has not followed yet, so the two
  // halves of this address genuinely point at different hosts.
  const KEDU = { api: 'https://dev.perspectivity.co/8kedu', app: 'https://8kedu.com' }
  const MODES = { local: OWN, cloud: KEDU }  // the older two-way contract, still read on upgrade
  /** @type {KeduSourceInfo[]} */
  const SOURCES = [
    { id: 'local', label: 'local', hint: 'your own machine' },
    { id: 'cloud', label: 'your own', hint: 'your own provider key' },
    { id: 'kedu', label: '8kEdu', hint: 'metered, uses credits' },
  ]
  /** @type {Record<string, ((id: string) => boolean) | undefined>} */
  const ALLOW = {
    local: (id) => ['default', 'lmstudio', 'ollama'].includes(id),
    cloud: (id) => id === 'siwc' || id.startsWith('byok:'),
    kedu: (id) => ['default', 'openrouter'].includes(id),
  }
  /** @type {Record<KeduSource, string>} */
  const EMPTY_HINT = {
    local: 'Start LM Studio or Ollama, or run a local backend.',
    cloud: 'Add a provider key.',
    kedu: 'Could not reach the 8kEdu server.',
  }
  const CREDIT_FULL = 20
  /** @type {(keyof KeduStorage)[]} */
  const KEYS = ['api', 'app', 'ownApi', 'ownApp', 'source', 'picks',
                'token', 'handle', 'mode', 'engine', 'model', 'panelOnClick']
  /** @type {KeduConfig['trim']} */
  const trim = (url) => String(url || '').replace(/\/$/, '')
  /** @type {KeduConfig['modeOf']} */
  const modeOf = (url) => (/localhost|127\.0\.0\.1/.test(url) ? 'local' : 'cloud')
  /** @type {KeduConfig['addressFor']} */
  const addressFor = (source, own) => (source === 'kedu' ? KEDU : (own || OWN))
  // Which server answers for a source. "local" and "your own" are both this machine — API keys
  // live in that process, so asking 8kEdu for them returns nothing and the picker looks empty.
  /** @type {KeduConfig['apiFor']} */
  const apiFor = (source, own) => trim(addressFor(source, own).api)
  /** @type {KeduConfig['appFor']} */
  const appFor = (source, own) => trim(addressFor(source, own).app)
  /** @type {KeduConfig['enginesFor']} */
  const enginesFor = (source, catalogue) => (catalogue || []).filter(e => ALLOW[source]?.(e.id))

  /**
   * @template [T=unknown]
   * @param {string} url
   * @param {RequestInit} [init]
   * @returns {Promise<KeduFetchResult<T>>}
   */
  async function get(url, init) {
    try {
      const res = await fetch(url, init)
      return { ok: res.ok, status: res.status, data: res.ok ? await res.json() : null }
    } catch (error) {
      return { ok: false, error: String(/** @type {{ message?: unknown }} */ (error)?.message || error) }
    }
  }

  return {
    MODES,
    OWN,
    KEDU,
    SOURCES,
    ALLOW,
    EMPTY_HINT,
    CREDIT_FULL,
    trim,
    modeOf,
    addressFor,
    apiFor,
    appFor,
    enginesFor,
    // The account, API keys and this machine's prefs live on the local server whatever source
    // is selected — asking the 8kEdu server for them is how sign-in once reported "start your
    // local server" while it was running.
    ownBase: (own) => trim(own?.api || OWN.api),
    prefs: (api) => get(trim(api) + '/api/prefs'),
    read: () => chrome.storage.local.get(KEYS),
    write: (patch) => chrome.storage.local.set(patch),
    info: (api) => get(trim(api) + '/api/info'),
    engines: (api) => get(trim(api) + '/api/engines'),
    // Whether this machine can offer the learner's ChatGPT plan at all, and whether it already
    // holds a session — never the token, which only the status endpoint returns to an extension.
    siwcStatus: (api) => get(trim(api) + '/api/siwc/status'),
    billing: (api, token) => get(trim(api) + '/api/billing', { headers: { Authorization: `Bearer ${token}` } }),
  }
})()
