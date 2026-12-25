// @ts-check
const SHARE_PATH = /^\/v\/([\w-]{11})\/?$/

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
