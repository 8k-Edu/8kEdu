// Widgets minted on YouTube should land in the learner's own dashboard, not under the shared
// guest owner. Reading the session the dashboard already persisted avoids a second sign-in
// surface, and avoids pinning an extension id the way externally_connectable would.
function decode(raw) {
  const body = raw.startsWith('base64-') ? atob(raw.slice(7)) : raw
  return JSON.parse(body)
}

function session() {
  for (const key of Object.keys(localStorage)) {
    if (!/^sb-.+-auth-token$/.test(key)) continue
    try {
      const value = decode(localStorage.getItem(key))
      const held = value?.currentSession || value
      if (held?.access_token) return { token: held.access_token, handle: held.user?.id || '' }
    } catch { /* not the shape we expect */ }
  }
  return null
}

let last = ''

function sync() {
  const found = session()
  const token = found?.token || ''
  if (token === last) return
  last = token
  chrome.runtime.sendMessage({ kind: 'session', token, handle: found?.handle || '' })
}

sync()
window.addEventListener('storage', sync)
setInterval(sync, 30000)
