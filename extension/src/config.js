// One definition of the modes, the storage keys and the three read-only calls the popup and the
// side panel both make. Each surface owns only its own DOM; everything they must agree on —
// storage contract, endpoints, credit ceiling — lives here so the two cannot drift.
window.KeduConfig = (() => {
  const MODES = {
    local: { api: 'http://localhost:8756', app: 'http://localhost:5174' },
    cloud: { api: 'https://dev.perspectivity.co/8kedu', app: 'https://dev.perspectivity.co/8kedu' },
  }
  const CREDIT_FULL = 20
  const KEYS = ['api', 'app', 'token', 'handle', 'engine', 'model', 'panelOnClick']
  const trim = (url) => String(url || '').replace(/\/$/, '')
  const modeOf = (url) => (/localhost|127\.0\.0\.1/.test(url) ? 'local' : 'cloud')

  async function get(url, init) {
    try {
      const res = await fetch(url, init)
      return { ok: res.ok, status: res.status, data: res.ok ? await res.json() : null }
    } catch (error) {
      return { ok: false, error: String(error?.message || error) }
    }
  }

  return {
    MODES,
    CREDIT_FULL,
    trim,
    modeOf,
    read: () => chrome.storage.local.get(KEYS),
    write: (patch) => chrome.storage.local.set(patch),
    info: (api) => get(trim(api) + '/api/info'),
    engines: (api) => get(trim(api) + '/api/engines'),
    billing: (api, token) => get(trim(api) + '/api/billing', { headers: { Authorization: `Bearer ${token}` } }),
  }
})()
