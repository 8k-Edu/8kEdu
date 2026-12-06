// Types for the MAIN-world page script: the YouTube globals it reads, and the postMessage
// protocol content.js consumes. Type-only; nothing here is emitted or loaded at runtime.

interface KeduCaptionTrack {
  lang: string
  asr: boolean
  url: string
}

interface KeduDetails {
  video: string
  title: string
  author: string
  duration: number
  tracks: KeduCaptionTrack[]
}

type KeduPageRequest =
  | { tag: string; dir: 'req'; id: number; kind: 'details' }
  | { tag: string; dir: 'req'; id: number; kind: 'seek'; time: number }
  | { tag: string; dir: 'req'; id: number; kind: 'theater'; mode: string }

interface KeduPageResponse {
  tag: string
  dir: 'res'
  id: number
  payload: unknown
}

interface YtCaptionTrack {
  languageCode?: string
  kind?: string
  baseUrl?: string
}

interface YtPlayerResponse {
  videoDetails?: {
    videoId?: string
    title?: string
    author?: string
    lengthSeconds?: string
  }
  captions?: {
    playerCaptionsTracklistRenderer?: {
      captionTracks?: YtCaptionTrack[]
    }
  }
}

interface YtMoviePlayerElement extends HTMLElement {
  getPlayerResponse?: () => YtPlayerResponse | null
  seekTo?: (time: number, allowSeekAhead?: boolean) => void
}

interface Window {
  ytInitialPlayerResponse?: YtPlayerResponse | null
}
