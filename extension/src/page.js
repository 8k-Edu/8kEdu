// @ts-check
// MAIN world: ytInitialPlayerResponse and the player object are page globals an isolated
// content script cannot see. This exposes just enough of them over postMessage.
// tsc checks both content scripts in one global scope; named apart from content.js's TAG.
const PAGE_TAG = '8kedu'

/** @returns {YtMoviePlayerElement | null} */
function moviePlayer() {
  return /** @type {YtMoviePlayerElement | null} */ (document.querySelector('#movie_player'))
}

/** @returns {YtPlayerResponse | null} */
function playerResponse() {
  const player = moviePlayer()
  if (player && player.getPlayerResponse) {
    try {
      const live = player.getPlayerResponse()
      if (live) return live
    } catch { /* player not ready */ }
  }
  return window.ytInitialPlayerResponse || null
}

/** @returns {KeduDetails} */
function details() {
  const r = playerResponse()
  const tracks = r?.captions?.playerCaptionsTracklistRenderer?.captionTracks || []
  return {
    video: r?.videoDetails?.videoId || '',
    title: r?.videoDetails?.title || '',
    author: r?.videoDetails?.author || '',
    duration: Number(r?.videoDetails?.lengthSeconds || 0),
    tracks: tracks.map((t) => ({
      lang: t.languageCode || '',
      asr: t.kind === 'asr',
      url: t.baseUrl || '',
    })),
  }
}

// Clicking the size button toggles wide/default, so knowing the current layout matters. The
// flag remembers theater this page initiated so exiting the panel restores the learner's own
// layout instead of blindly un-theatering. A real click on the real button is the learner
// changing their mind — the flag drops and the panel stops owning the layout.
let panelTheater = false
document.addEventListener('click', (e) => {
  if (e.isTrusted && e.target instanceof Element && e.target.closest('.ytp-size-button')) panelTheater = false
}, true)

/** @param {string} [mode] */
function theater(mode) {
  const btn = /** @type {HTMLElement | null} */ (document.querySelector('.ytp-size-button'))
  if (!btn) return false
  const up = document.querySelector('ytd-watch-flexy')?.hasAttribute('theater')
  if (mode === 'out') {
    if (panelTheater && up) btn.click()
    panelTheater = false
  } else if (up) {
    panelTheater = false
  } else {
    btn.click()
    panelTheater = true
  }
  return true
}

/**
 * @param {unknown} value
 * @returns {value is KeduPageRequest}
 */
function isRequest(value) {
  if (typeof value !== 'object' || value === null) return false
  const msg = /** @type {Record<string, unknown>} */ (value)
  return msg.tag === PAGE_TAG && msg.dir === 'req'
}

window.addEventListener('message', (e) => {
  const data = /** @type {unknown} */ (e.data)
  if (e.source !== window || !isRequest(data)) return
  /** @param {unknown} payload */
  const reply = (payload) =>
    window.postMessage({ tag: PAGE_TAG, dir: 'res', id: data.id, payload }, '*')
  if (data.kind === 'details') reply(details())
  else if (data.kind === 'seek') {
    const player = moviePlayer()
    try { player?.seekTo?.(data.time, true) } catch { /* ignore */ }
    reply(true)
  } else if (data.kind === 'theater') reply(theater(data.mode))
  else reply(null)
})
