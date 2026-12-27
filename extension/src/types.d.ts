// Type-only declarations shared by the checked extension sources. Nothing here is emitted or
// loaded at runtime; config.js and background.js opt in with `// @ts-check`.

interface KeduAddress {
  api: string
  app: string
}

type KeduSource = 'local' | 'cloud' | 'kedu'

interface KeduSourceInfo {
  id: KeduSource
  label: string
  hint: string
}

interface KeduEngine {
  id: string
  label?: string
  model?: string
  models?: string[]
  available?: boolean
  metered?: boolean
  auth?: boolean
  needs_sign_in?: boolean
}

interface KeduPrefs {
  source?: KeduSource
  engine?: string
  model?: string
}

interface KeduInfo {
  backend?: string
  model?: string
  mode?: string
  cloud?: boolean
}

interface KeduEnginesReply {
  engines?: KeduEngine[]
}

interface KeduBilling {
  credits?: number
}

interface KeduCue {
  start: number
  end: number
  text: string
}

interface KeduTranscriptReply {
  video?: string
  cues?: KeduCue[]
}

interface KeduTimedTextSegment {
  utf8?: string
}

interface KeduTimedTextEvent {
  tStartMs?: number
  dDurationMs?: number
  segs?: KeduTimedTextSegment[]
}

interface KeduTimedText {
  events?: KeduTimedTextEvent[]
}

interface KeduWidgetSpec {
  widget?: string
  title?: string
  explanation?: string
  time?: number
  error?: string
  [key: string]: unknown
}

interface KeduSettings {
  api: string
  app: string
  token?: string
  engine?: string
  model?: string
}

interface KeduStorage {
  api?: string
  app?: string
  ownApi?: string
  ownApp?: string
  source?: KeduSource
  picks?: unknown
  token?: string
  handle?: string
  mode?: string
  engine?: string
  model?: string
  panelOnClick?: boolean
  video?: string
  spec?: KeduWidgetSpec | null
  specError?: string
  stage?: string
  capture?: string
  captureRegion?: boolean
  siwcAuthTab?: number | null
  siwcReturnTab?: number | null
}

interface KeduSessionStorage {
  panelBeatAt?: number
  panelTab?: number | null
  panelVisible?: boolean
  panelVisibleAt?: number
  panelOpenTabs?: number[]
  lectureTab?: number | null
}

interface KeduFetchResult<T = unknown> {
  ok: boolean
  status?: number
  data?: T | null
  error?: string
}

interface KeduConfig {
  MODES: Record<'local' | 'cloud', KeduAddress>
  OWN: KeduAddress
  KEDU: KeduAddress
  SOURCES: KeduSourceInfo[]
  ALLOW: Record<string, ((id: string) => boolean) | undefined>
  EMPTY_HINT: Record<KeduSource, string>
  CREDIT_FULL: number
  trim: (url: string | null | undefined) => string
  modeOf: (url: string) => 'local' | 'cloud'
  addressFor: (source: string, own?: KeduAddress | null) => KeduAddress
  apiFor: (source: string, own?: KeduAddress | null) => string
  appFor: (source: string, own?: KeduAddress | null) => string
  enginesFor: (source: string, catalogue?: KeduEngine[] | null) => KeduEngine[]
  ownBase: (own?: KeduAddress | null) => string
  prefs: (api: string) => Promise<KeduFetchResult<KeduPrefs>>
  read: () => Promise<Partial<KeduStorage>>
  write: (patch: Partial<KeduStorage>) => Promise<void>
  info: (api: string) => Promise<KeduFetchResult<KeduInfo>>
  engines: (api: string, init?: RequestInit) => Promise<KeduFetchResult<KeduEnginesReply>>
  siwcStatus: (api: string) => Promise<KeduFetchResult<KeduSiwcStatus>>
  billing: (api: string, token: string) => Promise<KeduFetchResult<KeduBilling>>
}

interface KeduSiwcStatus {
  enabled?: boolean
  signed_in?: boolean
  pending?: boolean
  error?: string
  email?: string
  token?: string
}

interface KeduWidgetPayload {
  video: string
  time: number
  image: string
  text: string
  x?: number
  y?: number
  w?: number
  h?: number
}

type KeduWorkerMessage =
  | { kind: 'widget'; payload: KeduWidgetPayload }
  | { kind: 'transcript'; video: string; url: string }
  | { kind: 'progress'; stage: 'capturing' | 'reading' | 'error'; preview?: string; region?: boolean; error?: string }
  | { kind: 'lecture'; video: string }
  | { kind: 'dashboard'; source?: string }
  | { kind: 'where' }
  | { kind: 'session'; token?: string; handle?: string; mode?: string }
  | { kind: 'settings' }
  | { kind: 'reachable' }
  | { kind: 'panel'; toggle?: boolean; tabId?: number }
  | { kind: 'panel-present' }
  | { kind: 'panel-state' }
  | { kind: 'open'; path: string }
  | { kind: 'siwcSignIn'; returnTabId?: number }

// `ok` says the handler ran, not that it succeeded — see extension/src/panel.js askWorker.
type KeduWorkerReply<T = unknown> =
  | { ok: true; result: T }
  | { ok: false; error: string }

interface KeduPanelReply {
  opened?: boolean
  closed?: boolean
  gestureless?: boolean
}

interface KeduReachableReply {
  onYouTube: boolean
  alive: boolean
  tabId?: number
}

interface KeduWhereReply {
  tabId: number | null
}

interface KeduDashboardReply {
  url: string
}

interface KeduPanelPresence {
  up: boolean
  tabId: number | null
}

interface KeduPanelStateReply {
  at?: number
  now: number
}

type KeduSignInStart = { ok: boolean; url?: string; error?: string }

type KeduSignInReply = { ok: true } | { ok: false; error: string }

type KeduContentMessage =
  | { kind: 'theater'; mode?: 'in' | 'out' }
  | { kind: 'seek'; time: number }
  | { kind: 'invoke'; act?: string }
  | { kind: 'state' }

interface KeduLectureState {
  video: string
  title: string
  channel: string
  duration: number
  time: number
}

// The table is keyed by kind, so each handler is written against its own message shape; the
// listener only has the runtime kind, hence the wider callable at the lookup site.
type KeduWorkerHandler = (msg: any, sender: chrome.runtime.MessageSender) => Promise<unknown>

type KeduWorkerHandlers = {
  [K in KeduWorkerMessage['kind']]: (
    msg: Extract<KeduWorkerMessage, { kind: K }>,
    sender: chrome.runtime.MessageSender,
  ) => Promise<unknown>
}
