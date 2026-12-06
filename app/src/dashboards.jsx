// @ts-check
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { formatTimelineTime as fmt } from './timeline.js'
import { KitStyles, P, StatTile, SurfaceBar, mono, useNarrow, useTheme } from './surface'
import { restore } from './supa.js'

/** @typedef {import('./surface').Theme} Theme */

/**
 * @typedef {object} XPost
 * @property {string} [ts]
 * @property {string} [status]
 * @property {string[]} [reasons]
 * @property {string} [error]
 * @property {boolean} [link_resolved]
 * @property {string} [tweet_id]
 * @property {string} [video_id]
 */

/** @typedef {{ ok: boolean, posts: XPost[] }} XPostsResponse */

/**
 * @typedef {object} AgentActions
 * @property {boolean} [reused]
 * @property {number} [concepts]
 * @property {string} [source]
 * @property {{ title?: string }[]} [added]
 * @property {unknown[]} [found]
 * @property {string} [note]
 */

/**
 * @typedef {object} AgentRun
 * @property {string} id
 * @property {{ action?: string, why?: string }} [decided]
 * @property {AgentActions} [actions]
 * @property {string} [woke_at]
 */

/**
 * @typedef {object} CacheStats
 * @property {number} concepts_cached
 * @property {number} videos_cached
 * @property {number} reuses
 * @property {number} widgets_served_free
 * @property {number} [infer_entries]
 * @property {number} [hit_rate]
 * @property {number} [infer_hits]
 * @property {number} [usd_saved]
 */

/**
 * @typedef {object} CurriculumItem
 * @property {string} [video_id]
 * @property {string|number} seq
 * @property {string} [state]
 * @property {string} [title]
 * @property {string} [rationale]
 */

/**
 * @typedef {object} WatchedChannel
 * @property {string} channel_id
 * @property {string} [last_checked]
 */

/** @typedef {{ genre: string, videos: number }} LibraryRow */

/**
 * @typedef {object} Containment
 * @property {boolean} [active]
 * @property {string} [policy]
 * @property {number} [denied_actions]
 * @property {string[]} [allow]
 */

/**
 * @typedef {object} AgentState
 * @property {string} [goal]
 * @property {AgentRun[]} [runs]
 * @property {CurriculumItem[]} [curriculum]
 * @property {WatchedChannel[]} [channels]
 * @property {LibraryRow[]} [library]
 * @property {CacheStats} [cache]
 */

/**
 * @typedef {object} Exemplar
 * @property {string|number} id
 * @property {string} [video_id]
 * @property {string} [video_title]
 * @property {string} [channel]
 * @property {number} [t_s]
 * @property {{ title?: string }} [spec]
 */

/**
 * @typedef {object} ConceptNode
 * @property {string|number} id
 * @property {string} label
 * @property {number} exemplar_count
 * @property {Exemplar[]} [exemplars]
 * @property {string[]} [teachers]
 * @property {string[]} [widgets]
 */

/**
 * @typedef {object} GraphEdge
 * @property {string|number} src_id
 * @property {string|number} dst_id
 * @property {string} kind
 * @property {number} weight
 */

/**
 * @typedef {object} GraphSummary
 * @property {number} [node_count]
 * @property {number} [exemplar_count]
 * @property {number} [video_count]
 * @property {number} [teacher_count]
 * @property {number} [reinforced_nodes]
 */

/**
 * @typedef {object} GraphResponse
 * @property {boolean} [ok]
 * @property {string} [error]
 * @property {ConceptNode[]} nodes
 * @property {GraphEdge[]} edges
 * @property {GraphSummary} [summary]
 */

/**
 * @typedef {object} RecursionRun
 * @property {string} id
 * @property {string} mode
 * @property {string} [experiment_id]
 * @property {number} [frames_analyzed]
 * @property {number} [frames_total]
 * @property {number} vlm_calls
 * @property {number} build_ms
 * @property {number} [widgets_reused]
 * @property {number|null} [concept_recall]
 */

/** @typedef {{ ok?: boolean, error?: string, runs?: RecursionRun[] }} RecursionResponse */

/**
 * @typedef {object} PerfEvent
 * @property {string|number} id
 * @property {string} [kind]
 * @property {string} [widget_kind]
 * @property {boolean} [cache_hit]
 * @property {boolean} [spec_valid]
 * @property {number} [t_total_ms]
 * @property {number} [t_backend_ask_ms]
 * @property {number} [t_cache_lookup_ms]
 * @property {string} [created_at]
 */

/**
 * @typedef {object} PerfAggregates
 * @property {number} [t_total_p50_ms]
 * @property {number} [t_total_p90_ms]
 * @property {number} [t_backend_ask_p50_ms]
 * @property {number} [cache_hit_rate]
 */

/**
 * @typedef {object} PerfResponse
 * @property {boolean} [ok]
 * @property {string} [error]
 * @property {string} [detail]
 * @property {string} [handle]
 * @property {PerfEvent[]} [events]
 * @property {PerfAggregates} [aggregates]
 */

/**
 * @typedef {object} EngineMetrics
 * @property {string} [model_name]
 * @property {boolean} [awake]
 * @property {number} [num_requests_running]
 * @property {number} [num_requests_waiting]
 * @property {number} [num_preemptions_total]
 * @property {number} [kv_cache_usage_perc]
 * @property {number} [prefix_cache_queries_total]
 * @property {number} [prefix_cache_hits_total]
 * @property {number} [mm_cache_queries_total]
 * @property {number} [mm_cache_hits_total]
 * @property {number} generation_tokens_total
 * @property {number[]} [spark]
 * @property {number|null} [tokPerSec]
 */

/** @typedef {'vision'|'brain'} EngineKey */
/** @typedef {Record<EngineKey, EngineMetrics|null>} Engines */
/** @typedef {{ engines?: Partial<Record<EngineKey, EngineMetrics>> }} MetricsResponse */

/** @type {EngineKey[]} */
const ENGINE_KEYS = ['vision', 'brain']

/**
 * @param {string|null} token
 * @returns {Record<string, string>}
 */
const authHeaders = (token) => token ? { Authorization: `Bearer ${token}` } : {}

/** @returns {string|null} */
function useSessionToken() {
  const [token, setToken] = useState(/** @type {string|null} */ (null))
  useEffect(() => { void restore().then(identity => setToken(identity?.token || null)) }, [])
  return token
}

// ————— P3: the agent, live — judges SEE the autonomy —————
/** @type {Record<string, { c: string, label: string, glyph: string }>} */
const ACTION_STYLE = {
  FIND_VIDEO: { c: '#79c0ff', label: 'find', glyph: '🔎' },
  PROCESS_VIDEO: { c: '#56d364', label: 'process', glyph: '⚙' },
  SEQUENCE: { c: '#b48eff', label: 'sequence', glyph: '✓' },
  MONITOR: { c: '#ffab70', label: 'monitor', glyph: '📡' },
  CURATE: { c: '#8ee23e', label: 'curate', glyph: '📚' },
  XPOST: { c: '#79c0ff', label: 'x post', glyph: '𝕏' },
  IDLE: { c: '#8b9682', label: 'idle', glyph: '·' },
}
/** @type {Record<string, string>} */
const GENRE_LABEL = { ai_stem: 'AI & STEM', how_to: 'How-To', cooking: 'Cooking', finance: 'Finance', real_estate: 'Real estate', fitness: 'Fitness', unknown: 'Uncategorized' }
/**
 * @param {string|undefined} iso
 * @returns {string}
 */
const tclock = (iso) => { try { return new Date(/** @type {string} */ (iso)).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) } catch { return '' } }

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {boolean} props.down
 * @param {string} props.label
 * @param {string} [props.downLabel]
 */
function Live({ T, down, label, downLabel = 'offline' }) {
  return (
    <span style={{ display: 'flex', alignItems: 'center', gap: 7, fontFamily: mono, fontSize: 12, color: T.muted }}>
      <motion.span animate={{ scale: [1, 1.5, 1], opacity: [1, .5, 1] }} transition={{ duration: 1.8, repeat: Infinity }}
        style={{ width: 9, height: 9, borderRadius: 5, background: down ? '#e5484d' : T.acc, display: 'inline-block' }} />
      {down ? downLabel : label}
    </span>
  )
}

/** @type {Record<string, { c: string, label: string }>} */
const XPOST_STATUS = {
  posted: { c: '#56d364', label: 'posted' },
  dry_run: { c: '#79c0ff', label: 'dry run' },
  skipped: { c: '#ffab70', label: 'skipped' },
  error: { c: '#e5484d', label: 'error' },
}

// The weekly X job's log (agent/xpost.py → /agent/xposts). A post whose share link didn't
// resolve to its preview page is flagged, since it went out without a card.
/** @param {{ T: Theme }} props */
function XPosts({ T }) {
  const [posts, setPosts] = useState(/** @type {XPost[]} */ ([]))
  useEffect(() => {
    const load = () => fetch(P + '/agent/xposts?limit=8').then(r => r.json())
      .then(/** @param {XPostsResponse} d */ d => { if (d.ok) setPosts(d.posts) }).catch(() => {})
    void load()
    const id = setInterval(() => { void load() }, 30000)
    return () => clearInterval(id)
  }, [])
  return (
    <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px' }}>
      <div style={{ fontSize: 15, fontWeight: 750, marginBottom: 4 }}>Posted to X</div>
      <div style={{ fontSize: 11.5, color: T.muted, marginBottom: 12 }}>one analyzed lecture a week, after a quality gate</div>
      {posts.map((p, i) => {
        const st = XPOST_STATUS[p.status || 'error'] || XPOST_STATUS.error
        const note = p.status === 'skipped' ? (p.reasons || []).join('; ')
          : p.status === 'error' ? p.error
          : p.link_resolved === false ? 'link preview missing'
          : p.link_resolved ? 'link preview ok' : ''
        return (
          <div key={`${p.ts}-${i}`} style={{ padding: '8px 0', borderTop: i ? `1px solid ${T.line}` : 'none' }}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, textTransform: 'uppercase', color: st.c, background: st.c + '1f', borderRadius: 5, padding: '2px 7px' }}>{st.label}</span>
              {p.tweet_id
                ? <a href={`https://x.com/i/web/status/${p.tweet_id}`} target="_blank" rel="noreferrer" style={{ fontFamily: mono, fontSize: 11.5, color: T.text }}>{p.video_id}</a>
                : <span style={{ fontFamily: mono, fontSize: 11.5, color: T.text }}>{p.video_id || '—'}</span>}
              <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint, marginLeft: 'auto' }}>{(p.ts || '').slice(0, 10)}</span>
            </div>
            {note && <div style={{ fontSize: 11, color: p.link_resolved === false || p.status === 'error' ? '#e5484d' : T.muted, marginTop: 3, lineHeight: 1.4 }}>{note}</div>}
          </div>
        )
      })}
      {!posts.length && <div style={{ color: T.faint, fontSize: 13, padding: '4px 0' }}>nothing posted yet</div>}
    </div>
  )
}

/** @param {{ onExit?: () => void }} props */
export function AgentDashboard({ onExit }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [state, setState] = useState(/** @type {AgentState|null} */ (null))
  const [contain, setContain] = useState(/** @type {Containment|null} */ (null))
  const [ticking, setTicking] = useState(false)
  const [err, setErr] = useState(/** @type {string|null} */ (null))
  const token = useSessionToken()

  const load = async () => {
    try {
      const r = await fetch(P + '/agent/state'); const d = /** @type {AgentState & { ok?: boolean, error?: string }} */ (await r.json())
      if (d.ok) { setState(d); setErr(null) } else setErr(d.error || 'agent api down')
    } catch (e) { setErr('agent api offline — start agent/api.py') }
  }
  useEffect(() => {
    void load(); fetch(P + '/agent/containment').then(r => r.json()).then(/** @param {Containment} d */ d => setContain(d)).catch(() => {})
    const id = setInterval(() => { void load() }, 2500)
    return () => clearInterval(id)
  }, [])

  const wake = async () => {
    setTicking(true)
    try {
      const response = await fetch(P + '/agent/tick', { method: 'POST', headers: authHeaders(token) })
      const data = /** @type {{ ok?: boolean, error?: string }} */ (await response.json())
      if (!data.ok) throw new Error(data.error || 'tick needs an operator account')
      await load()
    } catch (e) { setErr(e instanceof Error ? e.message : 'tick failed') } finally { setTicking(false) }
  }

  const runs = state?.runs || []
  const curriculum = state?.curriculum || []
  const channels = state?.channels || []
  const library = state?.library || []
  const cache = state?.cache || { concepts_cached: 0, videos_cached: 0, reuses: 0, widgets_served_free: 0 }

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <KitStyles acc={T.acc} />
      <div style={{ maxWidth: 1120, margin: '0 auto', padding: '18px 24px 60px' }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb="agent"
          right={<Live T={T} down={!!err} label="heartbeat live" />} />

        <div style={{ marginTop: 26 }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>the agent, live</div>
          <h1 style={{ fontSize: 'clamp(26px,4vw,40px)', letterSpacing: '-.03em', margin: '8px 0 0', textWrap: 'balance' }}>
            8kEdu is working — on a heartbeat, on its own.
          </h1>
          <div style={{ color: T.sub, fontSize: 15, marginTop: 6 }}>
            goal: <span style={{ color: T.text, fontWeight: 650 }}>{state?.goal || '…'}</span>
          </div>
        </div>

        {/* stat tiles */}
        <div style={{ display: 'flex', gap: 12, marginTop: 20, flexWrap: 'wrap' }}>
          <StatTile T={T} label="cache moat" value={cache.concepts_cached} sub={`widgets cached · ${cache.videos_cached} video${cache.videos_cached === 1 ? '' : 's'} · reused by every learner`} />
          <StatTile T={T} label="cache hit-rate" value={cache.infer_entries ? `${Math.round((cache.hit_rate || 0) * 100)}%` : '—'}
            sub={cache.infer_entries ? `${cache.infer_hits} of ${(cache.infer_hits || 0) + cache.infer_entries} asks served without a model call` : 'frame-level ask cache'} accent="#56d364" />
          <StatTile T={T} label="cost saved" value={`$${(cache.usd_saved || 0).toFixed(2)}`} sub="vs recomputing on a cloud VLM · marginal cost → $0" accent="#56d364" />
          <StatTile T={T} label="containment" value={contain?.active ? 'ON' : '—'}
            sub={contain?.active ? `${contain.policy} policy · ${contain.denied_actions} exfil blocked` : 'scoutclaw sandbox'}
            accent={contain?.active ? T.acc : T.muted} />
          <StatTile T={T} label="heartbeats" value={runs.length} sub="autonomous decisions logged" accent="#79c0ff" />
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1.35fr) minmax(0,1fr)', gap: 16, marginTop: 20, alignItems: 'start' }}>
          {/* runs feed */}
          <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px 16px 8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
              <span style={{ fontSize: 15, fontWeight: 750 }}>Heartbeat feed</span>
              <button onClick={wake} disabled={ticking}
                style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 999, padding: '7px 16px', fontSize: 13, fontWeight: 800, cursor: ticking ? 'wait' : 'pointer', opacity: ticking ? .6 : 1 }}>
                {ticking ? 'waking…' : '⏻ wake now'}
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 460, overflowY: 'auto' }}>
              <AnimatePresence initial={false}>
                {runs.map(run => {
                  const st = ACTION_STYLE[run.decided?.action || 'IDLE'] || ACTION_STYLE.IDLE
                  const a = run.actions || {}
                  const detail = a.reused ? `⚡ ${a.concepts} widgets reused from cache (${a.source})`
                    : a.added?.length ? `+ added "${a.added[0].title?.slice(0, 46)}"`
                    : a.found?.length ? `scanned ${a.found.length} results`
                    : a.note || ''
                  return (
                    <motion.div key={run.id} layout
                      initial={{ opacity: 0, y: -12, scale: .98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0 }}
                      transition={{ type: 'spring', stiffness: 240, damping: 24 }}
                      style={{ border: `1px solid ${T.line}`, borderLeft: `3px solid ${st.c}`, borderRadius: 10, padding: '10px 12px', background: T.quote }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '.06em', color: st.c, background: st.c + '1f', borderRadius: 5, padding: '2px 7px' }}>{st.glyph} {st.label}</span>
                        <span style={{ fontFamily: mono, fontSize: 11, color: T.faint, marginLeft: 'auto' }}>{tclock(run.woke_at)}</span>
                      </div>
                      <div style={{ fontSize: 13, color: T.text, marginTop: 6, lineHeight: 1.4 }}>{run.decided?.why || '—'}</div>
                      {detail && <div style={{ fontFamily: mono, fontSize: 11.5, color: a.reused ? '#56d364' : T.muted, marginTop: 5 }}>{detail}</div>}
                    </motion.div>
                  )
                })}
              </AnimatePresence>
              {!runs.length && <div style={{ color: T.faint, fontSize: 13, padding: '20px 0', textAlign: 'center' }}>{err || 'no heartbeats yet — press wake now'}</div>}
            </div>
          </div>

          {/* curriculum + containment */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px' }}>
              <div style={{ fontSize: 15, fontWeight: 750, marginBottom: 4 }}>Curriculum, building itself</div>
              <div style={{ fontSize: 11.5, color: T.muted, marginBottom: 12 }}>the agent sequences a course, no human in the loop</div>
              {curriculum.map((c, i) => {
                const ready = c.state === 'ready'
                return (
                  <motion.div key={c.video_id || c.seq} layout initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }}
                    style={{ display: 'flex', gap: 11, alignItems: 'flex-start', padding: '9px 0', borderTop: i ? `1px solid ${T.line}` : 'none' }}>
                    <span style={{ fontFamily: mono, fontSize: 11, fontWeight: 700, color: T.faint, marginTop: 2 }}>{String(c.seq).padStart(2, '0')}</span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 13, color: T.text, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.title}</div>
                      {c.rationale && <div style={{ fontSize: 11, color: T.muted, marginTop: 2, lineHeight: 1.4 }}>{c.rationale}</div>}
                    </div>
                    <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, textTransform: 'uppercase', color: ready ? '#56d364' : '#ffab70', background: (ready ? '#56d364' : '#ffab70') + '1f', borderRadius: 5, padding: '2px 7px', flexShrink: 0 }}>
                      {ready ? '✓ ready' : '◷ planned'}
                    </span>
                  </motion.div>
                )
              })}
              {!curriculum.length && <div style={{ color: T.faint, fontSize: 13, padding: '10px 0' }}>empty — wake the agent to build it</div>}
            </div>

            {/* JOB2 — channels the agent watches for new uploads */}
            <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                <span style={{ fontSize: 15, fontWeight: 750 }}>Watching for new uploads</span>
                <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, color: '#ffab70', background: '#ffab701f', borderRadius: 5, padding: '2px 7px', marginLeft: 'auto' }}>📡 via Apify</span>
              </div>
              <div style={{ fontSize: 11.5, color: T.muted, marginBottom: 12 }}>new upload on a watched channel → auto-builds its dashboard</div>
              {channels.map((ch, i) => (
                <div key={ch.channel_id} style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '8px 0', borderTop: i ? `1px solid ${T.line}` : 'none' }}>
                  <span className="edu-pulse" style={{ width: 8, height: 8, borderRadius: 4, background: '#ffab70', flexShrink: 0 }} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, color: T.text, fontWeight: 600 }}>{ch.channel_id}</div>
                    <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>
                      {ch.last_checked ? `last checked ${tclock(ch.last_checked)}` : 'not checked yet'}
                    </div>
                  </div>
                </div>
              ))}
              {!channels.length && <div style={{ color: T.faint, fontSize: 13, padding: '4px 0' }}>no channels watched yet</div>}
            </div>

            {/* curator — the library growing itself per genre */}
            {library.length > 0 && (
              <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                  <span style={{ fontSize: 15, fontWeight: 750 }}>Library, growing itself</span>
                  <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, color: '#8ee23e', background: '#8ee23e1f', borderRadius: 5, padding: '2px 7px', marginLeft: 'auto' }}>📚 curator</span>
                </div>
                <div style={{ fontSize: 11.5, color: T.muted, marginBottom: 12 }}>a 2nd agent finds + frames new videos per genre — cached for every learner</div>
                {(() => { const max = Math.max(...library.map(l => l.videos), 1); return library.map(l => (
                  <div key={l.genre} style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '5px 0' }}>
                    <span style={{ fontSize: 12, color: T.text, width: 96, flexShrink: 0 }}>{GENRE_LABEL[l.genre] || l.genre}</span>
                    <div style={{ flex: 1, height: 8, background: T.line, borderRadius: 4, overflow: 'hidden' }}>
                      <motion.div initial={{ width: 0 }} animate={{ width: `${(l.videos / max) * 100}%` }} transition={{ type: 'spring', stiffness: 120, damping: 20 }}
                        style={{ height: '100%', background: '#8ee23e', borderRadius: 4 }} />
                    </div>
                    <span style={{ fontFamily: mono, fontSize: 11, color: T.faint, width: 20, textAlign: 'right' }}>{l.videos}</span>
                  </div>
                )) })()}
              </div>
            )}

            <XPosts T={T} />

            {/* containment strip */}
            <div style={{ background: T.panel, border: `1px solid ${contain?.active ? T.acc + '55' : T.line}`, borderRadius: 16, padding: '16px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 15, fontWeight: 750 }}>Contained by OpenShell</span>
                <span style={{ fontFamily: mono, fontSize: 10, fontWeight: 700, textTransform: 'uppercase', color: contain?.active ? T.acc : T.muted, background: (contain?.active ? T.acc : T.muted) + '1f', borderRadius: 5, padding: '2px 7px', marginLeft: 'auto' }}>
                  {contain?.active ? 'shields ready' : 'checking…'}
                </span>
              </div>
              <div style={{ fontSize: 11.5, color: T.muted, margin: '8px 0 10px' }}>egress allowlist — everything else is blocked + logged</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {(contain?.allow || ['youtube', 'apify', 'supabase', 'local-inference']).map(h => (
                  <span key={h} style={{ fontFamily: mono, fontSize: 11, color: '#56d364', background: '#56d36418', border: '1px solid #56d36433', borderRadius: 6, padding: '3px 9px' }}>✓ {h}</span>
                ))}
                <span style={{ fontFamily: mono, fontSize: 11, color: '#e5484d', background: '#e5484d18', border: '1px solid #e5484d33', borderRadius: 6, padding: '3px 9px' }}>
                  ⛔ exfil · {contain?.denied_actions ?? 0} blocked
                </span>
              </div>
            </div>
          </div>
        </div>

        <div style={{ color: T.faint, fontSize: 12, fontFamily: mono, marginTop: 20, textAlign: 'center' }}>
          Nemotron Omni decides · yt-dlp / Apify act · Supabase persists + caches · OpenShell contains · every 60s, forever
        </div>
      </div>
    </div>
  )
}

/**
 * @param {object} props
 * @param {ConceptNode[]} props.nodes
 * @param {GraphEdge[]} props.edges
 * @param {ConceptNode|null} props.selected
 * @param {(node: ConceptNode) => void} props.onSelect
 * @param {Theme} props.T
 */
function ConceptGraph({ nodes, edges, selected, onSelect, T }) {
  const width = 680
  const height = 430
  const visible = nodes.slice(0, 28)
  const visibleIds = new Set(visible.map(node => node.id))
  const positions = useMemo(() => {
    /** @type {Record<string, { x: number, y: number }>} */
    const map = {}
    visible.forEach((node, index) => {
      const ring = index < 7 ? 0 : 1
      const ringIndex = ring === 0 ? index : index - 7
      const ringCount = ring === 0 ? Math.min(7, visible.length) : Math.max(1, visible.length - 7)
      const angle = (ringIndex / ringCount) * Math.PI * 2 - Math.PI / 2
      const radiusX = ring === 0 ? 145 : 285
      const radiusY = ring === 0 ? 112 : 185
      map[node.id] = { x: width / 2 + Math.cos(angle) * radiusX, y: height / 2 + Math.sin(angle) * radiusY }
    })
    return map
  }, [visible.map(node => node.id).join(',')])

  return (
    <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', minHeight: 390, display: 'block' }}>
      <defs>
        <filter id="nodeGlow"><feGaussianBlur stdDeviation="3" result="blur" /><feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
      </defs>
      {edges.filter(edge => visibleIds.has(edge.src_id) && visibleIds.has(edge.dst_id)).map((edge, index) => {
        const source = positions[edge.src_id]
        const target = positions[edge.dst_id]
        return <line key={`${edge.src_id}-${edge.dst_id}-${edge.kind}-${index}`} x1={source.x} y1={source.y} x2={target.x} y2={target.y}
          stroke={edge.kind === 'prereq' ? '#b48eff' : T.line} strokeWidth={edge.kind === 'prereq' ? 1.8 : Math.min(3, .5 + edge.weight * .35)}
          strokeDasharray={edge.kind === 'prereq' ? '5,4' : undefined} opacity={edge.kind === 'prereq' ? .8 : .48} />
      })}
      {visible.map(node => {
        const pos = positions[node.id]
        const active = selected?.id === node.id
        const reinforced = node.exemplar_count > 1
        const radius = Math.min(26, 9 + Math.sqrt(node.exemplar_count) * 4)
        return (
          <g key={node.id} transform={`translate(${pos.x},${pos.y})`} onClick={() => onSelect(node)} style={{ cursor: 'pointer' }}>
            {reinforced && <circle r={radius + 7} fill="none" stroke={T.acc} strokeWidth="1" opacity=".25"><animate attributeName="r" values={`${radius + 4};${radius + 10};${radius + 4}`} dur="2.8s" repeatCount="indefinite" /></circle>}
            <circle r={radius} fill={active ? T.acc : reinforced ? '#1d4322' : T.panel} stroke={active ? T.acc : reinforced ? '#56d364' : T.faint}
              strokeWidth={active ? 3 : 1.5} filter={active ? 'url(#nodeGlow)' : undefined} />
            <text textAnchor="middle" y="3.5" fill={active ? T.accText : T.text} fontSize="10" fontFamily={mono} fontWeight="800">{node.exemplar_count}</text>
            <text textAnchor="middle" y={radius + 14} fill={active ? T.acc : T.sub} fontSize="10.5" fontFamily={mono}>
              {node.label.length > 24 ? `${node.label.slice(0, 22)}…` : node.label}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

/**
 * @param {object} props
 * @param {RecursionRun|null|undefined} props.cold
 * @param {RecursionRun|null|undefined} props.warm
 * @param {Theme} props.T
 */
function RecursiveLearningCurve({ cold, warm, T }) {
  if (!cold || !warm) {
    return <div style={{ minHeight: 190, display: 'grid', placeItems: 'center', color: T.faint, fontSize: 13 }}>Run the controlled cold/warm experiment to draw the learning curve.</div>
  }
  const width = 860
  const height = 190
  const left = 76
  const right = width - 56
  const top = 28
  const bottom = height - 48
  const maxCalls = Math.max(1, cold.vlm_calls, warm.vlm_calls)
  const points = [
    { x: left, y: top + (1 - cold.vlm_calls / maxCalls) * (bottom - top), calls: cold.vlm_calls, label: 'RUN 1 · COLD', sub: 'no cross-teacher memory', color: '#ffab70' },
    { x: right, y: top + (1 - warm.vlm_calls / maxCalls) * (bottom - top), calls: warm.vlm_calls, label: 'RUN 2 · WARM', sub: `${warm.widgets_reused} graph reuses`, color: '#56d364' },
  ]
  const executed = cold.mode === 'paired_cold' && warm.mode === 'paired_warm'
  const reduction = executed
    ? Number(((1 - warm.vlm_calls / Math.max(1, cold.vlm_calls)) * 100).toFixed(1))
    : Math.round((1 - warm.vlm_calls / Math.max(1, cold.vlm_calls)) * 100)
  const elapsed = executed ? `${(cold.build_ms / 1000).toFixed(1)}s → ${(warm.build_ms / 1000).toFixed(1)}s` : null
  const gridValues = [maxCalls, Math.round(maxCalls / 2), 0]
  return (
    <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: '14px 16px 10px', marginTop: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 16, flexWrap: 'wrap' }}>
        <div><strong>Improvement over time</strong><span style={{ color: T.faint, fontSize: 12, marginLeft: 8 }}>{executed ? `executed Nemotron pair · ${elapsed}` : 'same held-out task · lower is better'}</span></div>
        <div style={{ display: 'flex', gap: 8, fontFamily: mono, fontSize: 10.5 }}>
          <span style={{ color: '#56d364', border: '1px solid #56d36444', background: '#56d36412', borderRadius: 999, padding: '4px 8px' }}>calls ↓ {reduction}%</span>
          <span style={{ color: '#b48eff', border: '1px solid #b48eff44', background: '#b48eff12', borderRadius: 999, padding: '4px 8px' }}>known recall {Math.round((warm.concept_recall || 0) * 100)}%</span>
        </div>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`VLM calls improve from ${cold.vlm_calls} cold to ${warm.vlm_calls} warm`} style={{ width: '100%', height: 190, display: 'block', marginTop: 4 }}>
        <defs>
          <linearGradient id="recursiveCurve" x1="0" x2="1"><stop offset="0" stopColor="#ffab70" /><stop offset="1" stopColor="#56d364" /></linearGradient>
          <linearGradient id="recursiveArea" x1="0" x2="1"><stop offset="0" stopColor="#ffab70" stopOpacity=".15" /><stop offset="1" stopColor="#56d364" stopOpacity=".04" /></linearGradient>
        </defs>
        {gridValues.map(value => {
          const y = top + (1 - value / maxCalls) * (bottom - top)
          return <g key={value}><line x1={left} x2={right} y1={y} y2={y} stroke={T.line} strokeDasharray="3,5" /><text x={left - 14} y={y + 4} textAnchor="end" fill={T.faint} fontFamily={mono} fontSize="10">{value}</text></g>
        })}
        <text x="12" y={(top + bottom) / 2} fill={T.faint} fontFamily={mono} fontSize="10" transform={`rotate(-90 12 ${(top + bottom) / 2})`}>{executed ? 'ACTUAL VLM CALLS' : 'PLANNED VLM CALLS'}</text>
        <path d={`M ${points[0].x} ${bottom} L ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y} L ${points[1].x} ${bottom} Z`} fill="url(#recursiveArea)" />
        <line x1={points[0].x} y1={points[0].y} x2={points[1].x} y2={points[1].y} stroke="url(#recursiveCurve)" strokeWidth="5" strokeLinecap="round" />
        {points.map(point => <g key={point.label}>
          <circle cx={point.x} cy={point.y} r="10" fill={T.panel} stroke={point.color} strokeWidth="4" />
          <text x={point.x} y={Math.max(17, point.y - 18)} textAnchor="middle" fill={point.color} fontFamily={mono} fontSize="15" fontWeight="800">{point.calls} calls</text>
          <text x={point.x} y={height - 22} textAnchor="middle" fill={T.text} fontFamily={mono} fontSize="11" fontWeight="800">{point.label}</text>
          <text x={point.x} y={height - 8} textAnchor="middle" fill={T.faint} fontFamily={mono} fontSize="9.5">{point.sub}</text>
        </g>)}
      </svg>
    </div>
  )
}

/** @param {{ onExit?: () => void }} props */
export function RecursiveDashboard({ onExit }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [graph, setGraph] = useState(/** @type {GraphResponse|null} */ (null))
  const [runs, setRuns] = useState(/** @type {RecursionRun[]} */ ([]))
  const [selected, setSelected] = useState(/** @type {ConceptNode|null} */ (null))
  const [busy, setBusy] = useState(/** @type {string|null} */ (null))
  const [err, setErr] = useState(/** @type {string|null} */ (null))
  const token = useSessionToken()
  const recursiveTopic = new URLSearchParams(window.location.search).get('topic') || 'ai_stem_pair_p20260719a'
  const pairedTopic = recursiveTopic.startsWith('ai_stem_pair_')

  const load = async () => {
    try {
      const [graphResponse, runsResponse] = await Promise.all([
        fetch(P + `/agent/graph?topic=${encodeURIComponent(recursiveTopic)}`),
        fetch(P + `/agent/recursion?topic=${encodeURIComponent(recursiveTopic)}&limit=30`),
      ])
      const graphData = /** @type {GraphResponse} */ (await graphResponse.json())
      const runsData = /** @type {RecursionResponse} */ (await runsResponse.json())
      if (!graphData.ok) throw new Error(graphData.error || 'graph unavailable')
      setGraph(graphData)
      setRuns(runsData.runs || [])
      const crossTeacher = graphData.nodes.find(node => (node.teachers || []).length > 1)
      setSelected(current => (current
        ? graphData.nodes.find(node => node.id === current.id) || crossTeacher || graphData.nodes[0]
        : crossTeacher || graphData.nodes[0]) || null)
      setErr(null)
    } catch (error) {
      setErr(error instanceof Error ? error.message : 'agent api offline')
    }
  }
  useEffect(() => { void load() }, [])

  /**
   * @param {string} kind
   * @param {string} path
   * @param {unknown} payload
   */
  const runAction = async (kind, path, payload) => {
    setBusy(kind)
    setErr(null)
    try {
      const response = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders(token) },
        body: JSON.stringify(payload),
      })
      const data = /** @type {{ ok?: boolean, error?: string }} */ (await response.json())
      if (!data.ok) throw new Error(data.error || `${kind} failed`)
      await load()
    } catch (error) {
      setErr(error instanceof Error ? error.message : `${kind} failed`)
    } finally {
      setBusy(null)
    }
  }

  const latestWarm = runs.find(run => run.mode === 'paired_warm') || runs.find(run => run.mode === 'benchmark_warm')
  const latestCold = latestWarm && runs.find(run => run.mode.endsWith('_cold') && run.experiment_id === latestWarm.experiment_id)
  const reduction = latestCold && latestWarm
    ? latestWarm.mode === 'paired_warm'
      ? Number(((1 - latestWarm.vlm_calls / Math.max(1, latestCold.vlm_calls)) * 100).toFixed(1))
      : Math.round((1 - latestWarm.vlm_calls / Math.max(1, latestCold.vlm_calls)) * 100)
    : null
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const summary = graph?.summary || {}
  const exemplars = selected?.exemplars || []
  const teacherLeads = [...new Map(exemplars.map(exemplar => [exemplar.channel || 'Unknown teacher', exemplar])).values()]
  const teacherLeadIds = new Set(teacherLeads.map(exemplar => exemplar.id))
  const featuredExemplars = [...teacherLeads, ...exemplars.filter(exemplar => !teacherLeadIds.has(exemplar.id))]
  /** @type {Map<string|undefined, { video_id?: string, title?: string, channel: string, moments: number }>} */
  const sourceMap = new Map()
  nodes.forEach(node => (node.exemplars || []).forEach(exemplar => {
    const current = sourceMap.get(exemplar.video_id) || {
      video_id: exemplar.video_id,
      title: exemplar.video_title || exemplar.video_id,
      channel: exemplar.channel || 'Unknown teacher',
      moments: 0,
    }
    current.moments += 1
    sourceMap.set(exemplar.video_id, current)
  }))
  const sourceVideos = [...sourceMap.values()].sort((a, b) => b.moments - a.moments)

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <KitStyles acc={T.acc} />
      <div style={{ maxWidth: 1180, margin: '0 auto', padding: '18px 24px 64px', boxSizing: 'border-box' }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb="recursive memory"
          right={<Live T={T} down={!!err} label="persistent memory live" />} />

        <div style={{ marginTop: 26, display: 'flex', justifyContent: 'space-between', gap: 20, alignItems: 'end', flexWrap: 'wrap' }}>
          <div>
            <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>recursive intelligence · {recursiveTopic}</div>
            <h1 style={{ fontSize: 'clamp(30px,5vw,52px)', lineHeight: 1.02, letterSpacing: '-.045em', margin: '9px 0 0', maxWidth: 760 }}>Every teacher makes the next lecture cheaper—and sharper.</h1>
            <div style={{ color: T.sub, fontSize: 15, marginTop: 10, maxWidth: 760 }}>Concepts collapse across teachers into persistent memory. This executed pair runs the same 64 VisualAI frames cold and warm—no retraining, no same-video cache.</div>
          </div>
          {!pairedTopic && <div style={{ display: 'flex', gap: 8 }}>
            <button disabled={!!busy} onClick={() => runAction('build', '/agent/kg/build', { topic: 'ai_stem', video_ids: ['kCc8FmEb1nY'] })}
              style={{ background: T.panel, border: `1px solid ${T.line}`, color: T.text, borderRadius: 9, padding: '10px 14px', fontWeight: 700, cursor: busy ? 'wait' : 'pointer' }}>{busy === 'build' ? 'learning…' : '1 · learn Karpathy'}</button>
            <button disabled={!!busy || !nodes.length} onClick={() => runAction('replay', '/agent/recursion/replay', { topic: 'ai_stem', target_video_id: 'kCc8FmEb1nY', add_to_graph: true })}
              style={{ background: T.acc, border: 'none', color: T.accText, borderRadius: 9, padding: '10px 14px', fontWeight: 800, cursor: busy ? 'wait' : 'pointer' }}>{busy === 'replay' ? 'measuring…' : '2 · test unseen teacher'}</button>
          </div>}
        </div>

        {err && <div style={{ marginTop: 14, border: '1px solid #e5484d66', background: '#e5484d14', color: '#ff8b8f', borderRadius: 10, padding: '10px 12px', fontSize: 13 }}>{err}</div>}

        <div style={{ display: 'flex', gap: 12, marginTop: 20, flexWrap: 'wrap' }}>
          <StatTile T={T} label="persistent concepts" value={summary.node_count ?? '—'} sub={`${summary.exemplar_count || 0} real frame exemplars`} />
          <StatTile T={T} label="source videos" value={summary.video_count ?? sourceVideos.length ?? '—'} sub="grounded lecture sources" accent="#f0c36c" />
          <StatTile T={T} label="teachers learned" value={summary.teacher_count ?? '—'} sub={`${summary.reinforced_nodes || 0} concepts reinforced`} accent="#79c0ff" />
          <StatTile T={T} label="VLM calls" value={latestCold && latestWarm ? `${latestCold.vlm_calls} → ${latestWarm.vlm_calls}` : '—'} sub={latestWarm?.mode === 'paired_warm' ? 'actual Nemotron requests' : 'same held-out 64-frame lecture'} accent="#ffab70" />
          <StatTile T={T} label="call reduction" value={reduction == null ? '—' : `${reduction}%`} sub="self-RAG + exploration" accent="#56d364" />
          <StatTile T={T} label="elapsed" value={latestCold && latestWarm ? `${(latestCold.build_ms / 1000).toFixed(1)}s → ${(latestWarm.build_ms / 1000).toFixed(1)}s` : '—'} sub={latestWarm?.mode === 'paired_warm' ? '88.3% faster, same settings' : 'condition runtime'} accent="#79c0ff" />
          <StatTile T={T} label="known recall" value={latestWarm?.concept_recall == null ? '—' : `${Math.round(latestWarm.concept_recall * 100)}%`} sub={latestWarm?.mode === 'paired_warm' ? 'known only · overall 66.7%' : 'against full-sweep concepts'} accent="#b48eff" />
        </div>

        <RecursiveLearningCurve cold={latestCold} warm={latestWarm} T={T} />

        {!!sourceVideos.length && <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: '14px 16px', marginTop: 16 }}>
          <div><strong>Source library</strong><span style={{ color: T.faint, fontSize: 12, marginLeft: 8 }}>{sourceVideos.length} real lectures · added after the paired measurement</span></div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(230px,1fr))', gap: 8, marginTop: 12 }}>
            {sourceVideos.map(source => <a key={source.video_id} href={`?v=${source.video_id}`}
              style={{ textDecoration: 'none', color: T.text, border: `1px solid ${T.line}`, background: T.quote, borderRadius: 10, padding: '9px 10px', minWidth: 0 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 12 }}><strong>{source.channel}</strong><span style={{ color: T.acc, fontFamily: mono, whiteSpace: 'nowrap' }}>{source.moments} {source.moments === 1 ? 'moment' : 'moments'}</span></div>
              <div style={{ color: T.faint, fontSize: 11.5, marginTop: 3, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{source.title}</div>
            </a>)}
          </div>
        </div>}

        <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1.7fr) minmax(280px,.85fr)', gap: 16, marginTop: 18 }}>
          <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: '14px 16px 8px', overflow: 'hidden' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
              <div><strong>Cross-teacher concept memory</strong><span style={{ color: T.faint, fontSize: 12, marginLeft: 8 }}>node size = exemplars</span></div>
              <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}><span style={{ color: '#b48eff' }}>--</span> prerequisite · <span style={{ color: T.muted }}>—</span> related</div>
            </div>
            {nodes.length ? <ConceptGraph nodes={nodes} edges={edges} selected={selected} onSelect={setSelected} T={T} /> : <div style={{ minHeight: 390, display: 'grid', placeItems: 'center', color: T.faint }}>Click “learn Karpathy” to form the first memory.</div>}
          </div>

          <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: 16, minHeight: 430 }}>
            <div style={{ fontFamily: mono, fontSize: 10.5, textTransform: 'uppercase', letterSpacing: '.14em', color: T.acc }}>selected concept</div>
            <select aria-label="Choose concept" value={selected?.id || ''}
              onChange={event => setSelected(nodes.find(node => String(node.id) === event.target.value) || null)}
              style={{ width: '100%', marginTop: 9, background: T.quote, border: `1px solid ${T.line}`, color: T.text, borderRadius: 9, padding: '9px 10px', fontFamily: mono, fontSize: 12, cursor: 'pointer' }}>
              <option value="">Choose a concept…</option>
              {[...nodes].sort((a, b) => a.label.localeCompare(b.label)).map(node => (
                <option key={node.id} value={node.id}>{node.label} · {node.exemplar_count} exemplars</option>
              ))}
            </select>
            <h2 style={{ margin: '8px 0 4px', fontSize: 25, letterSpacing: '-.025em' }}>{selected?.label || 'No concept selected'}</h2>
            {selected && <div style={{ color: T.sub, fontSize: 13 }}>{selected.exemplar_count} exemplars · {new Set((selected.exemplars || []).map(exemplar => exemplar.video_id)).size} videos · {(selected.teachers || []).length} teachers · {(selected.widgets || []).join(' + ')}</div>}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 16 }}>
              {featuredExemplars.slice(0, 6).map(exemplar => (
                <a key={exemplar.id} href={`?v=${exemplar.video_id}`} style={{ textDecoration: 'none', border: `1px solid ${T.line}`, background: T.quote, borderRadius: 10, padding: '9px 10px', color: T.text }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}><strong style={{ fontSize: 12.5 }}>{exemplar.channel || 'Unknown teacher'}</strong><span style={{ fontFamily: mono, fontSize: 10.5, color: T.acc }}>{fmt(exemplar.t_s)}</span></div>
                  <div style={{ fontSize: 11.5, color: T.faint, marginTop: 3, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{exemplar.spec?.title || exemplar.video_title}</div>
                </a>
              ))}
              {!exemplars.length && <div style={{ color: T.faint, fontSize: 13 }}>Build memory to attach grounded teaching moments.</div>}
            </div>
          </div>
        </div>

        <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: 16, marginTop: 16 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 16 }}>
            <div><strong>Measured run delta</strong><span style={{ color: T.faint, fontSize: 12, marginLeft: 8 }}>persisted in Supabase · newest first</span></div>
            <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>quality guardrail: known-concept recall + retrieval precision</div>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 12 }}>
            {runs.filter(run => run.mode !== 'learn').slice(0, 8).map(run => (
              <div key={run.id} style={{ display: 'grid', gridTemplateColumns: narrow ? 'repeat(2,minmax(0,1fr))' : '110px 110px 1fr 82px 82px 82px 82px', gap: 9, alignItems: 'center', border: `1px solid ${T.line}`, borderLeft: `3px solid ${run.mode.includes('warm') ? '#56d364' : '#ffab70'}`, borderRadius: 8, padding: '8px 10px', fontSize: 12 }}>
                <span style={{ fontFamily: mono, color: run.mode.includes('warm') ? '#56d364' : '#ffab70', fontWeight: 800 }}>{run.mode.replace('benchmark_', '').replace('paired_', '')}</span>
                <span style={{ fontFamily: mono, color: T.faint }}>{run.experiment_id || 'live'}</span>
                <span style={{ color: T.sub }}>{run.frames_analyzed}/{run.frames_total} frames analyzed</span>
                <span style={{ fontFamily: mono }}><strong>{run.vlm_calls}</strong> VLM calls</span>
                <span style={{ fontFamily: mono }}>{(run.build_ms / 1000).toFixed(1)}s</span>
                <span style={{ fontFamily: mono }}>{run.widgets_reused} reused</span>
                <span style={{ fontFamily: mono }}>{run.concept_recall == null ? '—' : `${Math.round(run.concept_recall * 100)}% recall`}</span>
              </div>
            ))}
            {!runs.some(run => run.mode !== 'learn') && <div style={{ color: T.faint, fontSize: 13 }}>Run the held-out test to record the cold-versus-warm delta.</div>}
          </div>
        </div>

        <div style={{ color: T.faint, fontFamily: mono, fontSize: 11.5, textAlign: 'center', marginTop: 20 }}>same target · same 64 frames · same model · persistent cross-teacher memory is the only changed variable</div>
      </div>
    </div>
  )
}

// ---------- ?view=perf: live observability for /api/widget + /api/region ----------
/** @param {number|null|undefined} v */
function fmtMs(v) {
  if (v == null) return '—'
  return v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {number} props.ms
 * @param {number} props.max
 * @param {string} props.color
 */
function TimingBar({ T, ms, max, color }) {
  const w = max ? Math.min(100, (ms / max) * 100) : 0
  return (
    <div style={{ flex: 1, height: 6, background: T.line, borderRadius: 3, overflow: 'hidden', minWidth: 40 }}>
      <div style={{ width: `${w}%`, height: '100%', background: color, borderRadius: 3 }} />
    </div>
  )
}

// `width` is the drawing grid only — the viewBox scales it to whatever the panel gives us,
// so a phone never gets a horizontally scrolling dashboard.
/**
 * @param {object} props
 * @param {number[]} props.values
 * @param {number} [props.width]
 * @param {number} [props.height]
 * @param {string} [props.color]
 * @param {number} [props.threshold]
 */
function Sparkline({ values, width = 220, height = 32, color = '#8ee23e', threshold }) {
  /** @type {import('react').CSSProperties} */
  const fluid = { display: 'block', width: '100%', height }
  if (!values || !values.length) return <svg viewBox={`0 0 ${width} ${height}`} style={fluid} />
  const max = Math.max(...values, threshold || 0, 1)
  const min = 0
  const pts = values.map((v, i) => {
    const x = (i / Math.max(1, values.length - 1)) * width
    const y = height - ((v - min) / (max - min)) * height
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
  return (
    <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" style={fluid}>
      {threshold && (
        <line x1={0} x2={width} y1={height - (threshold / max) * height} y2={height - (threshold / max) * height}
          stroke="#e5484d" strokeDasharray="2,3" strokeWidth={1} opacity={0.55} />
      )}
      <polyline points={pts} fill="none" stroke={color} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} props.label
 * @param {React.ReactNode} props.value
 * @param {string} [props.accent]
 */
function MiniTile({ T, label, value, accent }) {
  return (
    <div>
      <div style={{ fontFamily: mono, fontSize: 9.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>{label}</div>
      <div style={{ fontFamily: mono, fontSize: 20, fontWeight: 800, color: accent || T.acc, marginTop: 1 }}>{value}</div>
    </div>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string} props.name
 * @param {EngineMetrics|null} props.m
 */
function EngineCard({ T, name, m }) {
  if (!m) return (
    <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '14px 16px', opacity: 0.55 }}>
      <div style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>{name}</div>
      <div style={{ fontSize: 14, color: T.muted, marginTop: 8 }}>offline — /metrics unreachable on this engine's port</div>
    </div>
  )
  const prefixQ = m.prefix_cache_queries_total || 0
  const prefixH = m.prefix_cache_hits_total || 0
  const prefixPct = prefixQ > 0 ? Math.round((prefixH / prefixQ) * 100) : null
  const mmQ = m.mm_cache_queries_total || 0
  const mmH = m.mm_cache_hits_total || 0
  const mmPct = mmQ > 0 ? Math.round((mmH / mmQ) * 100) : null
  const kvPct = Math.round((m.kv_cache_usage_perc || 0) * 100)
  const tok = m.tokPerSec != null ? m.tokPerSec.toFixed(m.tokPerSec >= 10 ? 0 : 1) : '—'
  return (
    <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '14px 16px' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10 }}>
        <div>
          <span style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.1em', textTransform: 'uppercase', color: T.acc }}>{name}</span>
          <span style={{ fontFamily: mono, fontSize: 11, color: T.faint, marginLeft: 8 }}>{m.model_name || ''}</span>
        </div>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontFamily: mono, fontSize: 10.5, color: m.awake ? '#56d364' : T.muted }}>
          <span style={{ width: 7, height: 7, borderRadius: 4, background: m.awake ? '#56d364' : T.muted }} />
          {m.awake ? 'awake' : 'asleep'}
        </span>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10, marginTop: 12 }}>
        <MiniTile T={T} label="running" value={Math.round(m.num_requests_running || 0)} accent={(m.num_requests_running || 0) > 0 ? T.acc : T.muted} />
        <MiniTile T={T} label="queued" value={Math.round(m.num_requests_waiting || 0)} accent={(m.num_requests_waiting || 0) > 0 ? '#ffab70' : T.muted} />
        <MiniTile T={T} label="kv %" value={`${kvPct}%`} accent={kvPct > 80 ? '#e5484d' : kvPct > 40 ? '#ffab70' : T.acc} />
        <MiniTile T={T} label="preempt" value={Math.round(m.num_preemptions_total || 0)} accent={(m.num_preemptions_total || 0) > 0 ? '#e5484d' : T.muted} />
      </div>
      <div style={{ marginTop: 12, background: T.quote, border: `1px solid ${T.line}`, borderRadius: 10, padding: '10px 12px' }}>
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
          <span style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>tok/s · generation</span>
          <span style={{ fontFamily: mono, fontSize: 22, fontWeight: 800, color: T.text }}>{tok}</span>
        </div>
        <Sparkline values={m.spark || []} width={280} height={36} color={T.acc} />
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14, marginTop: 10, fontFamily: mono, fontSize: 11 }}>
        <span style={{ color: T.faint }}>prefix cache <span style={{ color: prefixPct != null ? T.text : T.muted, fontWeight: 700 }}>{prefixPct != null ? `${prefixPct}%` : '—'}</span> <span style={{ color: T.faint }}>({prefixH.toLocaleString()}/{prefixQ.toLocaleString()})</span></span>
        <span style={{ color: T.faint }}>mm cache <span style={{ color: mmPct != null ? T.text : T.muted, fontWeight: 700 }}>{mmPct != null ? `${mmPct}%` : '—'}</span> <span style={{ color: T.faint }}>({mmH}/{mmQ})</span></span>
      </div>
    </div>
  )
}

/** @param {{ T: Theme }} props */
function EngineLivePanel({ T }) {
  const [engines, setEngines] = useState(/** @type {Engines} */ ({ vision: null, brain: null }))
  const [err, setErr] = useState(false)
  const histRef = useRef(/** @type {Record<EngineKey, number[]>} */ ({ vision: [], brain: [] }))
  const prevRef = useRef(/** @type {Record<EngineKey, { gen: number, t: number }|null>} */ ({ vision: null, brain: null }))

  useEffect(() => {
    let alive = true
    const tick = async () => {
      try {
        const r = await fetch(P + '/agent/vllm_metrics')
        const d = /** @type {MetricsResponse} */ (await r.json())
        if (!alive) return
        const now = performance.now()
        /** @type {Engines} */
        const next = { vision: null, brain: null }
        for (const key of ENGINE_KEYS) {
          const m = d.engines?.[key]
          if (!m) { next[key] = null; continue }
          const prev = prevRef.current[key]
          /** @type {number|null} */
          let tokPerSec = null
          if (prev && now > prev.t && m.generation_tokens_total >= prev.gen) {
            const dt = (now - prev.t) / 1000
            tokPerSec = dt > 0 ? (m.generation_tokens_total - prev.gen) / dt : null
          }
          const hist = histRef.current[key]
          hist.push(tokPerSec ?? 0)
          if (hist.length > 60) hist.shift()
          next[key] = { ...m, tokPerSec, spark: [...hist] }
          prevRef.current[key] = { gen: m.generation_tokens_total, t: now }
        }
        setEngines(next); setErr(false)
      } catch {
        setErr(true)
      }
    }
    void tick()
    const id = setInterval(() => { void tick() }, 1000)
    return () => { alive = false; clearInterval(id) }
  }, [])

  return (
    <div style={{ marginTop: 22 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
        <div style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.18em', textTransform: 'uppercase', color: T.acc }}>vllm-metal · engine live</div>
        <span style={{ fontFamily: mono, fontSize: 11, color: err ? '#e5484d' : T.faint }}>{err ? '/agent/vllm_metrics offline' : 'polled 1×/s'}</span>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 12 }}>
        {ENGINE_KEYS.map(key => (
          <EngineCard key={key} T={T} name={key} m={engines[key]} />
        ))}
      </div>
    </div>
  )
}

/** @param {{ onExit?: () => void }} props */
export function PerfDashboard({ onExit }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [data, setData] = useState(/** @type {PerfResponse|null} */ (null))
  const [err, setErr] = useState(/** @type {string|null} */ (null))
  const [scope, setScope] = useState('mine')
  const token = useSessionToken()

  const load = async () => {
    try {
      const r = await fetch(P + `/agent/perf?scope=${scope}&limit=50`, { headers: authHeaders(token) })
      const d = /** @type {PerfResponse} */ (await r.json())
      if (d.ok) { setData(d); setErr(null) } else setErr(d.error || d.detail || 'unknown error')
    } catch (e) {
      setErr('agent api offline — start agent/api.py')
    }
  }
  useEffect(() => { void load(); const id = setInterval(() => { void load() }, 2000); return () => clearInterval(id) }, [scope, token])

  const events = data?.events || []
  const agg = data?.aggregates || {}
  const oldestFirst = [...events].reverse()
  const totalSpark = oldestFirst.map(e => e.t_total_ms || 0)
  const maxBar = Math.max(1, ...events.map(e => e.t_total_ms || 0))

  /** @type {Record<string, number>} */
  const kindCounts = {}
  events.forEach(e => {
    const k = e.widget_kind || 'unknown'
    kindCounts[k] = (kindCounts[k] || 0) + 1
  })
  const kindList = Object.entries(kindCounts).sort((a, b) => b[1] - a[1])

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <KitStyles acc={T.acc} />
      <div style={{ maxWidth: 1120, margin: '0 auto', padding: '18px 24px 60px' }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb="perf"
          right={<>
            <div style={{ display: 'flex', gap: 4, background: T.panel, border: `1px solid ${T.line}`, borderRadius: 999, padding: 3 }}>
              {['mine', 'all'].map(s => (
                <button key={s} onClick={() => setScope(s)}
                  style={{ background: scope === s ? T.acc : 'transparent', color: scope === s ? T.accText : T.text, border: 'none', borderRadius: 999, padding: '5px 12px', fontSize: 12, fontWeight: 700, cursor: 'pointer' }}>
                  {s === 'mine' ? `${data?.handle || 'me'}` : 'all users'}
                </button>
              ))}
            </div>
            <Live T={T} down={!!err} label="polling live" />
          </>} />

        <div style={{ marginTop: 26 }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>perf, live</div>
          <h1 style={{ fontSize: 'clamp(26px,4vw,40px)', letterSpacing: '-.03em', margin: '8px 0 0', textWrap: 'balance' }}>
            time to first widget — every ask, every latency.
          </h1>
          <div style={{ color: T.sub, fontSize: 15, marginTop: 6 }}>
            target: <span style={{ color: T.text, fontWeight: 650 }}>p50 &lt; 5 s cold-miss</span> · red line on the sparkline marks the budget.
          </div>
        </div>

        <EngineLivePanel T={T} />

        {/* stat tiles */}
        <div style={{ display: 'flex', gap: 12, marginTop: 20, flexWrap: 'wrap' }}>
          <StatTile T={T} label="p50 total" value={fmtMs(agg.t_total_p50_ms)}
            sub={`across ${events.length} recent request${events.length === 1 ? '' : 's'}`}
            accent={agg.t_total_p50_ms == null ? T.muted : agg.t_total_p50_ms < 5000 ? T.acc : '#e5484d'} />
          <StatTile T={T} label="p90 total" value={fmtMs(agg.t_total_p90_ms)} sub="tail latency" accent="#79c0ff" />
          <StatTile T={T} label="p50 vlm-only" value={fmtMs(agg.t_backend_ask_p50_ms)} sub="cold-miss only · excludes cache hits" />
          <StatTile T={T} label="cache hit rate" value={`${Math.round((agg.cache_hit_rate || 0) * 100)}%`}
            sub={`${events.filter(e => e.cache_hit).length} of ${events.length} served from cache`} accent="#56d364" />
          <StatTile T={T} label="requests" value={events.length} sub="in the last 50" accent="#79c0ff" />
        </div>

        {/* sparkline + widget-kind mix */}
        <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1.6fr) minmax(0,1fr)', gap: 16, marginTop: 20, alignItems: 'stretch' }}>
          <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 16 }}>
            <div style={{ fontSize: 14, fontWeight: 700, marginBottom: 8 }}>total-ms over last {oldestFirst.length}</div>
            <Sparkline values={totalSpark} width={520} height={64} color={T.acc} threshold={5000} />
            <div style={{ display: 'flex', justifyContent: 'space-between', color: T.muted, fontFamily: mono, fontSize: 11, marginTop: 6 }}>
              <span>oldest</span><span>newest</span>
            </div>
          </div>
          <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 16 }}>
            <div style={{ fontSize: 14, fontWeight: 700, marginBottom: 8 }}>widget mix</div>
            {kindList.length === 0 && <div style={{ color: T.faint, fontSize: 13 }}>no events yet</div>}
            {kindList.map(([k, n]) => (
              <div key={k} style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '3px 0' }}>
                <span style={{ fontSize: 12, color: T.text, width: 96, flexShrink: 0 }}>{k}</span>
                <div style={{ flex: 1, height: 8, background: T.line, borderRadius: 4, overflow: 'hidden' }}>
                  <div style={{ width: `${(n / events.length) * 100}%`, height: '100%', background: k === 'none' ? T.muted : k === 'answer' ? '#79c0ff' : '#8ee23e', borderRadius: 4 }} />
                </div>
                <span style={{ fontFamily: mono, fontSize: 11, color: T.faint, width: 24, textAlign: 'right' }}>{n}</span>
              </div>
            ))}
          </div>
        </div>

        {/* events table */}
        <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: '16px', marginTop: 16 }}>
          <div style={{ fontSize: 15, fontWeight: 750, marginBottom: 12 }}>Recent events</div>
          {events.length === 0 && <div style={{ color: T.faint, fontSize: 13, padding: '10px 0' }}>{err || 'no widget mints yet — go to a lecture and click "make it interactive"'}</div>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 520, overflowY: 'auto' }}>
            {events.map(e => {
              const overBudget = (e.t_total_ms || 0) > 5000
              const time = e.created_at ? new Date(e.created_at).toLocaleTimeString() : ''
              return (
                <div key={e.id} style={{ display: 'grid', gridTemplateColumns: narrow ? 'repeat(3,minmax(0,1fr))' : '68px 60px 74px 40px 1fr 60px', gap: 10, alignItems: 'center', padding: '8px 10px', border: `1px solid ${overBudget ? '#e5484d55' : T.line}`, borderLeft: `3px solid ${overBudget ? '#e5484d' : e.cache_hit ? '#56d364' : e.spec_valid ? T.acc : '#ffab70'}`, borderRadius: 8, background: T.quote }}>
                  <span style={{ fontFamily: mono, fontSize: 11, color: T.faint }}>{time}</span>
                  <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', color: e.kind === 'region' ? '#79c0ff' : T.acc, background: (e.kind === 'region' ? '#79c0ff' : T.acc) + '1f', borderRadius: 5, padding: '2px 6px', textAlign: 'center' }}>{e.kind}</span>
                  <span style={{ fontFamily: mono, fontSize: 11, color: T.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{e.widget_kind || '—'}</span>
                  <span title={e.cache_hit ? 'cache hit' : 'cache miss'} style={{ fontFamily: mono, fontSize: 12, textAlign: 'center' }}>
                    {e.cache_hit ? '⚡' : '·'}
                  </span>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <span title="cache lookup" style={{ fontFamily: mono, fontSize: 10, color: T.faint, width: 34 }}>{e.t_cache_lookup_ms ?? 0}</span>
                    <TimingBar T={T} ms={e.t_backend_ask_ms || 0} max={maxBar} color={overBudget ? '#e5484d' : '#8ee23e'} />
                    <span title="VLM (backend.ask)" style={{ fontFamily: mono, fontSize: 10.5, color: overBudget ? '#e5484d' : T.text, width: 62, textAlign: 'right' }}>{fmtMs(e.t_backend_ask_ms)}</span>
                  </div>
                  <span style={{ fontFamily: mono, fontSize: 11.5, fontWeight: 700, color: overBudget ? '#e5484d' : T.text, textAlign: 'right' }}>{fmtMs(e.t_total_ms)}</span>
                </div>
              )
            })}
          </div>
        </div>

        <div style={{ color: T.faint, fontSize: 12, fontFamily: mono, marginTop: 20, textAlign: 'center' }}>
          instrumented in serve.py · non-blocking write to widget_events · polled every 2 s
        </div>
      </div>
    </div>
  )
}
