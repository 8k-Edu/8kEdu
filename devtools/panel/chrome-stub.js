(() => {
  const panel = window.__PANEL__ || {}
  const LOCAL_KEY = 'panel:local'
  const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)))

  const loadLocal = () => {
    try {
      return JSON.parse(localStorage.getItem(LOCAL_KEY)) || {}
    } catch {
      return {}
    }
  }
  const saveLocal = (value) => localStorage.setItem(LOCAL_KEY, JSON.stringify(value))

  // Endpoints and the lecture come from the panel server; keep them current even when a
  // stale origin from an earlier port is sitting in localStorage.
  // A chosen source survives a reload; only a first visit defaults to local.
  const seeded = loadLocal()
  saveLocal({
    ...seeded,
    source: seeded.source || 'local',
    // Live mode is the hybrid: the panel talks to the real stack while the extension stays
    // stubbed, so a backend change needs only a page reload, never an extension reload.
    api: panel.live ? panel.api : location.origin,
    app: panel.live ? panel.app : location.origin,
    // config.js keeps "local" and "your own" on its own machine address, which the panel
    // reads for the engine picker and prefs; point that at the same place.
    ownApi: panel.live ? panel.api : location.origin,
    ownApp: panel.live ? panel.app : location.origin,
    video: panel.video || '',
    title: panel.title || '',
    handle: 'panel',
  })

  const listeners = []
  const names = (keys) => (Array.isArray(keys) ? keys : [keys])
  const pick = (store, keys) => {
    if (keys == null) return clone(store)
    const wanted = Array.isArray(keys) ? keys : Object.keys(keys)
    return Object.fromEntries(wanted.filter((key) => key in store).map((key) => [key, clone(store[key])]))
  }
  const changesOf = (before, after, keys) => {
    const changes = {}
    for (const key of keys) {
      if (JSON.stringify(before[key]) !== JSON.stringify(after[key])) {
        changes[key] = { oldValue: clone(before[key]), newValue: clone(after[key]) }
      }
    }
    return changes
  }
  const fire = (changes) => {
    if (!Object.keys(changes).length) return
    queueMicrotask(() => {
      for (const listener of listeners) listener(clone(changes), 'local')
    })
  }

  function area(read, write, notify) {
    return {
      async get(keys) {
        return pick(read(), keys)
      },
      async set(patch) {
        const before = read()
        const after = { ...before, ...clone(patch) }
        write(after)
        if (notify) fire(changesOf(before, after, Object.keys(patch)))
      },
      async remove(keys) {
        const before = read()
        const after = { ...before }
        for (const key of names(keys)) delete after[key]
        write(after)
        if (notify) fire(changesOf(before, after, names(keys)))
      },
      async clear() {
        const before = read()
        write({})
        if (notify) fire(changesOf(before, {}, Object.keys(before)))
      },
    }
  }

  const sessionStore = {}
  const localArea = area(loadLocal, saveLocal, (changes) => fire(changes))
  const sessionArea = area(() => sessionStore, (value) => {
    for (const key of Object.keys(sessionStore)) delete sessionStore[key]
    Object.assign(sessionStore, value)
  })

  if (panel.live && panel.api && panel.app) {
    const native = window.fetch.bind(window)
    const target = (url) =>
      typeof url !== 'string' ? url
        : url.startsWith(panel.api) ? `/__api${url.slice(panel.api.length)}`
        : url.startsWith(panel.app) ? `/__app${url.slice(panel.app.length)}`
        : url
    window.fetch = (input, init) => native(target(input), init)
  }

  const event = () => {
    const handlers = new Set()
    return {
      addListener: (fn) => handlers.add(fn),
      removeListener: (fn) => handlers.delete(fn),
      hasListener: (fn) => handlers.has(fn),
    }
  }

  const lecture = () => ({
    video: panel.video || '',
    title: panel.title || '',
    channel: panel.channel || '',
    time: panel.time || 0,
    duration: panel.duration || 0,
  })

  // The panel's frame actions normally ask the content script to read the player. An embed is
  // cross-origin, so live mode stands in with a still the panel server can produce (a real
  // keyframe when the lecture is processed) and posts it to the same endpoint the worker uses.
  async function mint(act) {
    if (act !== 'make') return true
    try {
      await chromeApi.storage.local.set({ stage: 'capturing' })
      const frame = await fetch(`/__frame?video=${encodeURIComponent(panel.video)}&time=${panel.time || 0}`)
      if (!frame.ok) throw new Error('no frame for this lecture yet')
      const blob = await frame.blob()
      const image = await new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(reader.result)
        reader.onerror = () => reject(reader.error)
        reader.readAsDataURL(blob)
      })
      await chromeApi.storage.local.set({ stage: 'reading', capture: image })
      const saved = loadLocal()
      const reply = await fetch(`${panel.api}/api/frame-widget`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          video: panel.video,
          time: panel.time || 0,
          image,
          engine: saved.engine || '',
          model: saved.model || '',
        }),
      }).then((response) => response.json())
      if (reply?.error) throw new Error(reply.error)
      await chromeApi.storage.local.set({ stage: 'ready', spec: reply })
    } catch (error) {
      await chromeApi.storage.local.set({ stage: 'error', specError: String(error?.message || error) })
    }
    return true
  }

  async function sendMessage(message = {}) {
    switch (message.kind) {
      case 'where':
        return { tabId: 1 }
      case 'reachable':
        return { onYouTube: true }
      case 'dashboard':
        return { url: panel.live ? panel.app : location.origin }
      case 'panel-state':
        return { open: true }
      case 'panel':
        // The /demo frame hosts two tabs and owns their per-tab decisions; the panel only knows
        // how to ask the worker. Stand the parent in for the worker.
        return window.parent !== window && window.parent.__keduDemoPanel
          ? window.parent.__keduDemoPanel(message)
          : { closed: true }
      default:
        return { ok: true, result: {} }
    }
  }

  const chromeApi = {
    storage: {
      local: localArea,
      session: sessionArea,
      onChanged: { addListener: (fn) => listeners.push(fn) },
    },
    runtime: {
      id: 'panel-server',
      getURL: (path) => new URL(String(path || '').replace(/^\//, ''), `${location.origin}/`).href,
      sendMessage,
      onMessage: event(),
    },
    tabs: {
      async query() {
        return [{ id: 1, active: true, currentWindow: true, url: `https://www.youtube.com/watch?v=${panel.video}`, title: panel.title }]
      },
      async sendMessage(id, message) {
        switch (message?.kind) {
          case 'state':
            return lecture()
          case 'invoke':
            return mint(message.act)
          case 'seek':
            panel.time = message.time || 0
            return true
          default:
            return true
        }
      },
      async create({ url } = {}) {
        window.open(url, '_blank')
        return { id: 2 }
      },
      update: async () => {},
      reload: async () => {},
    },
    sidePanel: {
      setOptions: async () => {},
      getOptions: async () => ({}),
      setPanelBehavior: async () => {},
      getPanelBehavior: async () => ({ openPanelOnActionClick: false }),
      open: async () => {},
      close: async () => {},
      onOpened: event(),
      onClosed: event(),
    },
    action: {
      onClicked: event(),
      setBadgeText: async () => {},
      setIcon: async () => {},
      setTitle: async () => {},
    },
    alarms: {
      create: async () => {},
      clear: async () => true,
      get: async () => undefined,
      getAll: async () => [],
      onAlarm: event(),
    },
    windows: {
      getCurrent: async () => ({ id: 1 }),
      getAll: async () => [{ id: 1 }],
      create: async () => ({ id: 2 }),
      onRemoved: event(),
    },
  }

  // panel.js sets the thumbnail to i.ytimg.com; the fixture mode has no network fixtures,
  // so route those assignments at a local placeholder. Live mode wants the real thumbnail.
  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src')
  if (src && !panel.live) {
    Object.defineProperty(HTMLImageElement.prototype, 'src', {
      configurable: true,
      enumerable: src.enumerable,
      get() {
        return src.get.call(this)
      },
      set(value) {
        src.set.call(this, /^https:\/\/i\.ytimg\.com\//.test(value) ? '/__thumb.svg' : value)
      },
    })
  }

  window.chrome = window.chrome || {}
  Object.assign(window.chrome, chromeApi)
})()
