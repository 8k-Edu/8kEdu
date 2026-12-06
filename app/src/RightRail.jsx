// @ts-check
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { CATALOG, LiveWidget, P, Stamp, go, mono, thumb, useNarrow, videoData } from './surface.jsx'
import { buildConceptIndex, searchTranscript, significantTokens } from './studyguide.js'
import { SignInDialog } from './SignInDialog.jsx'

/** @typedef {import('./surface.jsx').Theme} Theme */
/** @typedef {import('./refinement.js').WidgetSpec & { time: number }} RailConcept */
/** @typedef {import('./api-types').Identity} Identity */
/** @typedef {import('./api-types').WidgetResponse} WidgetResponse */
/** @typedef {import('./refinement.js').WidgetSpec} WidgetSpec */
/** @typedef {import('./studyguide.js').Cue} Cue */
/** @typedef {import('./studyguide.js').Exemplar} Exemplar */

/** @typedef {WidgetSpec & { time: number }} TimedSpec */

/**
 * A cross-video concept as buildConceptIndex returns it.
 * @typedef {object} ConceptNode
 * @property {string} slug
 * @property {string} name
 * @property {Exemplar[]} exemplars
 * @property {string[]} videoIds
 * @property {string[]} teachers
 * @property {(string|undefined)[]} widgets
 * @property {boolean} crossVideo
 */

/** @typedef {{ text: string, time: number, score?: number }} Hit */

/**
 * @typedef {object} Turn
 * @property {string} q
 * @property {string|null} [answer]
 * @property {string|null} [empty]
 * @property {boolean} [thinking]
 * @property {boolean} [loading]
 * @property {boolean} [needSignIn]
 * @property {boolean} [needTranscript]
 * @property {Hit[]} [hits]
 * @property {ConceptNode[]} [nodes]
 * @property {TimedSpec} [spec]
 * @property {string} [note]
 * @property {object} [mark]
 */

/**
 * @typedef {object} Tab
 * @property {string} id
 * @property {string} label
 * @property {number} [badge]
 */

/**
 * @typedef {object} SignInDialogProps
 * @property {Theme} T
 * @property {string} reason
 * @property {() => void} onClose
 * @property {(identity: Identity|null) => void} onIdentity
 */

/** @type {React.ComponentType<SignInDialogProps>} */
const SignInDialogTyped = SignInDialog

const OPEN_KEY = '8kedu-rail-open'
const OPEN_EVENT = '8kedu-assistant-open'
const TOGGLE_EVENT = '8kedu-rail-toggle'

export const openAssistant = () => dispatchEvent(new CustomEvent(OPEN_EVENT))

// The rail is a column, so the page around it has to know how wide to be — which means this
// state cannot live inside the rail alone.
/** @returns {[boolean, (next: boolean) => void]} */
export function useRailOpen() {
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_KEY) !== '0')
  useEffect(() => {
    /** @param {Event} e */
    const sync = (e) => setOpen(/** @type {CustomEvent<boolean>} */ (e).detail)
    addEventListener(TOGGLE_EVENT, sync)
    return () => removeEventListener(TOGGLE_EVENT, sync)
  }, [])
  /** @param {boolean} next */
  const set = (next) => {
    localStorage.setItem(OPEN_KEY, next ? '1' : '0')
    dispatchEvent(new CustomEvent(TOGGLE_EVENT, { detail: next }))
  }
  return [open, set]
}

/**
 * @param {ConceptNode[]} nodes
 * @param {string} query
 * @param {number} [limit]
 * @returns {ConceptNode[]}
 */
const rankConcepts = (nodes, query, limit = 6) => {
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

/**
 * @param {boolean} enabled
 * @returns {ConceptNode[] | null}
 */
const useConceptIndex = (enabled) => {
  const [index, setIndex] = useState(/** @type {ConceptNode[] | null} */ (null))
  const started = useRef(false)
  useEffect(() => {
    if (!enabled || started.current) return
    started.current = true
    Promise.all(CATALOG.map(async v => ({ ...v, ...(await videoData(v.id)) })))
      // api-types leaves widget params loose; studyguide reads the widget-specific shapes.
      .then(loaded => setIndex(buildConceptIndex(
        /** @type {import('./studyguide.js').Video[]} */ (/** @type {unknown} */ (loaded)))))
  }, [enabled])
  return index
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {Tab[]} props.tabs
 * @param {string} props.value
 * @param {(id: string) => void} props.onChange
 */
function Tabs({ T, tabs, value, onChange }) {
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {React.ReactNode} props.icon
 * @param {React.ReactNode} props.title
 * @param {React.ReactNode} props.children
 */
function Card({ T, icon, title, children }) {
  return (
    <div style={{ border: `1px solid ${T.line}`, borderRadius: 12, padding: 16, background: T.quote }}>
      <div style={{ fontSize: 17, color: T.acc, marginBottom: 8 }}>{icon}</div>
      <div style={{ fontSize: 14, fontWeight: 700, color: T.text, marginBottom: 6 }}>{title}</div>
      <div style={{ fontSize: 12.5, lineHeight: 1.6, color: T.muted }}>{children}</div>
    </div>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string[] | null} [props.items]
 * @param {(s: string) => void} props.onPick
 * @param {boolean} props.busy
 */
function Chips({ T, items, onPick, busy }) {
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {boolean} props.grounded
 * @param {string[] | null} [props.suggestions]
 * @param {(s: string) => void} props.onPick
 * @param {boolean} props.busy
 * @param {(() => void | Promise<void>) | null} [props.onPullTranscript]
 * @param {boolean} props.pulling
 */
function Landing({ T, grounded, suggestions, onPick, busy, onPullTranscript, pulling }) {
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {Hit} props.hit
 * @param {(t: number) => void} [props.onSeek]
 * @param {(hit: Hit) => void | Promise<void>} props.onMint
 * @param {boolean} props.busy
 */
function Answer({ T, hit, onSeek, onMint, busy }) {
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {ConceptNode} props.node
 */
function ConceptResult({ T, node }) {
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
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} props.text
 */
function AnswerText({ T, text }) {
  /** @type {({ list: true, items: string[] } | { list: false, text: string })[]} */
  const blocks = []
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {Turn[]} props.turns
 * @param {(t: number) => void} [props.onSeek]
 * @param {(hit: Hit) => void | Promise<void>} props.onMint
 * @param {(q: string) => void | Promise<void>} [props.onGenerate]
 * @param {(q: string) => void} [props.onSignIn]
 * @param {boolean} props.busy
 * @param {React.RefObject<HTMLDivElement|null>} props.endRef
 */
function Thread({ T, turns, onSeek, onMint, onGenerate, onSignIn, busy, endRef }) {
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

/** @param {number|null|undefined} t @returns {string} */
const formatAt = (t) => {
  const s = Math.max(0, Math.floor(t || 0))
  const m = Math.floor(s / 60)
  return `${m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} props.value
 * @param {(value: string) => void} props.onChange
 * @param {() => void} props.onSubmit
 * @param {string} props.placeholder
 * @param {string|null} [props.engine]
 * @param {number|null} [props.at]
 */
function Composer({ T, value, onChange, onSubmit, placeholder, engine, at }) {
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

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {RailConcept[] | null} [props.concepts]
 * @param {ConceptNode[] | null} props.index
 */
function Similar({ T, concepts, index }) {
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

/** @typedef {RailConcept & { mine?: boolean, by?: string }} Moment */

// Who made a moment comes from the server as `mine`/`by` — never a raw owner id, so a public
// timeline cannot be read as a list of the people on it. See _attribution in serve.py.
/** @type {{ id: 'all'|'mine'|'others', label: string }[]} */
const MOMENT_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'mine', label: 'Yours' },
  { id: 'others', label: 'Others' },
]

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {Moment[] | null} [props.concepts]
 * @param {(t: number) => void} [props.onSeek]
 */
function Moments({ T, concepts, onSeek }) {
  const [filter, setFilter] = useState(/** @type {'all'|'mine'|'others'} */ ('all'))
  const all = concepts || []
  const made = all.filter(c => c.user_made || c.by)
  /** @type {Record<'all'|'mine'|'others', number>} */
  const counts = {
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
          <Stamp T={T} t={c.time} onSeek={onSeek} />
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
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} [props.videoId]
 * @param {Cue[] | null} [props.cues]
 * @param {RailConcept[] | null} [props.concepts]
 * @param {(t: number) => void} [props.onSeek]
 * @param {(payload: { text: string, time: number, ask: string }) => void | Promise<unknown>} [props.onMint]
 * @param {(q: string) => void | Promise<unknown>} [props.onGenerate]
 * @param {string[]} [props.suggestions]
 * @param {number} [props.at]
 * @param {() => void | Promise<void>} [props.onPullTranscript]
 * @param {(q: string) => Promise<string>} [props.onAsk]
 * @param {boolean} [props.hidden]
 * @param {string | null} [props.engine]
 * @param {boolean} [props.showMoments]
 */
export function RightRail({ T, videoId, cues, concepts, onSeek, onMint, onGenerate, suggestions,
  at, onPullTranscript, onAsk,
  hidden, engine, showMoments = true }) {
  const narrow = useNarrow(1100)
  const [open, setOpen] = useRailOpen()
  const [tab, setTab] = useState('assistant')
  const [q, setQ] = useState('')
  const [turns, setTurns] = useState(/** @type {Turn[]} */ ([]))
  const [pulling, setPulling] = useState(false)
  const [busy, setBusy] = useState(false)
  // The question that hit the account wall, held so it can be asked again once there is one.
  const [signIn, setSignIn] = useState(/** @type {{ question: string } | null} */ (null))
  const [slot, setSlot] = useState({ left: 0, width: 0 })
  const endRef = useRef(/** @type {HTMLDivElement|null} */ (null))
  const slotRef = useRef(/** @type {HTMLDivElement|null} */ (null))

  const grounded = Boolean(videoId) && (cues || []).length > 0
  // Only a lecture earns a column of its own; elsewhere there is no document to sit beside.
  const docked = Boolean(videoId) && !narrow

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
  }, [open, narrow, docked])

  const index = useConceptIndex(open && (!grounded || tab === 'similar'))

  useEffect(() => {
    const show = () => { setOpen(true); setTab('assistant') }
    addEventListener(OPEN_EVENT, show)
    return () => removeEventListener(OPEN_EVENT, show)
  }, [])
  useEffect(() => { setTurns([]) }, [videoId])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [turns])

  useEffect(() => {
    if (!index) return
    setTurns(prev => prev.map(t => (t.loading ? { ...t, loading: false, nodes: rankConcepts(index, t.q) } : t)))
  }, [index])

  /** @param {string} [text] */
  const ask = async (text) => {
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
      /** @type {object} */
      const mark = {}
      setTurns(prev => [...prev, { q: asked, hits, thinking: true, mark }])
      /** @param {Partial<Turn>} patch */
      const settle = (patch) =>
        setTurns(prev => prev.map(t => (t.mark === mark ? { ...t, thinking: false, ...patch } : t)))
      try {
        const answer = await onAsk(asked)
        settle(answer ? { answer } : { empty: 'the model returned nothing — try again' })
      } catch (error) {
        const failure = /** @type {{ message?: string, needSignIn?: boolean, needTranscript?: boolean }} */ (error)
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
  const generate = onGenerate ? (async (/** @type {string} */ question) => {
    setBusy(true)
    try { await onGenerate(question) } finally { setBusy(false) }
  }) : undefined

  /** @param {Hit} hit */
  const mint = async (hit) => {
    setBusy(true)
    /** @param {string} note */
    const fail = (note) => setTurns(prev => prev.map((t, i) => (i === prev.length - 1 ? { ...t, note } : t)))
    try {
      if (onMint) { await onMint({ text: hit.text, time: hit.time, ask: '' }); return }
      const r = await fetch(`${P}/api/widget`, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ video: videoId, time: hit.time, text: hit.text }),
      })
      const spec = r.ok ? /** @type {WidgetResponse} */ (await r.json()) : null
      if (spec?.widget && spec.widget !== 'none') {
        const timed = /** @type {TimedSpec} */ (spec)
        setTurns(prev => prev.map((t, i) => (i === prev.length - 1 ? { ...t, spec: timed } : t)))
      } else fail(spec?.error || 'the model backend is offline — serve.py is not running')
    } catch { fail('the model backend is offline — serve.py is not running') }
    finally { setBusy(false) }
  }

  /** @type {React.CSSProperties | null} */
  const veiled = hidden ? { visibility: 'hidden', pointerEvents: 'none' } : null

  if (!open) {
    return (
      <button onClick={() => setOpen(true)} title="open the assistant" style={{
        position: 'fixed', right: 18, bottom: 18, zIndex: 8, background: T.acc, color: T.accText,
        border: 'none', borderRadius: 999, padding: '11px 18px', fontSize: 13, fontWeight: 700,
        cursor: 'pointer', boxShadow: '0 10px 30px rgba(0,0,0,.35)', ...veiled,
      }}>✦ assistant</button>
    )
  }

  /** @type {Tab[]} */
  const tabs = [
    { id: 'assistant', label: 'Assistant' },
    ...(showMoments ? [{ id: 'moments', label: 'Moments', badge: concepts?.length ?? 0 }] : []),
    { id: 'similar', label: 'Similar' },
  ]

  /** @type {React.CSSProperties} */
  const frame = narrow
    ? { position: 'fixed', left: 0, right: 0, bottom: 0, height: '72vh', borderTop: `1px solid ${T.line}`, zIndex: 8 }
    : docked
      ? { position: 'fixed', top: 12, bottom: 12, width: slot.width, left: slot.left,
          border: `1px solid ${T.line}`, borderRadius: 14, zIndex: 7 }
      : { position: 'fixed', right: 20, bottom: 20, width: 380, maxHeight: 'min(62vh, 560px)',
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
            if (again) ask(again)
          }} />
      )}
    </aside>
  )

  // Pinned rather than sticky: a page no taller than the viewport leaves `sticky` no room to
  // travel and the panel scrolls its own tab bar off screen. The grid cell stays in flow to
  // reserve the column, and the panel is measured onto it.
  return docked ? <div ref={slotRef} style={{ alignSelf: 'stretch' }}>{panel}</div> : panel
}
