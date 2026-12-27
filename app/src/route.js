// @ts-check
const SHARE_PATH = /^\/v\/([\w-]{11})\/?$/
const QUALITY_PATH = /^\/quality\/?$/

export function videoFromLocation(pathname = '', search = '') {
  const q = new URLSearchParams(search).get('v')
  if (q) return q
  const m = pathname.match(SHARE_PATH)
  return m ? m[1] : null
}

export function isQualityPath(pathname = '') {
  return QUALITY_PATH.test(pathname)
}

export function qualityPath(vid = '') {
  return vid ? `/quality?v=${encodeURIComponent(vid)}` : '/quality'
}

export function appRoot(pathname = '/') {
  return pathname.replace(SHARE_PATH, '/').replace(QUALITY_PATH, '/') || '/'
}
