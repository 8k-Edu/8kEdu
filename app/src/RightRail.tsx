import type { CSSProperties, ComponentType, ReactNode, RefObject } from 'react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { CATALOG, LiveWidget, P, Stamp, go, mono, thumb, useRailMode, videoData } from './surface'
import { buildConceptIndex, searchTranscript, significantTokens } from './studyguide.js'
import { SignInDialog } from './SignInDialog'

type Theme = import('./surface').Theme
type RailConcept = import('./refinement.js').WidgetSpec & { time: number }
type Identity = import('./api-types').Identity
type WidgetResponse = import('./api-types').WidgetResponse
type WidgetSpec = import('./refinement.js').WidgetSpec
type Cue = import('./studyguide.js').Cue
type Exemplar = import('./studyguide.js').Exemplar
type Video = import('./studyguide.js').Video

type TimedSpec = WidgetSpec & { time: number }

// A cross-video concept as buildConceptIndex returns it.
interface ConceptNode {
  slug: string
  name: string
  exemplars: Exemplar[]
  videoIds: string[]
  teachers: string[]
  widgets: (string | undefined)[]
  crossVideo: boolean
}

interface Hit {
  text: string
  time: number
  score?: number
}

interface Turn {
  q: string
  answer?: string | null
  empty?: string | null
  thinking?: boolean
  loading?: boolean
  needSignIn?: boolean
  needTranscript?: boolean
  hits?: Hit[]
  nodes?: ConceptNode[]
  spec?: TimedSpec
  note?: string
  mark?: object
}

interface Tab {
  id: string
  label: string
  badge?: number
}

interface SignInDialogProps {
  T: Theme
  reason: string
  onClose: () => void
  onIdentity: (identity: Identity | null) => void
}

const SignInDialogTyped: ComponentType<SignInDialogProps> = SignInDialog

const OPEN_KEY = '8kedu-rail-open'
const OPEN_EVENT = '8kedu-assistant-open'
const TOGGLE_EVENT = '8kedu-rail-toggle'

export const openAssistant = () => dispatchEvent(new CustomEvent(OPEN_EVENT))

// The rail is a column, so the page around it has to know how wide to be — which means this
// state cannot live inside the rail alone.
export function useRailOpen(): [boolean, (next: boolean) => void] {
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_KEY) !== '0')
  useEffect(() => {
    const sync = (e: Event) => setOpen((e as CustomEvent<boolean>).detail)
    addEventListener(TOGGLE_EVENT, sync)
    return () => removeEventListener(TOGGLE_EVENT, sync)
  }, [])
  const set = (next: boolean) => {
    localStorage.setItem(OPEN_KEY, next ? '1' : '0')
    dispatchEvent(new CustomEvent(TOGGLE_EVENT, { detail: next }))
  }
  return [open, set]
}

const rankConcepts = (nodes: ConceptNode[], query: string, limit = 6): ConceptNode[] => {
  const wanted = new Set(significantTokens(query))
  if (!wanted.size) return []
  return nodes
    .map(n => {
      const hay = [n.name, ...n.exemplars.map(e => `${e.title} ${e.explanation}`)].join(' ')
      return { node: n, score: new Set(significantTokens(hay).filter(w => wanted.has(w))).size }
    })
    .filter(x => x.score)
    .sort((a, b) => b.score - a.score || b.node.exemplars.length - a.node.exemplars.length)
    .slice(0, limit)
    .map(x => x.node)
}

const useConceptIndex = (enabled: boolean): ConceptNode[] | null => {
  const [index, setIndex] = useState<ConceptNode[] | null>(null)
  const started = useRef(false)
  useEffect(() => {
    if (!enabled || started.current) return
    started.current = true
    void Promise.all(CATALOG.map(async v => ({ ...v, ...(await videoData(v.id)) })))
      // api-types leaves widget params loose; studyguide reads the widget-specific shapes.
      .then(loaded => setIndex(buildConceptIndex(loaded as unknown as Video[])))
  }, [enabled])
  return index
}

interface TabsProps {
  T: Theme
  tabs: Tab[]
  value: string
  onChange: (id: string) => void
}

function Tabs({ T, tabs, value, onChange }: TabsProps) {
  return (
    <div style={{ display: 'flex', gap: 2, padding: '0 8px', borderBottom: `1px solid ${T.line}`, flexShrink: 0 }}>
      {tabs.map(t => {
        const on = t.id === value
        return (
          <button key={t.id} onClick={() => onChange(t.id)} style={{
            background: 'none', border: 'none', cursor: 'pointer', padding: '12px 10px 10px',
            fontSize: 13.5, fontWeight: on ? 700 : 500, color: on ? T.acc : T.muted,
            borderBottom: `2px solid ${on ? T.acc : 'transparent'}`, marginBottom: -1,
            display: 'flex', alignItems: 'center', gap: 6,
          }}>
            {t.label}
            {t.badge != null && (
              <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, color: on ? T.acc : T.faint,
                background: on ? `${T.acc}1f` : `${T.muted}1f`, borderRadius: 999, padding: '1px 6px' }}>
                {t.badge}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

interface CardProps {
  T: Theme
  icon: ReactNode
  title: ReactNode
  children: ReactNode
}

function Card({ T, icon, title, children }: CardProps) {
  return (
    <div style={{ border: `1px solid ${T.line}`, borderRadius: 12, padding: 16, background: T.quote }}>
      <div style={{ fontSize: 17, color: T.acc, marginBottom: 8 }}>{icon}</div>
      <div style={{ fontSize: 14, fontWeight: 700, color: T.text, marginBottom: 6 }}>{title}</div>
      <div style={{ fontSize: 12.5, lineHeight: 1.6, color: T.muted }}>{children}</div>
    </div>
  )
}

interface ChipsProps {
  T: Theme
  items?: string[] | null
  onPick: (s: string) => void
  busy: boolean
}

function Chips({ T, items, onPick, busy }: ChipsProps) {
  if (!items?.length) return null
  return (
    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
      {items.map(s => (
        <button key={s} disabled={busy} onClick={() => onPick(s)} style={{
          background: 'none', border: `1px solid ${T.line}`, color: T.muted, borderRadius: 999,
          padding: '4px 11px', fontSize: 11.5, cursor: busy ? 'wait' : 'pointer',
        }}>{s}</button>
      ))}
    </div>
  )
}

interface LandingProps {
  T: Theme
  grounded: boolean
  suggestions?: string[] | null
  onPick: (s: string) => void
  busy: boolean
  onPullTranscript?: (() => void | Promise<void>) | null
  pulling: boolean
}

function Landing({ T, grounded, suggestions, onPick, busy, onPullTranscript, pulling }: LandingProps) {
  return (
    <div style={{ padding: '24px 16px', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16 }}>
      <div style={{ fontSize: 26, color: T.acc }}>✦</div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(148px, 1fr))', gap: 12, width: '100%' }}>
        <Card T={T} icon="🎯" title="Point &amp; ask">
          Drag a box over anything on the video and that region becomes its own widget.
        </Card>
        <Card T={T} icon="❝" title="Select a passage">
          Highlight any line of the transcript to turn that moment into something you can edit.
        </Card>
      </div>
      <Chips T={T} items={suggestions} onPick={onPick} busy={busy} />
      <div style={{ fontSize: 12.5, color: T.faint, textAlign: 'center', lineHeight: 1.6 }}>
        {grounded
          ? 'Answers are passages from this lecture, cited by timestamp — or ask for a widget and one gets built.'
          : 'No transcript here, so this searches every concept in the library instead of this lecture.'}
      </div>
      {!grounded && onPullTranscript && (
        <button onClick={onPullTranscript} disabled={pulling}
          style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 8,
                   padding: '9px 14px', fontSize: 12.5, fontWeight: 600,
                   cursor: pulling ? 'default' : 'pointer', opacity: pulling ? .6 : 1 }}>
          {pulling ? 'fetching the transcript…' : 'Get context (pull transcript)'}
        </button>
      )}
    </div>
  )
}

interface AnswerProps {
  T: Theme
  hit: Hit
  onSeek?: (t: number) => void
  onMint: (hit: Hit) => void | Promise<void>
  busy: boolean
}

function Answer({ T, hit, onSeek, onMint, busy }: AnswerProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ fontSize: 14, lineHeight: 1.7, color: T.sub }}>
        {hit.text}{' '}
        <span style={{ whiteSpace: 'nowrap' }}><Stamp T={T} t={hit.time} onSeek={onSeek} /></span>
      </div>
      <button onClick={() => onMint(hit)} disabled={busy} style={{
        alignSelf: 'flex-start', background: 'none', border: `1px solid ${T.line}`, color: T.muted,
        borderRadius: 999, padding: '3px 11px', fontSize: 11.5, cursor: busy ? 'wait' : 'pointer',
      }}>{busy ? '…' : '✦ make this a widget'}</button>
    </div>
  )
}

interface ConceptResultProps {
  T: Theme
  node: ConceptNode
}

function ConceptResult({ T, node }: ConceptResultProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ fontSize: 14.5, fontWeight: 700, color: T.text, textTransform: 'capitalize' }}>{node.name}</div>
      <div style={{ fontFamily: mono, fontSize: 11, color: T.faint }}>
        {node.exemplars.length} moment{node.exemplars.length === 1 ? '' : 's'} · {node.videoIds.length} lecture
        {node.videoIds.length === 1 ? '' : 's'}{node.teachers.length ? ` · ${node.teachers.join(', ')}` : ''}
      </div>
      <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap' }}>
        <button onClick={() => go(`view=concept&c=${node.slug}`)} style={{ background: T.acc, color: T.accText,
          border: 'none', borderRadius: 999, padding: '4px 12px', fontSize: 11.5, fontWeight: 700, cursor: 'pointer' }}>
          every teacher →
        </button>
        {node.videoIds.slice(0, 2).map(id => (
          <button key={id} onClick={() => go(`view=study&v=${id}`)} style={{ background: 'transparent',
            border: `1px solid ${T.line}`, color: T.muted, borderRadius: 999, padding: '4px 12px',
            fontSize: 11.5, cursor: 'pointer' }}>study guide</button>
        ))}
      </div>
    </div>
  )
}

// The model is asked for "- " lines, so render those as a list rather than as one run-on
// paragraph with stray hyphens in it.
interface AnswerTextProps {
  T: Theme
  text: string
}

function AnswerText({ T, text }: AnswerTextProps) {
  const blocks: ({ list: true; items: string[] } | { list: false; text: string })[] = []
  for (const line of String(text).split('\n')) {
    const row = line.trim()
    if (!row) continue
    const bullet = /^[-*•]\s+/.test(row)
    const body = bullet ? row.replace(/^[-*•]\s+/, '') : row
    const last = blocks[blocks.length - 1]
    if (bullet && last?.list) last.items.push(body)
    else if (bullet) blocks.push({ list: true, items: [body] })
    else blocks.push({ list: false, text: body })
  }
  const base = { fontSize: 13.5, lineHeight: 1.65, color: T.text }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {blocks.map((block, i) => (block.list
        ? <ul key={i} style={{ ...base, margin: 0, paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 5 }}>
            {block.items.map((item, j) => <li key={j}>{item}</li>)}
          </ul>
        : <p key={i} style={{ ...base, margin: 0 }}>{block.text}</p>))}
    </div>
  )
}

interface ThreadProps {
  T: Theme
  turns: Turn[]
  onSeek?: (t: number) => void
  onMint: (hit: Hit) => void | Promise<void>
  onGenerate?: (q: string) => void | Promise<void>
  onSignIn?: (q: string) => void
  busy: boolean
  endRef: RefObject<HTMLDivElement | null>
}

function Thread({ T, turns, onSeek, onMint, onGenerate, onSignIn, busy, endRef }: ThreadProps) {
  return (
    <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 22 }}>
      {turns.map((turn, i) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ background: T.quote, border: `1px solid ${T.line}`, borderRadius: 12,
            padding: '11px 14px', fontSize: 14, lineHeight: 1.6, color: T.text }}>
            {turn.q}
          </div>
          {turn.thinking && (
            <div style={{ fontSize: 13, color: T.faint, lineHeight: 1.6 }}>reading the transcript…</div>
          )}
          {turn.answer && <AnswerText T={T} text={turn.answer} />}
          {turn.empty && (
            <div style={{ fontSize: 13, color: T.faint, lineHeight: 1.6 }}>{turn.empty}</div>
          )}
          {turn.needSignIn && onSignIn && (
            // The dialog opens by itself the first time; this is how it comes back after the
            // learner closes it, so the answer is not stranded behind a dismissed popup.
            <button onClick={() => onSignIn(turn.q)} style={{ alignSelf: 'flex-start',
              background: T.acc, color: T.accText, border: 'none', borderRadius: 999,
              padding: '5px 14px', fontSize: 12, fontWeight: 700, cursor: 'pointer' }}>
              Sign in to ask
            </button>
          )}
          {onGenerate && (
            <button onClick={() => onGenerate(turn.q)} disabled={busy} style={{
              alignSelf: 'flex-start', background: turn.empty ? T.acc : 'none',
              color: turn.empty ? T.accText : T.muted,
              border: turn.empty ? 'none' : `1px solid ${T.line}`, borderRadius: 999,
              padding: '4px 12px', fontSize: 11.5, fontWeight: turn.empty ? 700 : 400,
              cursor: busy ? 'wait' : 'pointer',
            }}>{busy ? 'building…' : '✦ build a widget for this'}</button>
          )}
          {(turn.hits || []).map(hit => (
            <Answer key={hit.time} T={T} hit={hit} onSeek={onSeek} onMint={onMint} busy={busy} />
          ))}
          {(turn.nodes || []).map(node => <ConceptResult key={node.slug} T={T} node={node} />)}
          {turn.loading && <div style={{ fontSize: 13, color: T.faint }}>reading the library…</div>}
          {turn.spec && <LiveWidget T={T} spec={turn.spec} onSeek={onSeek} />}
          {turn.note && <div style={{ fontFamily: mono, fontSize: 11.5, color: T.faint }}>{turn.note}</div>}
        </div>
      ))}
      <div ref={endRef} />
    </div>
  )
}

const formatAt = (t: number | null | undefined): string => {
  const s = Math.max(0, Math.floor(t || 0))
  const m = Math.floor(s / 60)
  return `${m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`
}

interface ComposerProps {
  T: Theme
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  placeholder: string
  engine?: string | null
  at?: number | null
}

function Composer({ T, value, onChange, onSubmit, placeholder, engine, at }: ComposerProps) {
  return (
    <form onSubmit={e => { e.preventDefault(); onSubmit() }} style={{
      flexShrink: 0, margin: 12, border: `1px solid ${T.line}`, borderRadius: 12, background: T.quote,
      padding: 10, display: 'flex', flexDirection: 'column', gap: 8,
    }}>
      <input value={value} onChange={e => onChange(e.target.value)} placeholder={placeholder}
        style={{ background: 'none', border: 'none', outline: 'none', color: T.text, fontSize: 14, padding: '2px 2px' }} />
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        {at != null && (
          <span title="the moment this question is asked at" style={{ fontFamily: mono, fontSize: 11, color: T.muted,
            border: `1px solid ${T.line}`, borderRadius: 999, padding: '3px 10px' }}>
            ⏱ {formatAt(at)}
          </span>
        )}
        {engine && (
          <span title="the engine answering right now" style={{ fontFamily: mono, fontSize: 11, color: T.muted,
            border: `1px solid ${T.line}`, borderRadius: 999, padding: '3px 10px' }}>
            ✦ {engine}
          </span>
        )}
        <button type="submit" title="ask" style={{ marginLeft: 'auto', width: 30, height: 30, borderRadius: 999,
          background: T.acc, color: T.accText, border: 'none', cursor: 'pointer', fontSize: 14, lineHeight: 1 }}>↑</button>
      </div>
    </form>
  )
}

interface SimilarProps {
  T: Theme
  concepts?: RailConcept[] | null
  index: ConceptNode[] | null
}

function Similar({ T, concepts, index }: SimilarProps) {
  const related = useMemo(() => {
    if (!index) return null
    const mine = new Set((concepts || []).flatMap(c => significantTokens(c.title ?? '')))
    return index
      .filter(n => n.crossVideo && significantTokens(n.name).some(w => mine.has(w)))
      .slice(0, 12)
  }, [concepts, index])

  if (!related) return <div style={{ padding: 16, fontSize: 13, color: T.faint }}>reading the library…</div>
  if (!related.length) {
    return (
      <div style={{ padding: 16, fontSize: 13, color: T.faint, lineHeight: 1.6 }}>
        No other teacher in the library covers these concepts yet.
      </div>
    )
  }
  return (
    <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ fontSize: 12, color: T.faint, lineHeight: 1.6 }}>
        Concepts from this lecture that another teacher also explains.
      </div>
      {related.map(n => (
        <div key={n.slug} style={{ border: `1px solid ${T.line}`, borderRadius: 12, padding: 14, background: T.quote }}>
          <ConceptResult T={T} node={n} />
          <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
            {n.videoIds.slice(0, 4).map(id => (
              <img key={id} src={thumb(id)} alt="" style={{ width: 54, height: 30, objectFit: 'cover', borderRadius: 4 }} />
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

type Moment = RailConcept & { mine?: boolean; by?: string }

// Who made a moment comes from the server as `mine`/`by` — never a raw owner id, so a public
// timeline cannot be read as a list of the people on it. See _attribution in serve.py.
const MOMENT_FILTERS: { id: 'all' | 'mine' | 'others'; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'mine', label: 'Yours' },
  { id: 'others', label: 'Others' },
]

interface MomentsProps {
  T: Theme
  concepts?: Moment[] | null
  onSeek?: (t: number) => void
}

function Moments({ T, concepts, onSeek }: MomentsProps) {
  const [filter, setFilter] = useState<'all' | 'mine' | 'others'>('all')
  const all = concepts || []
  const made = all.filter(c => c.user_made || c.by)
  const counts: Record<'all' | 'mine' | 'others', number> = {
    all: all.length,
    mine: made.filter(c => c.mine).length,
    others: made.filter(c => c.by && !c.mine).length,
  }
  const shown = filter === 'all' ? all
    : filter === 'mine' ? made.filter(c => c.mine)
      : made.filter(c => c.by && !c.mine)

  return (
    <div style={{ padding: 8 }}>
      <div style={{ display: 'flex', gap: 6, padding: '2px 4px 10px' }}>
        {MOMENT_FILTERS.map(f => (
          <button key={f.id} onClick={() => setFilter(f.id)} style={{
            fontSize: 11.5, padding: '4px 10px', borderRadius: 999, cursor: 'pointer',
            background: filter === f.id ? T.acc : 'transparent',
            color: filter === f.id ? T.accText : T.muted,
            border: `1px solid ${filter === f.id ? T.acc : T.line}`,
          }}>{f.label} {counts[f.id]}</button>
        ))}
      </div>
      {!shown.length && (
        <div style={{ padding: 12, fontSize: 12.5, color: T.faint, lineHeight: 1.5 }}>
          {filter === 'mine'
            ? 'Nothing of yours on this lecture yet — drag a box over the video to make one.'
            : filter === 'others'
              ? 'No moments from anyone else yet. Shared timelines are coming.'
              : 'no moments yet'}
        </div>
      )}
      {shown.map((c, i) => (
        <button key={`${c.widget}@${Math.round(c.time)}-${i}`} onClick={() => onSeek?.(c.time)} style={{
          display: 'flex', gap: 10, alignItems: 'center', width: '100%', textAlign: 'left',
          background: 'none', border: 'none', cursor: 'pointer', padding: '8px 8px', borderRadius: 8,
        }}>
          <Stamp T={T} t={c.time} plain />
          <span style={{ fontSize: 13, color: T.sub, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {c.title}
          </span>
          {c.by && (
            <span title={c.mine ? 'you made this' : `made by ${c.by}`} style={{
              marginLeft: 'auto', flexShrink: 0, fontSize: 10.5, padding: '2px 7px', borderRadius: 999,
              color: c.mine ? T.acc : T.faint, border: `1px solid ${c.mine ? T.acc + '55' : T.line}`,
            }}>{c.by}</span>
          )}
        </button>
      ))}
    </div>
  )
}

// alphaXiv's reader docks its assistant as a real column rather than floating it, so the answer
// and the thing it is about stay on screen together. `hidden` veils it for the region drag
// without unmounting — a thread the learner built must survive reaching for the video.
interface RightRailProps {
  T: Theme
  videoId?: string
  cues?: Cue[] | null
  concepts?: RailConcept[] | null
  onSeek?: (t: number) => void
  onMint?: (payload: { text: string; time: number; ask: string }) => void | Promise<unknown>
  onGenerate?: (q: string) => void | Promise<unknown>
  suggestions?: string[]
  at?: number
  onPullTranscript?: () => void | Promise<void>
  onAsk?: (q: string) => Promise<string>
  hidden?: boolean
  engine?: string | null
  showMoments?: boolean
}

export function RightRail({ T, videoId, cues, concepts, onSeek, onMint, onGenerate, suggestions,
  at, onPullTranscript, onAsk,
  hidden, engine, showMoments = true }: RightRailProps) {
  const mode = useRailMode()
  const [open, setOpen] = useRailOpen()
  const [tab, setTab] = useState('assistant')
  const [q, setQ] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [pulling, setPulling] = useState(false)
  const [busy, setBusy] = useState(false)
  // The question that hit the account wall, held so it can be asked again once there is one.
  const [signIn, setSignIn] = useState<{ question: string } | null>(null)
  const [slot, setSlot] = useState({ left: 0, width: 0 })
  const endRef = useRef<HTMLDivElement | null>(null)
  const slotRef = useRef<HTMLDivElement | null>(null)

  const grounded = Boolean(videoId) && (cues || []).length > 0
  // Only a lecture earns a column of its own; elsewhere there is no document to sit beside.
  const docked = Boolean(videoId) && mode === 'dock'

  useEffect(() => {
    const node = slotRef.current
    if (!node) return undefined
    const measure = () => {
      const r = node.getBoundingClientRect()
      const next = { left: Math.round(r.left), width: Math.round(r.width) }
      // Unguarded this would re-render on every measure, and the observer would fire forever.
      setSlot(prev => (prev.left === next.left && prev.width === next.width ? prev : next))
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(node)
    addEventListener('resize', measure)
    return () => { ro.disconnect(); removeEventListener('resize', measure) }
  }, [open, mode, docked])

  const index = useConceptIndex(open && (!grounded || tab === 'similar'))

  useEffect(() => {
    const show = () => { setOpen(true); setTab('assistant') }
    addEventListener(OPEN_EVENT, show)
    return () => removeEventListener(OPEN_EVENT, show)
  }, [])
  useEffect(() => {
    if (!open) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setTurns([]) }, [videoId])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [turns])

  useEffect(() => {
    if (!index) return
    setTurns(prev => prev.map(t => (t.loading ? { ...t, loading: false, nodes: rankConcepts(index, t.q) } : t)))
  }, [index])

  const ask = async (text?: string) => {
    const asked = (text ?? q).trim()
    if (!asked) return
    setQ('')
    if (grounded) {
      // The hits are jump links, not the answer — a question like "summarize this" shares no
      // words with the lecture, and treating that as "no match" is what made the assistant
      // look broken while the transcript sat right there.
      const hits = searchTranscript(cues, asked, 6)
      if (!onAsk) {
        setTurns(prev => [...prev, { q: asked, hits, empty: hits.length ? null : "nothing in the transcript matches those words — try the teacher's own vocabulary." }])
        return
      }
      const mark: object = {}
      setTurns(prev => [...prev, { q: asked, hits, thinking: true, mark }])
      const settle = (patch: Partial<Turn>) =>
        setTurns(prev => prev.map(t => (t.mark === mark ? { ...t, thinking: false, ...patch } : t)))
      try {
        const answer = await onAsk(asked)
        settle(answer ? { answer } : { empty: 'the model returned nothing — try again' })
      } catch (error) {
        const failure = error as { message?: string; needSignIn?: boolean; needTranscript?: boolean }
        if (failure?.needSignIn) setSignIn({ question: asked })
        settle({ empty: failure?.message || 'the model backend is offline — serve.py is not running',
                 needTranscript: Boolean(failure?.needTranscript),
                 needSignIn: Boolean(failure?.needSignIn) })
      }
      return
    }
    setTurns(prev => [...prev, index
      ? { q: asked, nodes: rankConcepts(index, asked) }
      : { q: asked, loading: true }])
  }

  // Asking searches what the teacher said; generating builds a widget for the question itself at
  // the current moment, which is the one thing transcript search cannot do when nothing matches.
  const generate = onGenerate ? (async (question: string) => {
    setBusy(true)
    try { await onGenerate(question) } finally { setBusy(false) }
  }) : undefined

  const mint = async (hit: Hit) => {
    setBusy(true)
    const fail = (note: string) => setTurns(prev => prev.map((t, i) => (i === prev.length - 1 ? { ...t, note } : t)))
    try {
      if (onMint) { await onMint({ text: hit.text, time: hit.time, ask: '' }); return }
      const r = await fetch(`${P}/api/widget`, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ video: videoId, time: hit.time, text: hit.text }),
      })
      const spec = r.ok ? (await r.json() as WidgetResponse) : null
      if (spec?.widget && spec.widget !== 'none') {
        // api-types leaves widget params loose; LiveWidget reads the widget-specific shapes.
        const timed = spec as unknown as TimedSpec
        setTurns(prev => prev.map((t, i) => (i === prev.length - 1 ? { ...t, spec: timed } : t)))
      } else fail(spec?.error || 'the model backend is offline — serve.py is not running')
    } catch { fail('the model backend is offline — serve.py is not running') }
    finally { setBusy(false) }
  }

  const veiled: CSSProperties | null = hidden ? { visibility: 'hidden', pointerEvents: 'none' } : null

  if (!open) {
    return (
      <button onClick={() => setOpen(true)} title="open the assistant" style={{
        position: 'fixed', right: 18, bottom: 18, zIndex: 8, background: T.acc, color: T.accText,
        border: 'none', borderRadius: 999, padding: '11px 18px', fontSize: 13, fontWeight: 700,
        cursor: 'pointer', boxShadow: '0 10px 30px rgba(0,0,0,.35)', ...veiled,
      }}>✦ assistant</button>
    )
  }

  const tabs: Tab[] = [
    { id: 'assistant', label: 'Assistant' },
    ...(showMoments ? [{ id: 'moments', label: 'Moments', badge: concepts?.length ?? 0 }] : []),
    { id: 'similar', label: 'Similar' },
  ]

  // The sheet is only for phones. Anything wider floats, and a docked column is reserved by the
  // page grid; a 72vh sheet at 1080×1920 buried the lecture for a panel with 400px of content.
  const frame: CSSProperties = mode === 'sheet'
    ? { position: 'fixed', left: 0, right: 0, bottom: 0, maxHeight: '70vh',
        borderTop: `1px solid ${T.line}`, borderRadius: '16px 16px 0 0', zIndex: 8,
        boxShadow: '0 -14px 40px rgba(0,0,0,.35)' }
    : docked
      ? { position: 'fixed', top: 12, bottom: 12, width: slot.width, left: slot.left,
          border: `1px solid ${T.line}`, borderRadius: 14, zIndex: 7 }
      : { position: 'fixed', right: 20, bottom: 20, width: 'min(400px, calc(100vw - 32px))',
          maxHeight: 'min(70vh, 620px)',
          border: `1px solid ${T.line}`, borderRadius: 16, zIndex: 8,
          boxShadow: '0 18px 50px rgba(0,0,0,.4)' }

  const panel = (
    <aside style={{ ...frame, ...veiled, background: T.panel, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={{ display: 'flex', alignItems: 'center' }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <Tabs T={T} tabs={tabs} value={tab} onChange={setTab} />
        </div>
        <button onClick={() => setOpen(false)} title="hide the panel" style={{
          background: 'none', border: 'none', color: T.faint, fontSize: 18, cursor: 'pointer', padding: '0 12px',
        }}>›</button>
      </div>

      {tab === 'assistant' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 14px',
          borderBottom: `1px solid ${T.line}`, flexShrink: 0 }}>
          <button onClick={() => setTurns([])} style={{ background: 'none', border: 'none', color: T.muted,
            fontSize: 12, cursor: 'pointer', padding: 0 }}>⊕ New chat</button>
          <span style={{ marginLeft: 'auto', fontFamily: mono, fontSize: 10.5, color: T.faint }}>
            {grounded ? 'grounded in this lecture' : 'library search'}
          </span>
        </div>
      )}

      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {tab === 'assistant' && (turns.length
          ? <Thread T={T} turns={turns} onSeek={onSeek} onMint={mint} onGenerate={generate}
              onSignIn={(question) => setSignIn({ question })} busy={busy} endRef={endRef} />
          : <Landing T={T} grounded={grounded} suggestions={suggestions} pulling={pulling}
              onPullTranscript={onPullTranscript ? async () => {
                setPulling(true)
                try { await onPullTranscript() } finally { setPulling(false) }
              } : null} busy={busy}
              onPick={(s) => ask(s)} />)}
        {tab === 'moments' && <Moments T={T} concepts={concepts} onSeek={onSeek} />}
        {tab === 'similar' && <Similar T={T} concepts={concepts} index={index} />}
      </div>

      {tab === 'assistant' && (
        <Composer T={T} value={q} onChange={setQ} onSubmit={ask} engine={engine} at={at}
          placeholder={grounded ? 'Ask anything about this lecture…' : 'Which lecture covers attention?'} />
      )}
      {signIn && (
        <SignInDialogTyped T={T} reason="Asking a lecture needs an account."
          onClose={() => setSignIn(null)}
          onIdentity={() => {
            // Google and the emailed link leave the page entirely, so only a password sign-in
            // gets here — and when it does, the question should not have to be typed again.
            const again = signIn.question
            setSignIn(null)
            if (again) void ask(again)
          }} />
      )}
    </aside>
  )

  // Pinned rather than sticky: a page no taller than the viewport leaves `sticky` no room to
  // travel and the panel scrolls its own tab bar off screen. The grid cell stays in flow to
  // reserve the column, and the panel is measured onto it.
  if (docked) return <div ref={slotRef} style={{ alignSelf: 'stretch' }}>{panel}</div>
  return (
    <>
      {mode === 'sheet' && !hidden && (
        <div onClick={() => setOpen(false)} role="presentation"
          style={{ position: 'fixed', inset: 0, zIndex: 7, background: 'rgba(0,0,0,.35)' }} />
      )}
      {panel}
    </>
  )
}
