import type { CSSProperties } from 'react'
import { useEffect, useRef, useState } from 'react'
import { appRoot } from './route.js'
import { backTarget, backText, entryFor } from './history.js'
import { P, Pill, go, jsonOr, mono, useNarrow, useTheme } from './surface'
import { prefetchVideo } from './prefetch.js'
import { SAVED_KEY, readSaved, toggleSaved, writeSaved } from './saved.js'
import AppShell from './Sidebar'

type Theme = import('./surface').Theme
type CatalogCard = import('./api-types').CatalogCard
type CatalogVideo = import('./api-types').CatalogVideo
type CatalogChannel = import('./api-types').CatalogChannel
type CatalogOverview = import('./api-types').CatalogOverview

type Params = Record<string, string>
type Overview = CatalogOverview & { offline?: boolean }

const frame = (vid: string) => `https://i.ytimg.com/vi/${encodeURIComponent(vid)}/mqdefault.jpg`
const TIER_COLOR: Record<string, string> = { S: '#ff7a7a', A: '#ffb46b', B: '#ffe066', C: '#9be38a', D: '#7cc4ff' }
const STANCE: Record<string, string> = { strong_rec: 'loves it', rec: 'recommends', reference: 'cites', critical: 'critical', joke: 'joke' }

const params = (): Params => Object.fromEntries(new URLSearchParams(location.search))
const navigate = (next: Params, replace = false) => {
  const q = new URLSearchParams({ view: 'library', ...next })
  for (const [k, v] of [...q]) if (!v) q.delete(k)
  const url = `${appRoot(location.pathname)}?${q.toString()}`
  if (replace) history.replaceState(history.state, '', url)
  else history.pushState(entryFor(location.search), '', url)
  dispatchEvent(new PopStateEvent('popstate'))
}
const duration = (s: number | null | undefined) => {
  if (!s) return ''
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60)
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`
}
const count = (n: number | null | undefined) => ((n ?? 0) >= 1e6 ? `${((n ?? 0) / 1e6).toFixed(1)}M`
  : (n ?? 0) >= 1e3 ? `${Math.round((n ?? 0) / 1e3)}K` : `${n ?? ''}`)

interface VideoCardProps {
  T: Theme
  v: CatalogCard
  onRemove?: () => void
}

function VideoCard({ T, v, onRemove }: VideoCardProps) {
  return (
    <div style={{ position: 'relative', minWidth: 0 }}>
      <button onClick={() => navigate({ ...params(), watch: v.vid })}
        onPointerEnter={() => prefetchVideo(v.vid)} onFocus={() => prefetchVideo(v.vid)}
        style={{ background: 'none', border: 'none', padding: 0, textAlign: 'left', cursor: 'pointer', color: T.text, minWidth: 0, width: '100%' }}>
        <div style={{ position: 'relative', borderRadius: 10, overflow: 'hidden', border: `1px solid ${T.line}`, aspectRatio: '16/9', background: T.panel }}>
          <img src={frame(v.vid)} alt="" loading="lazy" style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
          {v.duration_s && <span style={{ position: 'absolute', right: 6, bottom: 6, background: '#000c', color: '#fff',
            fontFamily: mono, fontSize: 11, padding: '1px 5px', borderRadius: 4 }}>{duration(v.duration_s)}</span>}
          {v.transcript === 'done' && <span title="transcript collected: the assistant can read this lecture"
            style={{ position: 'absolute', left: 6, bottom: 6, background: T.acc, color: T.accText,
              fontFamily: mono, fontSize: 10, fontWeight: 800, padding: '1px 6px', borderRadius: 4 }}>TRANSCRIPT</span>}
        </div>
        <div style={{ fontSize: 13.5, fontWeight: 650, lineHeight: 1.35, marginTop: 8,
          display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{v.title}</div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 4, color: T.muted, fontSize: 12 }}>
          {v.tier && <span style={{ fontFamily: mono, fontWeight: 800, color: TIER_COLOR[v.tier] }}>{v.tier}</span>}
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{v.channel_name}</span>
          {v.views ? <span style={{ color: T.faint }}>· {count(v.views)} views</span> : null}
        </div>
        {v.why && <div style={{ fontSize: 12, color: T.sub, marginTop: 4, lineHeight: 1.45,
          display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{v.why}</div>}
      </button>
      {onRemove && <button onClick={onRemove} title="remove from saved" aria-label={`Remove ${v.title} from saved`}
        style={{ position: 'absolute', top: 6, left: 6, background: '#000c', color: '#fff', border: 'none',
          borderRadius: 999, padding: '2px 8px', fontSize: 11, fontWeight: 750, cursor: 'pointer' }}>
        ★ saved
      </button>}
    </div>
  )
}

const SOURCE_LABEL: Record<string, string> = { hackertube: 'HackerTube', tristantube: 'TristanTube', youtube: 'a followed YouTube channel' }

interface CategoryNavProps {
  T: Theme
  overview: Overview | null
  channels: CatalogChannel[]
  p: Params
}

function CategoryNav({ T, overview, channels, p }: CategoryNavProps) {
  const item = (on: boolean): CSSProperties => ({ display: 'flex', width: '100%', gap: 8, background: on ? `${T.acc}22` : 'none', border: 'none',
    borderRadius: 8, padding: '5px 8px', color: on ? T.text : T.muted, fontSize: 12.5, cursor: 'pointer', textAlign: 'left' })
  const n: CSSProperties = { fontFamily: mono, fontSize: 10.5, color: T.faint, marginLeft: 'auto' }
  if (p.src === 'youtube') {
    return channels.filter(c => c.source === 'youtube').map(c => (
      <button key={c.id} onClick={() => navigate({ src: 'youtube', ch: c.id })} style={{ ...item(p.ch === c.id), fontWeight: 700 }}>
        <span>{c.name}</span><span style={n}>{c.transcripts}/{c.videos}</span>
      </button>
    ))
  }
  if (p.src === 'tristantube') {
    return ['S', 'A', 'B', 'C', 'D'].map(tier => (
      <div key={tier} style={{ marginBottom: 10 }}>
        <button onClick={() => navigate({ src: 'tristantube', tier })} style={{ ...item(p.tier === tier && !p.ch), fontWeight: 800 }}>
          <span style={{ color: TIER_COLOR[tier] }}>{tier} tier</span>
          <span style={n}>{channels.filter(c => c.tier === tier).length} channels</span>
        </button>
        {(p.tier === tier || channels.some(c => c.id === p.ch && c.tier === tier)) && channels.filter(c => c.tier === tier).map(c => (
          <button key={c.id} onClick={() => navigate({ src: 'tristantube', tier, ch: c.id })} style={{ ...item(p.ch === c.id), paddingLeft: 18 }}>
            <span>{c.name}</span><span style={n}>{c.videos}</span>
          </button>
        ))}
      </div>
    ))
  }
  return (overview?.areas || []).map(a => (
    <div key={a.id} style={{ marginBottom: 6 }}>
      <button onClick={() => navigate({ src: 'hackertube', area: a.id })} style={{ ...item(p.area === a.id && !p.cat), fontWeight: 700 }}>
        <span>{a.name}</span><span style={n}>{a.videos}</span>
      </button>
      {(p.area === a.id) && a.categories.map(c => (
        <button key={c.id} title={c.description ?? undefined} onClick={() => navigate({ src: 'hackertube', area: a.id, cat: c.id })}
          style={{ ...item(p.cat === c.id), paddingLeft: 18 }}>
          <span>{c.name}</span><span style={n}>{c.videos}</span>
        </button>
      ))}
    </div>
  ))
}

interface WatchProps {
  T: Theme
  vid: string
  narrow: boolean
}

function Watch({ T, vid, narrow }: WatchProps) {
  const [v, setV] = useState<CatalogVideo | { error: true } | null>(null)
  useEffect(() => {
    setV(null)
    void jsonOr<CatalogVideo | { error: true }>(`${P}/api/catalog/video?vid=${encodeURIComponent(vid)}`, { error: true }).then(setV)
  }, [vid])
  if (!v) return <div style={{ color: T.faint, padding: 30 }}>loading…</div>
  if ('error' in v) return <div style={{ color: T.faint, padding: 30 }}>This video is not in the catalog.</div>
  const button = (primary: boolean): CSSProperties => ({ background: primary ? T.acc : 'transparent', color: primary ? T.accText : T.text,
    border: primary ? 'none' : `1px solid ${T.line}`, borderRadius: 999, padding: '7px 15px', fontSize: 13, fontWeight: 750, cursor: 'pointer' })
  const box: CSSProperties = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14 }
  return (
    <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1fr) 320px', gap: 22, alignItems: 'start' }}>
      <div style={{ minWidth: 0 }}>
        <div style={{ aspectRatio: '16/9', borderRadius: 14, overflow: 'hidden', border: `1px solid ${T.line}`, background: '#000' }}>
          <iframe title={v.title} src={`https://www.youtube-nocookie.com/embed/${vid}`} allowFullScreen
            allow="encrypted-media; picture-in-picture" style={{ width: '100%', height: '100%', border: 0 }} />
        </div>
        <h1 style={{ fontSize: 21, letterSpacing: '-.02em', margin: '14px 0 4px' }}>{v.title}</h1>
        <div style={{ color: T.muted, fontSize: 13 }}>
          {v.tier && <b style={{ color: TIER_COLOR[v.tier], fontFamily: mono }}>{v.tier} · </b>}
          {v.channel_name}{v.duration_s ? ` · ${duration(v.duration_s)}` : ''}{v.views ? ` · ${count(v.views)} views` : ''}
          {v.published ? ` · ${v.published.slice(0, 4)}` : ''}
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '14px 0' }}>
          <button onClick={() => go(`view=study&v=${vid}`)} style={button(true)}>study with the assistant →</button>
          <button onClick={() => go(`v=${vid}`)} style={button(false)}>make widgets in the lab</button>
        </div>
        <div style={{ fontFamily: mono, fontSize: 11, color: v.transcript === 'done' ? T.acc : T.faint, marginBottom: 12 }}>
          {v.transcript === 'done' ? 'transcript collected: the assistant reads the whole lecture'
            : v.transcript === 'no_captions' ? 'no captions found after several nights of trying'
            : 'transcript queued for collection; the assistant fetches one on demand meanwhile'}
        </div>
        {v.summary && <p style={{ fontSize: 14.5, lineHeight: 1.65, color: T.sub, margin: '0 0 8px' }}>{v.summary}</p>}
        {v.why && <p style={{ fontSize: 14, lineHeight: 1.6, color: T.text, margin: '0 0 10px' }}><b>Why HN points people here:</b> {v.why}</p>}
        {(v.categories?.length ?? 0) > 0 && <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 16 }}>
          {v.categories.map(c => (
            <button key={c.id} onClick={() => navigate({ src: 'hackertube', area: c.area, cat: c.id })}
              style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer' }}><Pill T={T}>{c.name}</Pill></button>
          ))}
        </div>}
        {v.channel?.blurb && <div style={{ ...box, marginBottom: 16 }}>
          <div style={{ fontSize: 12, fontFamily: mono, color: T.faint, marginBottom: 6 }}>
            Tristan on {v.channel.name} <b style={{ color: TIER_COLOR[v.channel.tier ?? ''] }}>{v.channel.tier} tier</b> · {v.channel.tag}</div>
          <div style={{ fontSize: 13.5, lineHeight: 1.6, color: T.sub }}>{v.channel.blurb}</div>
        </div>}
        {(v.mentions?.length ?? 0) > 0 && <section>
          <h2 style={{ fontSize: 15, margin: '18px 0 10px' }}>Discussion <span style={{ color: T.faint, fontWeight: 500 }}>· {v.mentions.length} Hacker News comments</span></h2>
          {v.mentions.map(m => (
            <div key={m.hn_comment_id} style={{ borderLeft: `2px solid ${m.stance.includes('rec') ? T.acc : T.line}`, padding: '4px 0 4px 12px', marginBottom: 14 }}>
              <div style={{ fontSize: 11.5, color: T.faint, fontFamily: mono, marginBottom: 4 }}>
                {m.author} · {m.month} · {STANCE[m.stance] || m.stance}{m.story_title ? ` · on "${m.story_title}"` : ''} ·{' '}
                <a href={`https://news.ycombinator.com/item?id=${m.hn_comment_id}`} target="_blank" rel="noopener" style={{ color: T.muted }}>HN ↗</a>
              </div>
              <div style={{ fontSize: 13.5, lineHeight: 1.55, color: T.sub, whiteSpace: 'pre-wrap' }}>{m.body}</div>
            </div>
          ))}
        </section>}
      </div>
      <aside style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {(v.related?.length ?? 0) > 0 && <div style={box}>
          <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 10 }}>The same people also recommend</div>
          {v.related.map(r => (
            <button key={r.vid} onClick={() => navigate({ ...params(), watch: r.vid }, true)}
              onPointerEnter={() => prefetchVideo(r.vid)} onFocus={() => prefetchVideo(r.vid)}
              style={{ display: 'grid', gridTemplateColumns: '96px 1fr', gap: 9, width: '100%', background: 'none', border: 'none',
                padding: '5px 0', cursor: 'pointer', textAlign: 'left', color: T.text }}>
              <img src={frame(r.vid)} alt="" loading="lazy" style={{ width: 96, aspectRatio: '16/9', objectFit: 'cover', borderRadius: 6 }} />
              <span style={{ fontSize: 12, lineHeight: 1.35 }}>{r.title}<br /><span style={{ color: T.faint }}>{r.channel_name}</span></span>
            </button>
          ))}
        </div>}
        <div style={{ ...box, fontSize: 11.5, color: T.faint, lineHeight: 1.5 }}>
          Listed by {v.sources.map(s => SOURCE_LABEL[s] || s).join(' and ')}.
          {v.sources.includes('hackertube') && ' HN data: HackerTube (ODC-BY), from the open-index/hacker-news archive.'}
        </div>
      </aside>
    </div>
  )
}

export default function Library() {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [p, setP] = useState(params)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [channels, setChannels] = useState<CatalogChannel[]>([])
  const [videos, setVideos] = useState<CatalogCard[]>([])
  const [more, setMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [q, setQ] = useState(p.q || '')
  const src = p.src || 'hackertube'
  const savedView = Boolean(p.saved)
  const [savedIds, setSavedIds] = useState<string[]>(readSaved)
  const [savedCards, setSavedCards] = useState<CatalogCard[] | null>(null)
  const [savedMissing, setSavedMissing] = useState(0)
  const savedKey = savedIds.join('|')

  useEffect(() => {
    const sync = () => setP(params())
    addEventListener('popstate', sync)
    return () => removeEventListener('popstate', sync)
  }, [])
  useEffect(() => {
    if (p.watch) return
    let alive = true
    void jsonOr<Overview>(`${P}/api/catalog/overview`, { sources: [], areas: [], queue: {}, offline: true })
      .then(o => { if (alive) setOverview(o) })
    void jsonOr<CatalogChannel[]>(`${P}/api/catalog/channels`, []).then(cs => { if (alive) setChannels(cs) })
    return () => { alive = false }
  }, [p.watch])
  useEffect(() => { setQ(p.q || '') }, [p.q])
  useEffect(() => { if (p.watch) window.scrollTo(0, 0) }, [p.watch])
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === SAVED_KEY) setSavedIds(readSaved())
    }
    addEventListener('storage', onStorage)
    return () => removeEventListener('storage', onStorage)
  }, [])
  useEffect(() => {
    if (!savedView) return
    setSavedIds(readSaved())
  }, [savedView])
  useEffect(() => {
    if (!savedView || p.watch) return
    if (!savedIds.length) {
      setSavedCards([])
      setSavedMissing(0)
      return
    }
    let alive = true
    void Promise.all(savedIds.map(id =>
      jsonOr<CatalogCard | null>(`${P}/api/catalog/video?vid=${encodeURIComponent(id)}`, null),
    )).then(rows => {
      if (!alive) return
      const cards = rows.filter((r): r is CatalogCard =>
        !!r && typeof r === 'object' && typeof (r as Partial<CatalogCard>).vid === 'string')
      setSavedCards(cards)
      setSavedMissing(savedIds.length - cards.length)
    })
    return () => { alive = false }
  }, [savedView, p.watch, savedKey])

  const filters = { source: src, area: p.area, category: p.cat, channel: p.ch, tier: p.tier, q: p.q,
    long: p.long, ready: p.ready, sort: p.sort }
  const filterKey = JSON.stringify(filters)
  const filterKeyRef = useRef(filterKey)
  filterKeyRef.current = filterKey
  const query = (offset: number) => {
    const u = new URLSearchParams({ offset: String(offset), limit: '36' })
    for (const [k, v] of Object.entries(filters)) if (v) u.set(k, v)
    return `${P}/api/catalog/videos?${u}`
  }
  useEffect(() => {
    if (p.watch || savedView) return
    let alive = true
    setLoadingMore(false)
    void jsonOr<CatalogCard[]>(query(0), []).then(rows => { if (alive) { setVideos(rows); setMore(rows.length === 36) } })
    return () => { alive = false }
  }, [filterKey, p.watch, savedView])
  const loadMore = async () => {
    if (loadingMore) return
    const key = filterKeyRef.current
    setLoadingMore(true)
    try {
      const rows = await jsonOr<CatalogCard[]>(query(videos.length), [])
      if (key !== filterKeyRef.current) return
      setVideos(v => {
        const seen = new Set(v.map(x => x.vid))
        return [...v, ...rows.filter(r => !seen.has(r.vid))]
      })
      setMore(rows.length === 36)
    } finally {
      if (key === filterKeyRef.current) setLoadingMore(false)
    }
  }
  const backFromWatch = backTarget(history.state, location.search)
  const closeWatch = () => {
    if (backFromWatch !== null) history.back()
    else navigate({ ...p, watch: '' }, true)
  }

  const tab = (on: boolean): CSSProperties => ({ background: on ? T.text : T.panel, color: on ? T.solid : T.text, border: `1px solid ${T.line}`,
    borderRadius: 999, padding: '6px 14px', fontSize: 13, fontWeight: 700, cursor: 'pointer' })
  const toggle = (k: string) => navigate({ ...p, watch: '', [k]: p[k] ? '' : '1' })
  const openSaved = () => {
    if (savedView) setSavedIds(readSaved())
    else navigate({ saved: '1' })
  }
  const removeSaved = (vid: string) => {
    setSavedIds(current => {
      const next = toggleSaved(current, vid)
      writeSaved(next)
      return next
    })
    setSavedCards(cards => cards ? cards.filter(c => c.vid !== vid) : cards)
  }
  const source = overview?.sources?.find(s => s.id === src)
  const heading = p.ch ? channels.find(c => c.id === p.ch)?.name
    : p.cat ? overview?.areas?.flatMap(a => a.categories).find(c => c.id === p.cat)?.name
    : p.area ? overview?.areas?.find(a => a.id === p.area)?.name
    : p.tier ? `${p.tier} tier` : p.q ? `“${p.q}”` : src === 'tristantube' ? "Tristan's tier list"
    : src === 'youtube' ? 'Whole YouTube channels' : 'What Hacker News keeps recommending'
  const channel = p.ch ? channels.find(c => c.id === p.ch) : undefined
  const done = overview?.queue?.done || 0
  const total = overview?.queue ? Object.values(overview.queue).reduce((a, b) => a + b, 0) : 0

  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
      <div style={{ maxWidth: 1320, margin: '0 auto', padding: narrow ? '6px 16px 80px' : '18px 24px 80px' }}>
        {overview?.offline && <div style={{ color: T.faint, padding: '40px 0', fontSize: 14 }}>
          The catalog is offline. Set KEDU_CATALOG_DB_URL and run <code>uv run python -m catalog.importer</code>.</div>}

        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginTop: 22 }}>
          <button onClick={() => navigate({ src: 'hackertube' })} style={tab(!savedView && src === 'hackertube')}>HackerTube</button>
          <button onClick={() => navigate({ src: 'tristantube' })} style={tab(!savedView && src === 'tristantube')}>TristanTube</button>
          <button onClick={() => navigate({ src: 'youtube' })} style={tab(!savedView && src === 'youtube')}>Channels</button>
          <button onClick={openSaved} style={tab(savedView)}>Saved{savedIds.length ? ` (${savedIds.length})` : ''}</button>
          {!savedView && <form onSubmit={e => { e.preventDefault(); navigate({ src, q }) }} style={{ flex: '1 1 260px', display: 'flex' }}>
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="search titles, channels, topics"
              style={{ flex: 1, background: T.panel, color: T.text, border: `1px solid ${T.line}`, borderRadius: 999, padding: '7px 14px', fontSize: 13 }} />
          </form>}
          {total > 0 && <span title="transcripts collected so far" style={{ fontFamily: mono, fontSize: 11.5, color: T.faint }}>
            {done.toLocaleString()} / {total.toLocaleString()} transcripts</span>}
        </div>

        {p.watch ? <div style={{ marginTop: 20 }}>
          <button onClick={closeWatch} style={{ ...tab(false), marginBottom: 14 }}>{backText(backFromWatch ?? '?view=library')}</button>
          <Watch T={T} vid={p.watch} narrow={narrow} />
        </div> : savedView ? (
          <main style={{ minWidth: 0, marginTop: 20 }}>
            <h1 style={{ fontSize: 'clamp(22px,3vw,30px)', letterSpacing: '-.03em', margin: '0 0 6px' }}>Saved videos</h1>
            {savedIds.length === 0 ? (
              <div style={{ marginTop: 24, padding: 24, border: `1px dashed ${T.line}`, borderRadius: 16, color: T.sub, fontSize: 14,
                display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
                No saved videos yet — save videos from Explore.
                <button onClick={() => go('view=explore')} style={{ background: T.acc, color: T.accText, border: 'none',
                  borderRadius: 999, padding: '7px 16px', fontSize: 13, fontWeight: 750, cursor: 'pointer' }}>Explore videos</button>
              </div>
            ) : savedCards === null ? (
              <div style={{ color: T.faint, padding: 30 }}>loading…</div>
            ) : <>
              {savedMissing > 0 && <div style={{ fontSize: 12.5, color: T.faint, margin: '4px 0 12px' }}>
                {savedCards.length === 0 ? 'Saved videos are unavailable right now.'
                  : `${savedMissing} saved video${savedMissing === 1 ? '' : 's'} unavailable.`}
              </div>}
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: '22px 16px' }}>
                {savedCards.map(v => <VideoCard key={v.vid} T={T} v={v} onRemove={() => removeSaved(v.vid)} />)}
              </div>
            </>}
          </main>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : '260px minmax(0,1fr)', gap: 24, marginTop: 20, alignItems: 'start' }}>
            {narrow && <details style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 12, padding: '8px 10px' }}>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 700 }}>browse {src === 'tristantube' ? 'tiers & channels' : src === 'youtube' ? 'channels' : 'categories'}</summary>
              <CategoryNav T={T} overview={overview} channels={channels} p={{ ...p, src }} />
            </details>}
            {!narrow && <aside style={{ position: 'sticky', top: 18, maxHeight: 'calc(100vh - 40px)', overflowY: 'auto' }}>
              <CategoryNav T={T} overview={overview} channels={channels} p={{ ...p, src }} />
            </aside>}
            <main style={{ minWidth: 0 }}>
              <h1 style={{ fontSize: 'clamp(22px,3vw,30px)', letterSpacing: '-.03em', margin: '0 0 6px' }}>{heading}</h1>
              {channel?.blurb && <p style={{ color: T.sub, fontSize: 13.5, lineHeight: 1.6, maxWidth: 820, margin: '0 0 8px' }}>
                {channel.blurb}{src !== 'youtube' && <> <a href={channel.url ?? undefined} target="_blank" rel="noopener" style={{ color: T.muted }}>channel ↗</a></>}</p>}
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', margin: '8px 0 16px' }}>
                {[['long', 'Longs (40m+)'], ['ready', 'transcript ready']].map(([k, label]) => (
                  <button key={k} onClick={() => toggle(k)} style={{ ...tab(!!p[k]), padding: '4px 11px', fontSize: 12 }}>{label}</button>
                ))}
                <select value={p.sort || 'best'} onChange={e => navigate({ ...p, sort: e.target.value })}
                  style={{ background: T.panel, color: T.text, border: `1px solid ${T.line}`, borderRadius: 999, padding: '4px 10px', fontSize: 12 }}>
                  <option value="best">best first</option><option value="views">most viewed</option>
                  <option value="recent">newest</option><option value="long">longest</option>
                </select>
                {source && src !== 'youtube' && <span style={{ fontSize: 11.5, color: T.faint }}>
                  {source.videos.toLocaleString()} videos · <a href={source.url ?? undefined} target="_blank" rel="noopener" style={{ color: T.faint }}>{source.attribution}</a></span>}
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: '22px 16px' }}>
                {videos.map(v => <VideoCard key={v.vid} T={T} v={v} />)}
              </div>
              {!videos.length && !overview?.offline && <div style={{ color: T.faint, padding: 30 }}>nothing here</div>}
              {more && <div style={{ textAlign: 'center', marginTop: 24 }}>
                <button onClick={() => { void loadMore() }} disabled={loadingMore} style={{ ...tab(false), opacity: loadingMore ? .6 : 1 }}>
                  {loadingMore ? 'loading…' : 'more'}
                </button>
              </div>}
            </main>
          </div>
        )}
      </div>
    </AppShell>
  )
}
