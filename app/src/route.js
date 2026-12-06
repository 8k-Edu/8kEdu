// @ts-check
// The lecture a URL points at. `?v=<id>` is the in-app link; `/v/<id>` is the public share
// link serve.py renders with preview tags (under either build base, /8kedu/ or /).
const SHARE_PATH = /\/v\/([\w-]{11})\/?$/

export function videoFromLocation(pathname = '', search = '') {
  const q = new URLSearchParams(search).get('v')
  if (q) return q
  const m = pathname.match(SHARE_PATH)
  return m ? m[1] : null
}

// Leaving a share page must drop its /v/<id> path, or the lecture would reopen from the path.
export function appRoot(pathname = '/') {
  return pathname.replace(SHARE_PATH, '/') || '/'
}
