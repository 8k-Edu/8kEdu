// @ts-check
import React, { useEffect, useMemo, useState } from 'react'
import { RightRail } from './RightRail.jsx'
import { buildConceptIndex, slugify } from './studyguide.js'
import {
  CATALOG, KIND_COLOR, LiveWidget, P, Pill, Stamp, SurfaceBar, formatTimelineTime, go, jsonOr, mono,
  thumb, useNarrow, useTheme, useYouTube, videoData,
} from './surface.jsx'

/** @typedef {import('./surface.jsx').Theme} Theme */
/** @typedef {import('./api-types').Concept} Concept */
/** @typedef {ReturnType<typeof buildConceptIndex>[number]} NodeView */
/** @typedef {NodeView['exemplars'][number]} ExemplarView */

/**
 * The cross-video graph as agent/api.py serves it, before fromGraph normalizes it.
 * @typedef {object} GraphExemplar
 * @property {string} video_id
 * @property {string} [video_title]
 * @property {string} [channel]
 * @property {number} [t_s]
 * @property {string} [widget]
 * @property {Partial<Concept>} [spec]
 */

/**
 * @typedef {object} GraphNode
 * @property {string} name
 * @property {string} [label]
 * @property {GraphExemplar[]} [exemplars]
 */

/**
 * @typedef {object} GraphResponse
 * @property {boolean} ok
 * @property {GraphNode[]} [nodes]
 * @property {{ node_count?: number }} [summary]
 */

/** @type {React.ComponentType<{ T: Theme }>} */
const RightRailChecked = /** @type {React.ComponentType<{ T: Theme }>} */ (
  /** @type {unknown} */ (RightRail))

/**
 * @param {GraphNode[] | null | undefined} nodes
 * @returns {NodeView[]}
 */
const fromGraph = (nodes) => /** @type {NodeView[]} */ ((nodes || []).map(n => {
  const exemplars = (n.exemplars || []).map(e => ({
    videoId: e.video_id,
    videoTitle: e.video_title || e.video_id,
    channel: e.channel || '',
    time: Number(e.t_s) || 0,
    widget: e.widget,
    title: e.spec?.title || n.label || n.name,
    explanation: e.spec?.explanation || '',
    spec: { ...(e.spec || {}), widget: e.widget, time: Number(e.t_s) || 0 },
  }))
  const videoIds = [...new Set(exemplars.map(e => e.videoId))]
  return {
    slug: slugify(n.name),
    name: n.label || n.name,
    exemplars,
    videoIds,
    teachers: [...new Set(exemplars.map(e => e.channel).filter(Boolean))],
    widgets: [...new Set(exemplars.map(e => e.widget).filter(Boolean))],
    crossVideo: videoIds.length > 1,
  }
}).filter(n => n.exemplars.length))

// `?c=self-attention` should still land on the `attention` node — the slug a learner shares
// is rarely the exact token the index settled on.
/**
 * @param {NodeView[]} nodes
 * @param {string | undefined} slug
 * @returns {NodeView | null}
 */
const resolve = (nodes, slug) => {
  if (!nodes.length) return null
  if (!slug) return nodes[0]
  return nodes.find(n => n.slug === slug)
    || nodes.find(n => n.slug.includes(slug) || slug.includes(n.slug))
    || null
}

/**
 * @param {object} props
 * @param {string} [props.slug]
 * @param {() => void} [props.onExit]
 */
export default function ConceptPage({ slug, onExit }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [nodes, setNodes] = useState(/** @type {NodeView[] | null} */ (null))
  const [source, setSource] = useState('')
  const [focus, setFocus] = useState(/** @type {{ videoId: string, time: number } | null} */ (null))
  const { holder, seek } = useYouTube(focus?.videoId, focus?.time)

  useEffect(() => {
    let alive = true
    const boot = async () => {
      const graph = await jsonOr(`${P}/agent/graph?topic=ai_stem`, /** @type {GraphResponse | null} */ (null))
      const live = graph?.ok ? fromGraph(graph.nodes) : []
      if (live.length) {
        if (alive) { setNodes(live); setSource(`cross-video graph · ${graph?.summary?.node_count ?? live.length} concepts`) }
        return
      }
      const loaded = await Promise.all(CATALOG.map(async v => ({ ...v, ...(await videoData(v.id)) })))
      if (!alive) return
      setNodes(buildConceptIndex(loaded))
      setSource('stitched in the browser from the committed pipeline data')
    }
    boot()
    return () => { alive = false }
  }, [])

  const ranked = useMemo(() => nodes || [], [nodes])
  const node = useMemo(() => resolve(ranked, slug), [ranked, slug])

  useEffect(() => {
    if (node && !focus) setFocus({ videoId: node.exemplars[0].videoId, time: node.exemplars[0].time })
  }, [node, focus])

  /** @param {ExemplarView} e */
  const pick = (e) => {
    if (focus?.videoId === e.videoId) seek(e.time)
    else setFocus({ videoId: e.videoId, time: e.time })
  }

  const byVideo = useMemo(() => {
    /** @type {Map<string, { videoId: string, title: string, channel: string, items: ExemplarView[] }>} */
    const groups = new Map()
    for (const e of node?.exemplars || []) {
      const group = groups.get(e.videoId)
      if (group) group.items.push(e)
      else groups.set(e.videoId, { videoId: e.videoId, title: e.videoTitle, channel: e.channel, items: [e] })
    }
    return [...groups.values()]
  }, [node])

  const rail = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14 }

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <div style={{ maxWidth: 1180, margin: '0 auto', padding: '18px 24px 80px' }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb={`concept · ${node?.slug || slug || ''}`} />

        {!nodes && <div style={{ color: T.faint, fontSize: 13, padding: '50px 0' }}>building the concept graph…</div>}
        {nodes && !node && <div style={{ color: T.faint, fontSize: 13, padding: '50px 0' }}>no concept matched “{slug}”.</div>}

        {node && (
          <>
            <div style={{ marginTop: 26 }}>
              <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>
                concept · every teacher
              </div>
              <h1 style={{ fontSize: 'clamp(26px,3.6vw,38px)', letterSpacing: '-.03em', margin: '8px 0 0', textTransform: 'capitalize' }}>
                {node.name}
              </h1>
              <div style={{ color: T.sub, fontSize: 14.5, marginTop: 8 }}>
                {node.exemplars.length} grounded moment{node.exemplars.length === 1 ? '' : 's'} ·{' '}
                {node.videoIds.length} lecture{node.videoIds.length === 1 ? '' : 's'}
                {node.teachers.length ? ` · ${node.teachers.length} teacher${node.teachers.length === 1 ? '' : 's'}` : ''}
              </div>
              <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
                {node.widgets.map(w => <Pill key={w} T={T} color={KIND_COLOR[w ?? '']}>{w}</Pill>)}
              </div>
              <div style={{ fontFamily: mono, fontSize: 11, color: T.faint, marginTop: 8 }}>{source}</div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1fr) minmax(280px,340px)', gap: 26, marginTop: 24, alignItems: 'start' }}>
              <main style={{ minWidth: 0 }}>
                {byVideo.map(g => (
                  <section key={g.videoId} style={{ borderTop: `1px solid ${T.line}`, padding: '22px 0 4px' }}>
                    <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                      <Pill T={T} color={T.acc}>{g.channel || 'unknown teacher'}</Pill>
                      <h2 style={{ fontSize: 18, fontWeight: 740, letterSpacing: '-.02em', margin: 0, flex: 1, minWidth: 200 }}>{g.title}</h2>
                      <button onClick={() => go(`view=study&v=${g.videoId}`)} style={{ background: 'transparent',
                        border: `1px solid ${T.line}`, color: T.muted, borderRadius: 999, padding: '4px 11px',
                        fontSize: 11.5, cursor: 'pointer' }}>study guide →</button>
                    </div>
                    <div style={{ fontFamily: mono, fontSize: 11, color: T.faint, marginTop: 6 }}>
                      teaches it {g.items.length} time{g.items.length === 1 ? '' : 's'}
                    </div>
                    {g.items.map(e => (
                      <div key={`${e.videoId}-${e.time}`} style={{ marginTop: 16 }}>
                        <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
                          <h3 style={{ fontSize: 15, fontWeight: 700, margin: 0, flex: 1, minWidth: 180 }}>{e.title}</h3>
                          <Stamp T={T} t={e.time} onSeek={() => pick(e)} />
                        </div>
                        {e.explanation && (
                          <p style={{ fontSize: 14, lineHeight: 1.7, color: T.sub, margin: '6px 0 0' }}>{e.explanation}</p>
                        )}
                        <LiveWidget T={T} spec={/** @type {import('./surface.jsx').TimedWidgetSpec} */ (e.spec)} onSeek={() => pick(e)} />
                      </div>
                    ))}
                  </section>
                ))}
              </main>

              <aside style={{ position: narrow ? 'static' : 'sticky', top: 18, order: narrow ? -1 : 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div>
                  <div style={{ borderRadius: 14, overflow: 'hidden', border: `1px solid ${T.line}`, aspectRatio: '16/9', background: '#000' }}>
                    <div ref={holder} style={{ width: '100%', height: '100%' }} />
                  </div>
                  <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint, marginTop: 6 }}>
                    click any timestamp to jump this player to that teacher
                  </div>
                </div>

                <div style={{ ...rail, maxHeight: '32vh', overflowY: 'auto' }}>
                  <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 9 }}>Every exemplar</div>
                  {node.exemplars.map(e => (
                    <button key={`${e.videoId}-${e.time}`} onClick={() => pick(e)}
                      style={{ display: 'flex', width: '100%', gap: 8, alignItems: 'center', background: 'none',
                        border: 'none', padding: '4px 0', cursor: 'pointer', textAlign: 'left',
                        color: focus?.videoId === e.videoId ? T.text : T.muted }}>
                      <img src={thumb(e.videoId)} alt="" style={{ width: 40, borderRadius: 4 }} />
                      <span style={{ flex: 1, fontSize: 11.5, lineHeight: 1.35, overflow: 'hidden' }}>{e.title}</span>
                      <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{formatTimelineTime(e.time)}</span>
                    </button>
                  ))}
                </div>

                <div style={{ ...rail, maxHeight: '32vh', overflowY: 'auto' }}>
                  <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 4 }}>Other concepts</div>
                  <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint, marginBottom: 9 }}>{ranked.length} nodes</div>
                  {ranked.map(n => (
                    <button key={n.slug} onClick={() => { setFocus(null); go(`view=concept&c=${n.slug}`) }}
                      style={{ display: 'flex', width: '100%', gap: 8, background: 'none', border: 'none',
                        padding: '4px 0', cursor: 'pointer', textAlign: 'left',
                        color: n.slug === node.slug ? T.acc : T.muted, fontSize: 12.5 }}>
                      <span style={{ flex: 1, textTransform: 'capitalize' }}>{n.name}</span>
                      <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{n.exemplars.length}</span>
                    </button>
                  ))}
                </div>
              </aside>
            </div>
          </>
        )}
      </div>
      <RightRailChecked T={T} />
    </div>
  )
}
