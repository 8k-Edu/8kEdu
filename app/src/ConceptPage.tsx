import type { CSSProperties } from 'react'
import { useEffect, useMemo, useState } from 'react'
import { RightRail } from './RightRail'
import { buildConceptIndex, slugify } from './studyguide.js'
import {
  CATALOG, P, Pill, SurfaceBar, formatTimelineTime, go, jsonOr, mono,
  thumb, useNarrow, useTheme, useYouTube, videoData,
} from './surface'
import { LiveWidget, Stamp } from './LiveWidget'
import { widgetColor } from './widgets'


type Theme = import('./surface').Theme
type TimedConcept = import('./studyguide.js').TimedConcept
type TimedWidgetSpec = import('./surface').TimedWidgetSpec
type ExemplarView = Omit<ReturnType<typeof buildConceptIndex>[number]['exemplars'][number], 'keys'>
type NodeView = Omit<ReturnType<typeof buildConceptIndex>[number], 'exemplars'> & { exemplars: ExemplarView[] }

// The cross-video graph as agent/api.py serves it, before fromGraph normalizes it.
interface GraphExemplar {
  video_id: string
  video_title?: string
  channel?: string
  t_s?: number
  widget?: string
  spec?: Partial<TimedConcept>
}

interface GraphNode {
  name: string
  label?: string
  exemplars?: GraphExemplar[]
}

interface GraphResponse {
  ok: boolean
  nodes?: GraphNode[]
  summary?: { node_count?: number }
}

const fromGraph = (nodes: GraphNode[] | null | undefined): NodeView[] => (nodes || []).map(n => {
  const exemplars: ExemplarView[] = (n.exemplars || []).map(e => ({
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
}).filter(n => n.exemplars.length)

// `?c=self-attention` should still land on the `attention` node — the slug a learner shares
// is rarely the exact token the index settled on.
const resolve = (nodes: NodeView[], slug: string | undefined): NodeView | null => {
  if (!nodes.length) return null
  if (!slug) return nodes[0]
  return nodes.find(n => n.slug === slug)
    || nodes.find(n => n.slug.includes(slug) || slug.includes(n.slug))
    || null
}

interface ConceptPageProps {
  slug?: string
  onExit?: () => void
}

export default function ConceptPage({ slug, onExit }: ConceptPageProps) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [nodes, setNodes] = useState<NodeView[] | null>(null)
  const [source, setSource] = useState('')
  const [focus, setFocus] = useState<{ videoId: string, time: number } | null>(null)
  const { holder, seek } = useYouTube(focus?.videoId, focus?.time)

  useEffect(() => {
    let alive = true
    const boot = async () => {
      const graph = await jsonOr<GraphResponse | null>(`${P}/agent/graph?topic=ai_stem`, null)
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
    void boot()
    return () => { alive = false }
  }, [])

  const ranked = useMemo(() => nodes || [], [nodes])
  const node = useMemo(() => resolve(ranked, slug), [ranked, slug])

  useEffect(() => { setFocus(null) }, [slug])
  useEffect(() => {
    if (node && !focus) setFocus({ videoId: node.exemplars[0].videoId, time: node.exemplars[0].time })
  }, [node, focus])

  const pick = (e: ExemplarView) => {
    if (focus?.videoId === e.videoId) seek(e.time)
    else setFocus({ videoId: e.videoId, time: e.time })
  }

  const byVideo = useMemo(() => {
    const groups = new Map<string, { videoId: string, title: string, channel: string, items: ExemplarView[] }>()
    for (const e of node?.exemplars || []) {
      const group = groups.get(e.videoId)
      if (group) group.items.push(e)
      else groups.set(e.videoId, { videoId: e.videoId, title: e.videoTitle, channel: e.channel, items: [e] })
    }
    return [...groups.values()]
  }, [node])

  const rail: CSSProperties = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14 }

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
                {node.widgets.map(w => <Pill key={w ?? ''} T={T} color={widgetColor(w)}>{w}</Pill>)}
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
                        <LiveWidget T={T} spec={e.spec as TimedWidgetSpec} onSeek={() => pick(e)} />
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
      <RightRail T={T} />
    </div>
  )
}
