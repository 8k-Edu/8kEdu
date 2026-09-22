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

window.addEventListener('message', (e) => {
  if (e.source !== window || e.data?.tag !== TAG || e.data.dir !== 'req') return
  const reply = (payload) =>
    window.postMessage({ tag: TAG, dir: 'res', id: e.data.id, payload }, '*')
  if (e.data.kind === 'details') reply(details())
  else if (e.data.kind === 'seek') {
    const player = document.querySelector('#movie_player')
    try { player?.seekTo?.(e.data.time, true) } catch { /* ignore */ }
    reply(true)
  } else reply(null)
})
