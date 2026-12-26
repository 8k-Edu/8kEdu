// @ts-check
// Widgets minted on YouTube should land in the learner's own dashboard, not under the shared
// guest owner. Reading the session the dashboard already persisted avoids a second sign-in
// surface, and avoids pinning an extension id the way externally_connectable would.
/** @param {string} raw */
function decode(raw) {
  const body = raw.startsWith('base64-') ? atob(raw.slice(7)) : raw
  return JSON.parse(body)
}

// The dashboard has two kinds of identity (see app/src/supa.js): a real Supabase session, and a
// local guest id used when anonymous sign-in is unavailable. Reading only the first makes the
// extension say "not signed in" while the dashboard shows a signed-in guest.
function session() {
  for (const key of Object.keys(localStorage)) {
    if (!/^sb-.+-auth-token$/.test(key)) continue
    try {
      const raw = localStorage.getItem(key)
      if (raw == null) continue
      const value = decode(raw)
      const held = value?.currentSession || value
      if (held?.access_token) {
        return { token: held.access_token, handle: held.user?.id || '', mode: 'cloud' }
      }
    } catch { /* not the shape we expect */ }
  }
  const guest = localStorage.getItem('8kedu-guest-id')
  // No token on purpose: a guest id is not a bearer credential, and the server already files
  // these widgets under its guest owner. This only keeps the two surfaces telling one story.
  return guest ? { token: '', handle: guest, mode: 'local' } : null
}

let last = ''

function sync() {
  const found = session()
  const seen = `${found?.token || ''}|${found?.handle || ''}|${found?.mode || ''}`
  if (seen === last) return
  last = seen
  void chrome.runtime.sendMessage({
    kind: 'session',
    token: found?.token || '',
    handle: found?.handle || '',
    mode: found?.mode || '',
  })
}

sync()
// `storage` only fires in *other* tabs, so signing in on this one would otherwise wait out the
// whole interval before the extension heard about it.
window.addEventListener('storage', sync)
window.addEventListener('focus', sync)
document.addEventListener('visibilitychange', sync)
document.addEventListener('click', () => setTimeout(sync, 400))
setInterval(sync, 5000)
