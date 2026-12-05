(() => {
  const preview = window.__PREVIEW__ || {}
  const LOCAL_KEY = 'preview:local'
  const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)))

  const loadLocal = () => {
    try {
      return JSON.parse(localStorage.getItem(LOCAL_KEY)) || {}
    } catch {
      return {}
    }
  }
  const saveLocal = (value) => localStorage.setItem(LOCAL_KEY, JSON.stringify(value))

  // Endpoints and the lecture come from the preview server; keep them current even when a
  // stale origin from an earlier port is sitting in localStorage.
  saveLocal({
    ...loadLocal(),
    source: 'local',
    api: location.origin,
    app: location.origin,
    // config.js keeps "local" and "your own" on its own machine address, which the panel
    // reads for the engine picker and prefs; point that at the preview too.
    ownApi: location.origin,
    ownApp: location.origin,
    video: preview.video || '',
    title: preview.title || '',
    handle: 'preview',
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

  const event = () => {
    const handlers = new Set()
    return {
      addListener: (fn) => handlers.add(fn),
      removeListener: (fn) => handlers.delete(fn),
      hasListener: (fn) => handlers.has(fn),
    }
  }

  const lecture = () => ({
    video: preview.video || '',
    title: preview.title || '',
    channel: preview.channel || '',
    time: preview.time || 0,
    duration: preview.duration || 0,
  })

  async function sendMessage(message = {}) {
    switch (message.kind) {
      case 'where':
        return { tabId: 1 }
      case 'reachable':
        return { onYouTube: true }
      case 'dashboard':
        return { url: location.origin }
      case 'panel-state':
        return { open: true }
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
      id: 'preview',
      getURL: (path) => new URL(String(path || '').replace(/^\//, ''), `${location.origin}/`).href,
      sendMessage,
      onMessage: event(),
    },
    tabs: {
      async query() {
        return [{ id: 1, active: true, currentWindow: true, url: `https://www.youtube.com/watch?v=${preview.video}`, title: preview.title }]
      },
      async sendMessage(id, message) {
        return message?.kind === 'state' ? lecture() : true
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

  // panel.js sets the thumbnail to i.ytimg.com; the preview server has no network fixtures,
  // so route those assignments at a local placeholder instead of logging a failed request.
  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src')
  if (src) {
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
