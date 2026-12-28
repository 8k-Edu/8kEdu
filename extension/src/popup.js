// @ts-check
// Shared with the side panel through config.js, so the two surfaces cannot drift.
// The popup is its own page script, so wrapping it keeps its names out of the global scope the
// checked files share with panel.js.
;(() => {
  /**
   * @typedef {object} PopupProvider
   * @property {string} id
   * @property {string} label
   * @property {string} prefix
   * @property {string} docs
   * @property {boolean} vision
   * @property {string[]} models
   * @property {string} defaultModel
   * @property {boolean} held
   */

  /**
   * @typedef {object} PopupRawProvider
   * @property {string} id
   * @property {string} [label]
   * @property {string} [prefix]
   * @property {string} [docs]
   * @property {boolean} [vision]
   * @property {string[]} [models]
   * @property {string} [default_model]
   * @property {string} [model]
   * @property {boolean} [held]
   */

  /**
   * @typedef {object} PopupPick
   * @property {string} engine
   * @property {string} model
   */

  /** @typedef {KeduEngine & { model_labels?: Record<string, string> }} PopupEngine */

  /** @typedef {KeduStorage & { picks?: Record<string, PopupPick> }} PopupStorage */

  /**
   * @param {unknown} error
   * @returns {string}
   */
  const messageOf = (error) => String(/** @type {{ message?: unknown }} */ (error)?.message || error)

  const { OWN, SOURCES, ALLOW, CREDIT_FULL, trim, modeOf, addressFor: addressIn,
          enginesFor, ownBase: ownBaseOf, apiFor, siwcStatus } = window.KeduConfig
  /** @type {Record<KeduSource, string>} */
  const CHIP = { local: 'local', cloud: 'your own', kedu: '8kEdu' }

  // The worker answers {ok, result}: `ok` is the bus saying the handler ran, not the handler
  // saying it succeeded. Reading the envelope instead of the result is how a failure reads as a
  // success, so every caller goes through here.
  /**
   * @param {KeduWorkerMessage} message
   * @returns {Promise<unknown>}
   */
  async function askWorker(message) {
    const reply = /** @type {KeduWorkerReply | null} */ (
      await chrome.runtime.sendMessage(message).catch(() => null)
    )
    return reply?.ok ? reply.result : null
  }

  /**
   * @param {string} sel
   * @returns {HTMLElement}
   */
  const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel))
  const api = /** @type {HTMLInputElement} */ ($('#api'))
  const app = /** @type {HTMLInputElement} */ ($('#app'))
  const engineEl = /** @type {HTMLSelectElement} */ ($('#engine'))
  const modelEl = /** @type {HTMLSelectElement} */ ($('#model'))
  const searchEl = /** @type {HTMLInputElement} */ ($('#providerSearch'))
  const base = () => trim(api.value)
  // Where widgets are made is a separate question from where widgets are saved. Your API keys and
  // this machine's prefs are held by the local server — asking the 8kEdu server for them just
  // because that source is selected is how a key store once reported "start your local server"
  // while it was running.
  const ownBase = () => ownBaseOf(own)

  /** @type {KeduSource} */
  let source = 'local'
  /** @type {PopupEngine[]} */
  let catalogue = []
  /** @type {Record<string, PopupPick>} */
  let picks = {}  // per source, so switching never sends another source's engine
  // Local and "your own" are the same machine, so they share one address that Advanced can edit;
  // only 8kEdu points elsewhere. Overwriting this on every tab switch would discard that override.
  /** @type {KeduAddress} */
  let own = { ...OWN }

  /**
   * @param {string} name
   * @returns {KeduAddress}
   */
  const addressFor = (name) => addressIn(name, own)

  function paint() {
    for (const b of document.querySelectorAll('#sources button')) {
      if (!(b instanceof HTMLElement)) continue
      b.classList.toggle('on', b.dataset.source === source)
    }
    for (const name of Object.keys(CHIP)) $(`#pane-${name}`).hidden = name !== source
    $('#plan').textContent = CHIP[source]
  }

  /** @param {KeduSource} name */
  async function pick(name) {
    source = name
    const preset = addressFor(name)
    api.value = preset.api
    app.value = preset.app
    await chrome.storage.local.set({ source, api: preset.api, app: preset.app })
    paint()
    await check()
    await loadEngines()
    // Switching source is a choice, so it reaches the dashboard; loading alone does not.
    if (engineEl.value) remember(true)
    void keysRefresh()
    if (name === 'kedu') void billing()
  }

  async function load() {
    /** @type {PopupStorage} */
    const saved = await chrome.storage.local.get(
      ['source', 'api', 'app', 'ownApi', 'ownApp', 'token', 'handle', 'picks', 'panelOnClick'])
    source = saved.source && CHIP[saved.source] ? saved.source : 'local'
    picks = saved.picks || {}
    // An older install only stored api/app; treat those as this machine's address. The test is
    // whether the address *is* local, not whether it differs from today's hosted constant — the
    // hosted address has moved once already, and an install still holding the previous one would
    // otherwise be adopted as "your own machine".
    own = {
      api: saved.ownApi || (modeOf(saved.api || '') === 'local' ? (saved.api || OWN.api) : OWN.api),
      app: saved.ownApp || (modeOf(saved.app || '') === 'local' ? (saved.app || OWN.app) : OWN.app),
    }
    const preset = addressFor(source)
    api.value = saved.api || preset.api
    app.value = saved.app || preset.app
    paint()
    const onClick = /** @type {HTMLInputElement | null} */ ($('#panelOnClick'))
    if (onClick) onClick.checked = Boolean(saved.panelOnClick)
    paintAccount(saved)
  }

  // Mirrors whatever the dashboard currently shows, including a local guest — the two surfaces
  // disagreeing about who you are is worse than either answer on its own.
  /** @param {KeduStorage} saved */
  function paintAccount(saved) {
    const who = saved.handle ? saved.handle.slice(0, 18) : ''
    if (saved.token) {
      $('#who').textContent = who || 'your account'
      $('#whoSub').textContent = 'widgets save to your dashboard'
    } else if (who) {
      $('#who').textContent = who
      $('#whoSub').textContent = 'guest — widgets are not kept'
    } else {
      $('#who').textContent = 'Not signed in'
      $('#whoSub').textContent = 'widgets save as guest'
    }
    $('#avatar').textContent = (who || 'G')[0].toUpperCase()
    $('#signOut').hidden = !saved.token
    void showRole()
  }

  // The server decides the role; the extension only reports it, so the two surfaces cannot
  // disagree about what you are allowed to do. There is no sign-in form here on purpose —
  // one account, reached on the dashboard.
  async function showRole() {
    try {
      const r = await fetch(ownBase() + '/api/me', { headers: await authHeaders() })
      if (!r.ok) return
      const me = /** @type {{ signed_in?: boolean; email?: string; handle?: string; role?: string }} */ (
        await r.json())
      if (!me.signed_in) return
      $('#who').textContent = (me.email || me.handle || '').split('@')[0].slice(0, 18)
      $('#whoSub').textContent = me.role === 'learner'
        ? 'widgets save to your dashboard'
        : `${me.role} · widgets save to your dashboard`
    } catch { /* an older server has no /api/me */ }
  }

  // The dashboard may sign in while this popup is open.
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.token || changes.handle) {
      chrome.storage.local.get(['token', 'handle'], paintAccount)
    }
  })

  // Credits only mean anything on the metered 8kEdu path; a self-hosted endpoint is unmetered and
  // a missing billing service is not an error worth showing here.
  async function billing() {
    /** @type {KeduStorage} */
    const stored = await chrome.storage.local.get(['token'])
    const { token } = stored
    if (!token) {
      $('#keduNote').textContent = 'Runs on 8kEdu\u2019s own servers and spends credits — sign in at the top first.'
      return
    }
    $('#keduNote').textContent = 'Runs on 8kEdu\u2019s own servers and spends credits from your account.'

    try {
      const r = await fetch(base() + '/api/billing', { headers: { Authorization: `Bearer ${token}` } })
      const b = /** @type {KeduBilling} */ (await r.json())
      if (typeof b.credits !== 'number') return
      $('#credits').hidden = false
      $('#creditCount').textContent = `${b.credits} left`
      $('#meterFill').style.width = `${Math.max(2, Math.min(100, (b.credits / CREDIT_FULL) * 100))}%`
    } catch { /* offline is not a billing state */ }
  }

  /** @returns {Promise<Record<string, string>>} */
  async function authHeaders() {
    /** @type {KeduStorage} */
    const stored = await chrome.storage.local.get(['token'])
    const { token } = stored
    return token ? { Authorization: `Bearer ${token}` } : {}
  }

  async function loadEngines() {
    const engine = engineEl
    const model = modelEl
    engine.innerHTML = '<option value="">loading…</option>'
    try {
      const r = await fetch(apiFor(source, own) + '/api/engines', { headers: await authHeaders() })
      const data = /** @type {KeduEnginesReply} */ (await r.json())
      catalogue = enginesFor(source, data.engines || [])
    } catch { catalogue = [] }

    const selectable = catalogue.filter((e) => !e.needs_sign_in)
    if (!selectable.length) {
      engine.innerHTML = `<option value="">${emptyLabel()}</option>`
      engine.disabled = true
      model.innerHTML = '<option value=""></option>'
      model.disabled = true
      $('#engineNote').textContent = emptyHint()
      $('#engineNote').className = 'warnText'
      // Nothing usable here, so clear what background.js reads — otherwise the previous source's
      // engine stays staged and the next request carries it to a server that has never heard of it.
      picks[source] = { engine: '', model: '' }
      void chrome.storage.local.set({ picks, engine: '', model: '' })
      void paintSignIn()
      return
    }
    engine.disabled = false
    engine.innerHTML = ''
    for (const e of selectable) {
      const o = document.createElement('option')
      o.value = e.id
      o.textContent = e.available === false ? `${e.label} (not running)` : `${e.label}`
      o.disabled = e.available === false
      engine.appendChild(o)
    }
    let want = picks[source]?.engine
    {
      try {
        const shared = /** @type {KeduPrefs} */ (await (await fetch(ownBase() + '/api/prefs', {
          headers: await authHeaders(),
        })).json())
        if (shared.source === source && shared.engine) {
          want = shared.engine
          picks[source] = { engine: shared.engine, model: shared.model || '' }
        }
      } catch { /* an older server has no shared prefs */ }
    }
    const usable = selectable.find((e) => e.id === want && e.available !== false)
    engine.value = (usable || selectable.find((e) => e.available !== false) || selectable[0]).id
    fillModels(picks[source]?.model || '')
    void publishIfUnset()
    void paintSignIn()
  }

  // The ChatGPT plan is discoverable before it exists: the server marks its engine entry
  // needs_sign_in, and the explanation replaces the button when this server cannot offer it.
  // Sign-in runs in the worker because opening the auth tab closes the popup.
  async function paintSignIn() {
    const btn = /** @type {HTMLButtonElement} */ ($('#siwcBtn'))
    const note = $('#siwcNote')
    const { ok, data } = await siwcStatus(ownBase())
    const local = modeOf(ownBase()) === 'local'
    note.className = 'faint'
    if (!ok) {
      btn.hidden = true
      note.textContent = local ? 'Could not reach your local 8kEdu server.' : 'Could not reach the 8kEdu server.'
      return
    }
    if (data?.enabled === false) {
      btn.hidden = true
      // The loopback redirect and the plan's tokens only ever live on the learner's machine; the
      // hosted server needs OpenAI's approval before it can offer this at all.
      note.textContent = local
        ? 'ChatGPT plan needs KEDU_SIWC=1 on your local server.'
        : 'ChatGPT sign-in only works with the local 8kEdu server.'
      return
    }
    const on = Boolean(data?.signed_in)
    btn.hidden = false
    btn.textContent = on ? 'ChatGPT connected — sign out' : 'Sign in with ChatGPT'
    btn.classList.toggle('on', on)
    note.textContent = on
      ? (data?.email || 'billed to your own account')
      : (data?.pending ? 'waiting for the ChatGPT tab…' : 'Billed to your ChatGPT plan.')
  }

  // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
  $('#siwcBtn').addEventListener('click', async () => {
    const btn = /** @type {HTMLButtonElement} */ ($('#siwcBtn'))
    const note = $('#siwcNote')
    if (btn.classList.contains('on')) {
      await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
      await paintSignIn()
      void loadEngines()
      return
    }
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    const reply = /** @type {KeduWorkerReply | null} */ (
      await chrome.runtime.sendMessage({ kind: 'siwcSignIn', returnTabId: tab?.id }).catch(() => null))
    const started = reply?.ok
      ? /** @type {{ ok?: boolean, error?: string }} */ (reply.result)
      : null
    const refused = reply && !reply.ok ? reply.error : ''
    if (!started?.ok) {
      note.textContent = started?.error || refused || 'could not start the sign-in'
      note.className = 'warnText'
      return
    }
    note.textContent = 'continue in the ChatGPT tab…'
    note.className = 'faint'
  })

  // Older servers forgot prefs on restart while this surface still remembered them. Publishing
  // only when the shared store is empty restores that choice and never replaces one just made.
  async function publishIfUnset() {
    try {
      const shared = /** @type {KeduPrefs} */ (await (await fetch(ownBase() + '/api/prefs', {
        headers: await authHeaders(),
      })).json())
      if (shared.source) return
    } catch { return /* an older server has no shared prefs */ }
    if (engineEl.value) remember(true)
  }

  function emptyLabel() {
    if (source === 'local') return 'no local model found'
    if (source === 'cloud') return 'nothing connected yet'
    return 'unreachable'
  }

  function emptyHint() {
    if (source === 'local') return 'Start LM Studio or Ollama, then reopen this popup.'
    if (source === 'cloud') return 'Add a provider key above.'
    return 'Could not reach the 8kEdu server.'
  }

  /** @param {string} preferred */
  function fillModels(preferred) {
    const e = catalogue.find((x) => x.id === engineEl.value)
    modelEl.innerHTML = ''
    const list = e?.models || []
    if (!list.length) {
      modelEl.innerHTML = `<option value="">${e?.model || 'server default'}</option>`
      modelEl.disabled = true
    } else {
      modelEl.disabled = false
      const labels = e?.model_labels || {}
      for (const m of list) {
        const o = document.createElement('option')
        o.value = m
        // A one-model-at-a-time router marks the resident one; everything else 409s on a swap.
        o.textContent = labels[m] || m.replace(/^.*\//, '')
        modelEl.appendChild(o)
      }
      modelEl.value = list.includes(preferred)
        ? preferred
        : (e?.model && list.includes(e.model) ? e.model : list[0])
    }
    const bits = []
    if (e?.metered) bits.push('uses your 8kEdu credits')
    if (e?.id === 'siwc') bits.push('billed to your own account')
    if (e?.id?.startsWith('byok:')) bits.push('billed to your own key')
    if (e?.id === 'openrouter') bits.push('only models that accept images are listed')
    $('#engineNote').textContent = bits.join(' · ')
    $('#engineNote').className = 'faint'
    remember()
  }

  // background.js reads the flat engine/model, so the active pick is mirrored there while the
  // per-source map keeps the others from leaking across a tab switch.
  // Painting what was already chosen must not write it back: a boot-time echo would replace a
  // choice just made in the panel or on the dashboard with this surface's default.
  /**
   * @param {boolean} [persist]
   */
  function remember(persist = false) {
    picks[source] = { engine: engineEl.value, model: modelEl.value }
    void chrome.storage.local.set({ picks, engine: engineEl.value, model: modelEl.value })
    if (!persist) return
    // The dashboard is the same server's other face, so the choice is stored there rather than in
    // either surface's own storage — otherwise the two disagree about which engine is in use.
    {
      const chosen = { source, engine: engineEl.value, model: modelEl.value }
      void authHeaders().then((headers) => fetch(ownBase() + '/api/prefs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...headers },
        body: JSON.stringify(chosen),
      })).catch(() => {})
    }
    if (source === 'cloud' && engineEl.value === 'siwc') {
      fetch(ownBase() + '/api/siwc/model', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: modelEl.value }),
      }).catch(() => {})
    }
  }

  // The same fixed list as app/src/byok.js, for a server built before /api/keys described
  // providers. Once the server sends providers, those win.
  /** @type {PopupRawProvider[]} */
  const FALLBACK_PROVIDERS = [
    { id: 'openai', label: 'OpenAI', prefix: 'sk-', vision: true, docs: 'https://platform.openai.com/api-keys', default_model: 'gpt-5' },
    { id: 'anthropic', label: 'Anthropic', prefix: 'sk-ant-', vision: true, docs: 'https://console.anthropic.com/settings/keys', default_model: 'claude-sonnet-4-5-20250929' },
    { id: 'gemini', label: 'Gemini', prefix: '', vision: true, docs: 'https://aistudio.google.com/apikey', default_model: 'gemini-helium' },
    { id: 'openrouter', label: 'OpenRouter', prefix: 'sk-or-', vision: true, docs: 'https://openrouter.ai/keys', default_model: 'nvidia/nemotron-3.5-super-vl:free' },
    { id: 'opencode', label: 'OpenCode Console', prefix: '', vision: true, docs: 'https://opencode.ai/console', default_model: 'deepseek-v4.1-flash' },
  ]

  /** @type {PopupProvider[]} */
  let providers = []
  /** @type {string[]} */
  let held = []
  let selected = ''
  let editing = ''
  let pickerOpen = false
  let query = ''
  let activeId = ''
  /** @type {Record<string, string[]>} */
  let discoveredModels = {}

  /**
   * @param {PopupRawProvider} p
   * @returns {PopupProvider}
   */
  const normaliseProvider = (p) => {
    const known = FALLBACK_PROVIDERS.find(f => f.id === p.id)
    return {
      id: p.id,
      label: p.label || p.id,
      prefix: p.prefix ?? known?.prefix ?? '',
      docs: p.docs || known?.docs || '',
      vision: typeof p.vision === 'boolean' ? p.vision : known?.vision === true,
      models: Array.isArray(p.models) ? p.models : [],
      defaultModel: p.default_model || p.model || known?.default_model || '',
      held: p.held === true,
    }
  }

  /**
   * @param {PopupProvider} p
   * @returns {string[]}
   */
  const modelsFor = (p) => [...new Set([p.defaultModel, ...p.models].filter(Boolean))]

  /**
   * @param {string} text
   * @param {boolean} on
   * @returns {HTMLSpanElement}
   */
  function tag(text, on) {
    const el = document.createElement('span')
    el.className = `byoTag${on ? ' on' : ''}`
    el.textContent = text
    return el
  }

  /**
   * @param {PopupProvider} p
   * @param {string[]} models
   * @param {string} [preferred]
   * @returns {HTMLSelectElement | HTMLInputElement}
   */
  function modelField(p, models, preferred = p.defaultModel) {
    /** @type {HTMLSelectElement | HTMLInputElement} */
    let model
    const list = [...new Set(models.filter(Boolean))]
    if (list.length) {
      model = document.createElement('select')
      model.id = 'byoModel'
      for (const m of list) {
        const option = document.createElement('option')
        option.value = m
        option.textContent = m
        model.append(option)
      }
      model.value = list.includes(preferred)
        ? preferred
        : (list.includes(p.defaultModel) ? p.defaultModel : list[0])
    } else {
      model = document.createElement('input')
      model.id = 'byoModel'
      model.placeholder = p.defaultModel ? `${p.defaultModel} (default)` : 'model (optional)'
      model.spellcheck = false
    }
    model.setAttribute('aria-label', `${p.label} model`)
    return model
  }

  /**
   * @param {PopupProvider} p
   * @returns {HTMLDivElement}
   */
  function providerForm(p) {
    const form = document.createElement('div')
    form.className = 'byoForm'
    form.id = 'byoForm'
    form.dataset.provider = p.id
    const discovered = discoveredModels[p.id] || []
    form.append(modelField(p, discovered.length ? discovered : modelsFor(p)))

    const key = document.createElement('input')
    key.id = 'byoKey'
    key.type = 'password'
    key.placeholder = p.prefix ? `paste your key (${p.prefix}…)` : 'paste your key'
    key.spellcheck = false
    key.autocomplete = 'off'
    key.setAttribute('aria-label', `${p.label} key`)
    form.append(key)

    const row = document.createElement('div')
    row.className = 'row'
    const save = document.createElement('button')
    save.type = 'button'
    save.id = 'byoSave'
    save.className = 'btn primary grow'
    save.textContent = 'save'
    save.disabled = true
    key.addEventListener('input', () => { save.disabled = !key.value.trim() })
    save.addEventListener('click', () => {
      const value = key.value.trim()
      const chosen = form.querySelector('#byoModel')
      const model = chosen instanceof HTMLInputElement || chosen instanceof HTMLSelectElement ? chosen.value : ''
      key.value = ''
      void saveKey(p, value, model)
    })
    const cancel = document.createElement('button')
    cancel.type = 'button'
    cancel.id = 'byoCancel'
    cancel.className = 'btn grow'
    cancel.textContent = 'cancel'
    cancel.addEventListener('click', () => { editing = ''; paintProviders() })
    row.append(save, cancel)
    form.append(row)
    void loadModels(p, form)
    return form
  }

  /**
   * @param {PopupProvider} p
   * @returns {Promise<string[] | null>}
   */
  async function discoverModels(p) {
    try {
      const r = await fetch(
        `${ownBase()}/api/keys/models?provider=${encodeURIComponent(p.id)}`,
        { headers: await authHeaders() },
      )
      if (!r.ok) return null
      const raw = /** @type {{ models?: unknown }} */ (await r.json()).models
      /** @type {unknown[]} */
      const list = Array.isArray(raw) ? raw : []
      const models = /** @type {string[]} */ (list.filter((m) => typeof m === 'string' && m !== ''))
      if (!models.length) {
        delete discoveredModels[p.id]
        return null
      }
      discoveredModels[p.id] = models
      return models
    } catch {
      return null
    }
  }

  /**
   * @param {PopupProvider} p
   * @param {HTMLElement} form
   */
  async function loadModels(p, form) {
    const models = await discoverModels(p)
    if (!models || !form.isConnected || form.dataset.provider !== p.id) return
    const current = form.querySelector('#byoModel')
    if (!(current instanceof HTMLInputElement || current instanceof HTMLSelectElement)) return
    const next = modelField(p, models, current.value || p.defaultModel)
    current.replaceWith(next)
  }

  /**
   * @param {PopupProvider} p
   * @param {string} q
   * @returns {boolean}
   */
  const matchesQuery = (p, q) =>
    !q || p.label.toLowerCase().includes(q) || p.id.toLowerCase().includes(q)

  /** @returns {PopupProvider[]} */
  const shownProviders = () => providers.filter((p) => matchesQuery(p, query.toLowerCase()))

  /**
   * @param {PopupProvider} p
   * @returns {HTMLLIElement}
   */
  function providerOption(p) {
    const option = document.createElement('li')
    option.id = `provider-option-${p.id}`
    option.className = `pickerOption${p.id === activeId ? ' active' : ''}`
    option.setAttribute('role', 'option')
    option.dataset.provider = p.id
    option.setAttribute('aria-selected', String(p.id === selected))

    const name = document.createElement('span')
    name.className = 'byoName'
    name.textContent = p.label
    option.append(name)
    if (p.vision) option.append(tag('vision', false))
    if (held.includes(p.id)) option.append(tag('added', true))
    option.addEventListener('mousedown', (e) => e.preventDefault())
    option.addEventListener('click', () => chooseProvider(p.id))
    return option
  }

  function renderOptions() {
    const list = $('#providerList')
    if (!list) return
    const shown = shownProviders()
    if (!shown.some((p) => p.id === activeId)) activeId = shown[0]?.id || ''
    list.replaceChildren(...shown.map(providerOption))
    $('#providerEmpty').hidden = shown.length > 0
    const search = searchEl
    if (activeId) search.setAttribute('aria-activedescendant', `provider-option-${activeId}`)
    else search.removeAttribute('aria-activedescendant')
  }

  function paintTrigger() {
    const p = providers.find((x) => x.id === selected)
    $('#providerTriggerLabel').textContent = p?.label || 'Choose a provider…'
    $('#providerTrigger').setAttribute('aria-label', p ? `Provider, ${p.label}` : 'Provider')
  }

  function paintSelected() {
    const detail = $('#providerDetail')
    const slot = $('#providerFormSlot')
    if (!detail || !slot) return
    const p = providers.find((x) => x.id === selected)
    if (!p) {
      detail.hidden = true
      detail.replaceChildren()
      slot.replaceChildren()
      return
    }
    const isHeld = held.includes(p.id)
    detail.hidden = false
    detail.dataset.selectedProvider = p.id

    const head = document.createElement('div')
    head.className = 'byoHead'
    const name = document.createElement('span')
    name.className = 'byoName'
    name.textContent = p.label
    head.append(name)
    if (p.vision) head.append(tag('vision', false))
    if (isHeld) head.append(tag('added', true))

    const actions = document.createElement('span')
    actions.className = 'byoActions'
    if (p.docs) {
      const docs = document.createElement('a')
      docs.href = p.docs
      docs.target = '_blank'
      docs.rel = 'noopener noreferrer'
      docs.textContent = 'docs ↗'
      actions.append(docs)
    }
    const edit = document.createElement('button')
    edit.type = 'button'
    edit.dataset.keyAdd = p.id
    edit.textContent = isHeld ? 'change' : 'add'
    edit.addEventListener('click', () => openForm(p.id))
    actions.append(edit)
    if (isHeld) {
      const clear = document.createElement('button')
      clear.type = 'button'
      clear.dataset.keyClear = p.id
      clear.textContent = 'clear'
      clear.addEventListener('click', () => { void saveKey(p, '', '') })
      actions.append(clear)
    }
    head.append(actions)
    detail.replaceChildren(head)
    slot.replaceChildren()
    if (editing === p.id) slot.append(providerForm(p))
  }

  function paintProviders() {
    if (!$('#byoList')) return
    if (selected && !providers.some((p) => p.id === selected)) {
      selected = ''
      editing = ''
    }
    paintTrigger()
    renderOptions()
    paintSelected()
    $('#planNote').textContent = held.length
      ? `${held.map(id => providers.find(p => p.id === id)?.label || id).join(', ')} added — billed to your own provider account.`
      : 'Billed to your own provider account, never to 8kEdu credits.'
  }

  function openPanel() {
    if (pickerOpen) return
    pickerOpen = true
    query = ''
    searchEl.value = ''
    activeId = providers.find((p) => p.id === selected)?.id || providers[0]?.id || ''
    $('#providerPanel').hidden = false
    $('#providerTrigger').setAttribute('aria-expanded', 'true')
    renderOptions()
    searchEl.focus()
  }

  /** @param {{ focusTrigger?: boolean }} [opts] */
  function closePanel({ focusTrigger = false } = {}) {
    if (!pickerOpen) return
    pickerOpen = false
    $('#providerPanel').hidden = true
    $('#providerTrigger').setAttribute('aria-expanded', 'false')
    if (focusTrigger) $('#providerTrigger').focus()
  }

  /** @param {number} delta */
  function moveActive(delta) {
    const shown = shownProviders()
    if (!shown.length) return
    const at = shown.findIndex((p) => p.id === activeId)
    const next = at < 0
      ? (delta > 0 ? 0 : shown.length - 1)
      : (at + delta + shown.length) % shown.length
    activeId = shown[next].id
    renderOptions()
    document.getElementById(`provider-option-${activeId}`)?.scrollIntoView({ block: 'nearest' })
  }

  /** @param {string} id */
  function chooseProvider(id) {
    if (!providers.some((p) => p.id === id)) return
    selected = id
    editing = id
    closePanel()
    paintProviders()
    const key = /** @type {HTMLInputElement | null} */ ($('#byoKey'))
    key?.focus()
  }

  /** @param {string} id */
  function openForm(id) {
    editing = id
    paintProviders()
    const key = /** @type {HTMLInputElement | null} */ ($('#byoKey'))
    key?.focus()
  }

  async function keysRefresh() {
    try {
      const r = await fetch(ownBase() + '/api/keys', { headers: await authHeaders() })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const out = /** @type {{ providers?: unknown; held?: unknown }} */ (await r.json())
      const listed = /** @type {PopupRawProvider[]} */ (Array.isArray(out.providers) ? out.providers : [])
      providers = (listed.length ? listed : FALLBACK_PROVIDERS).map(normaliseProvider)
      const heldRaw = /** @type {string[]} */ (
        Array.isArray(out.held) ? out.held : providers.filter(p => p.held).map(p => p.id))
      held = heldRaw
    } catch {
      providers = FALLBACK_PROVIDERS.map(normaliseProvider)
      held = []
    }
    paintProviders()
  }

  /**
   * @param {PopupProvider} provider
   * @param {string} value
   * @param {string} model
   */
  async function saveKey(provider, value, model) {
    const note = $('#keyNote')
    note.textContent = value ? 'saving…' : `clearing ${provider.label}…`
    note.className = 'faint'
    try {
      const r = await fetch(ownBase() + '/api/keys', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
        body: JSON.stringify({ provider: provider.id, key: value, ...(model ? { model } : {}) }),
      })
      const out = /** @type {{ ok?: boolean; error?: string }} */ (await r.json())
      if (!out.ok) {
        note.textContent = out.error || 'could not save that key'
        note.className = 'warnText'
        paintProviders()
        return
      }
      editing = ''
      note.textContent = value ? 'saved' : `${provider.label} cleared`
      note.className = 'faint'
      await keysRefresh()
      void loadEngines()
      // Saving closes the form, so cache this list for the next time it opens.
      void discoverModels(provider)
    } catch (error) {
      note.textContent = `could not save — ${messageOf(error)}`
      note.className = 'warnText'
    }
  }

  $('#gear').addEventListener('click', () => {
    // The popup is one scrolling column; settings live at the bottom of it.
    $('#settings').scrollIntoView({ behavior: 'smooth', block: 'start' })
    $('#settings').animate(
      [{ background: 'var(--acc-soft)' }, { background: 'transparent' }], { duration: 900 })
  })

  // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
  $('#signOut').addEventListener('click', async () => {
    await fetch(ownBase() + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
    await chrome.storage.local.set({ token: '', handle: '', mode: '' })
    chrome.storage.local.get(['token', 'handle'], paintAccount)
    await keysRefresh()
    void loadEngines()
  })

  async function check() {
    const status = $('#status')
    status.textContent = 'checking…'
    status.className = 'mono faint'
    try {
      const res = await fetch(base() + '/api/info')
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const info = /** @type {KeduInfo} */ (await res.json())
      status.textContent = String(info.model).replace(/^.*\//, '').slice(0, 28)
      status.className = 'mono good'
      status.title = `${info.backend} · ${info.model}`
    } catch (error) {
      status.textContent = `unreachable — ${messageOf(error)}`
      status.className = 'mono bad'
    }
  }

  // The popup is not a page the content script can reach, so lecture actions are relayed through
  // the active tab and the popup closes to get out of the way.
  /** @param {string} act */
  async function onTab(act) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    if (act !== 'panel') {
      if (tab?.id !== undefined) {
        await chrome.tabs.sendMessage(tab.id, { kind: 'invoke', act }).catch(() => {})
      }
      window.close()
      return
    }
    const answer = await askWorker({ kind: 'panel', toggle: true, tabId: tab?.id })
    const reply = answer && typeof answer === 'object'
      ? /** @type {KeduPanelReply} */ (answer)
      : null
    if (reply?.closed) {
      $('#panelState').textContent = 'panel: closed ✓'
    } else {
      // The worker cannot carry this popup's user gesture, so an absent panel is opened right
      // here — the click is the gesture. setOptions is not awaited: open() inspects the gesture,
      // and awaiting first has been observed to lose it.
      if (!reply?.opened && tab?.id !== undefined) {
        chrome.sidePanel.setOptions({ tabId: tab.id, path: 'src/panel.html', enabled: true }).catch(() => {})
        await chrome.sidePanel.open({ tabId: tab.id }).catch(() => {})
      }
      $('#panelState').textContent = reply?.opened ? 'panel: opened by the worker' : 'panel: opened here'
    }
    // Show which branch the worker took for a beat — a silent toggle reads as broken.
    await paintPanelState()
    setTimeout(() => window.close(), 1100)
  }

  async function paintPanelState() {
    const reply = /** @type {KeduPanelStateReply | null} */ (
      await askWorker({ kind: 'panel-state' })
    )
    const el = $('#panelState')
    if (!el) return
    if (!reply?.at) { el.textContent = 'panel: none — the worker has seen no panel'; return }
    const age = Math.round((reply.now - reply.at) / 1000)
    el.textContent = age < 35 ? `panel: live, beat ${age}s ago` : `panel: silent ${age}s`
  }

  for (const b of document.querySelectorAll('#sources button')) {
    if (!(b instanceof HTMLElement)) continue
    b.addEventListener('click', () => { void pick(/** @type {KeduSource} */ (b.dataset.source)) })
  }
  for (const b of document.querySelectorAll('[data-act]')) {
    if (!(b instanceof HTMLElement)) continue
    b.addEventListener('click', () => { void onTab(/** @type {string} */ (b.dataset.act)) })
  }
  for (const b of document.querySelectorAll('[data-open]')) {
    if (!(b instanceof HTMLElement)) continue
    // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
    b.addEventListener('click', async (e) => {
      e.preventDefault()  // the footer link is an <a>, and its own navigation would win
      const reply = /** @type {{ url?: string } | null} */ (
        await askWorker({ kind: 'dashboard', source }))
      void chrome.tabs.create({ url: (reply?.url || trim(app.value)) + /** @type {string} */ (b.dataset.open) })
      window.close()
    })
  }

  $('#providerTrigger').addEventListener('click', () => {
    if (pickerOpen) closePanel()
    else openPanel()
  })
  $('#providerTrigger').addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      openPanel()
    } else if (e.key === 'Escape') {
      closePanel()
    }
  })
  searchEl.addEventListener('input', (e) => {
    const target = /** @type {HTMLInputElement} */ (e.target)
    query = target.value.trim()
    activeId = ''
    renderOptions()
  })
  searchEl.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      moveActive(1)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      moveActive(-1)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (activeId) chooseProvider(activeId)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      closePanel({ focusTrigger: true })
    }
  })
  document.addEventListener('pointerdown', (e) => {
    if (pickerOpen && !$('#byoList').contains(/** @type {Node | null} */ (e.target))) closePanel()
  })

  const panelOnClick = /** @type {HTMLInputElement | null} */ ($('#panelOnClick'))
  panelOnClick?.addEventListener('change', (e) => {
    const target = /** @type {HTMLInputElement} */ (e.target)
    void chrome.storage.local.set({ panelOnClick: target.checked })
  })
  engineEl.addEventListener('change', () => { fillModels(''); remember(true) })
  modelEl.addEventListener('change', () => remember(true))
  for (const el of [api, app]) {
    // oxlint-disable-next-line typescript/no-misused-promises -- async DOM listener; the browser ignores the returned promise.
    el.addEventListener('change', async () => {
      const edited = { api: base(), app: trim(app.value) }
      if (source !== 'kedu') own = { ...edited }
      await chrome.storage.local.set({ ...edited, ownApi: own.api, ownApp: own.app })
      await check()
      void loadEngines()
    })
  }

  void load()
    .then(paintPanelState)
    .then(check)
    .then(loadEngines)
    .then(keysRefresh)
    .then(() => { if (source === 'kedu') void billing() })
})()
