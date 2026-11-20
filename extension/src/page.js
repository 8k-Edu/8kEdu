// MAIN world: ytInitialPlayerResponse and the player object are page globals an isolated
// content script cannot see. This exposes just enough of them over postMessage.
const TAG = '8kedu'

function playerResponse() {
  const player = document.querySelector('#movie_player')
  if (player && player.getPlayerResponse) {
    try {
      const live = player.getPlayerResponse()
      if (live) return live
    } catch { /* player not ready */ }
  }
  return window.ytInitialPlayerResponse || null
}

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
  if (e.isTrusted && e.target?.closest?.('.ytp-size-button')) panelTheater = false
}, true)
function theater(mode) {
  const btn = document.querySelector('.ytp-size-button')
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

window.addEventListener('message', (e) => {
  if (e.source !== window || e.data?.tag !== TAG || e.data.dir !== 'req') return
  const reply = (payload) =>
    window.postMessage({ tag: TAG, dir: 'res', id: e.data.id, payload }, '*')
  if (e.data.kind === 'details') reply(details())
  else if (e.data.kind === 'seek') {
    const player = document.querySelector('#movie_player')
    try { player?.seekTo?.(e.data.time, true) } catch { /* ignore */ }
    reply(true)
  } else if (e.data.kind === 'theater') reply(theater(e.data.mode))
  else reply(null)
})
