import type { ComponentType, ReactNode } from 'react'
import { useCallback, useEffect, useState } from 'react'
import { P, Pill, go, jsonOr, mono, useNarrow, useTheme } from './surface'
import AppShell from './Sidebar'

type Theme = import('./surface').Theme
type ThemeName = import('./surface').ThemeName
type CatalogCard = import('./api-types').CatalogCard
type CatalogArea = import('./api-types').CatalogArea
type CatalogOverview = import('./api-types').CatalogOverview

// A feed row as catalog/api.py returns it.
interface Feed {
  id: string
  name: string
  owner: string
  description: string
  followers: number
  videos?: number
  kind: string
  following?: boolean
}

interface ShellProps {
  T: Theme
  theme: ThemeName
  setTheme: (theme: ThemeName) => void
  children: ReactNode
}

const Shell: ComponentType<ShellProps> = AppShell

const API = `${P}/api/catalog`
const PAGE = 20
const SHUFFLE_S = 15

interface ShuffleBarProps {
  T: Theme
  round: number
  paused: boolean
  onTogglePause: () => void
  onDone: () => void
}

// A line that fills over SHUFFLE_S seconds; when it reaches the end the list shuffles. It is a
// CSS animation, so pausing freezes the line where it is, and a new round restarts it via key.
function ShuffleBar({ T, round, paused, onTogglePause, onDone }: ShuffleBarProps) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 16 }}>
      <div style={{ flex: 1, height: 4, borderRadius: 2, background: `${T.line}88`, overflow: 'hidden' }}>
        <div key={round} onAnimationEnd={onDone}
          style={{ height: '100%', width: '100%', background: T.acc, transformOrigin: 'left',
            animation: `kedu-shuffle ${SHUFFLE_S}s linear forwards`, animationPlayState: paused ? 'paused' : 'running' }} />
      </div>
      <button onClick={onTogglePause} title={paused ? 'resume shuffling' : 'pause shuffling'}
        style={{ background: 'none', border: `1px solid ${T.line}`, borderRadius: 999, color: T.muted,
          fontSize: 12, padding: '3px 10px', cursor: 'pointer', fontFamily: mono, whiteSpace: 'nowrap' }}>
        {paused ? '▶ shuffle' : '❚❚ shuffle'}
      </button>
      <style>{'@keyframes kedu-shuffle { from { transform: scaleX(0) } to { transform: scaleX(1) } }'}</style>
    </div>
  )
}

// Follows are kept per browser until the catalog knows about accounts.
const followerId = (): string => {
  try {
    let id = localStorage.getItem('kedu.follower')
    if (!id) {
      id = `b${Math.random().toString(36).slice(2, 12)}${Date.now().toString(36)}`
      localStorage.setItem('kedu.follower', id)
    }
    return id
  } catch { return '' }
}

const readSaved = (): Set<string> => {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem('kedu.saved') || '[]')
    const saved = new Set<string>()
    for (const vid of Array.isArray(raw) ? raw : []) if (typeof vid === 'string') saved.add(vid)
    return saved
  } catch { return new Set() }
}

const frame = (vid: string): string => `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`
const clock = (s: number | null | undefined): string => {
  if (!s) return ''
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60)
  return h ? `${h}h ${m}m` : `${m} min`
}
const count = (n: number | null | undefined): string => {
  const value = n || 0
  return value >= 1e6 ? `${(value / 1e6).toFixed(1)}M` : value >= 1e3 ? `${Math.round(value / 1e3)}K` : `${value}`
}
const ago = (iso: string | null | undefined): string => {
  if (!iso) return ''
  const years = (Date.now() - new Date(iso).getTime()) / 3.156e10
  if (years >= 1) return `${Math.floor(years)} year${years >= 2 ? 's' : ''} ago`
  const months = Math.floor(years * 12)
  return months >= 1 ? `${months} month${months > 1 ? 's' : ''} ago` : 'this month'
}

const KIND_ICON: Record<string, string> = { area: '◎', category: '◇', tier: '★', channel: '▶', custom: '✎' }

interface IconButtonProps {
  T: Theme
  onClick: () => void
  title: string
  active?: boolean
  children: ReactNode
}

function IconButton({ T, onClick, title, active, children }: IconButtonProps) {
  return (
    <button onClick={onClick} title={title}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '7px 12px', borderRadius: 999,
        border: `1px solid ${T.line}`, background: active ? `${T.acc}1f` : 'transparent',
        color: active ? T.acc : T.muted, fontSize: 13, cursor: 'pointer', fontWeight: 650 }}>
      {children}
    </button>
  )
}

interface CardProps {
  T: Theme
  v: CatalogCard
  narrow: boolean
  saved: boolean
  onSave: (vid: string) => void
}

function Card({ T, v, narrow, saved, onSave }: CardProps) {
  const [more, setMore] = useState(false)
  const open = () => go(`view=library&watch=${v.vid}`)
  const points = v.key_points || []
  const shown = more ? points : points.slice(0, 3)
  const share = async () => {
    const url = `${location.origin}${P}/?view=library&watch=${v.vid}`
    try {
      if (typeof navigator.share === 'function') await navigator.share({ title: v.title, url })
      else await navigator.clipboard.writeText(url)
    } catch { /* the learner closed the share sheet */ }
  }
  return (
    <article style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 18, padding: narrow ? 16 : 22,
      display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'minmax(0,1fr) 280px', gap: 22 }}>
      <div style={{ minWidth: 0 }}>
        <button onClick={open} style={{ background: 'none', border: 'none', padding: 0, textAlign: 'left', cursor: 'pointer' }}>
          <h2 style={{ fontSize: narrow ? 19 : 23, lineHeight: 1.25, fontWeight: 780, letterSpacing: '-.02em', margin: 0, color: T.text }}>
            {v.title}
          </h2>
        </button>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 10 }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 14, fontWeight: 650, color: T.text }}>
            <span style={{ width: 24, height: 24, borderRadius: 12, background: `${T.acc}26`, color: T.acc,
              display: 'grid', placeItems: 'center', fontSize: 12, fontWeight: 800 }}>{(v.channel_name || '?')[0]}</span>
            {v.channel_name}
          </span>
          {v.tier && <Pill T={T} color={T.acc}>{v.tier}-tier</Pill>}
          {v.topic && <Pill T={T}>{v.topic}</Pill>}
          {v.level && <Pill T={T}>{v.level}</Pill>}
        </div>
        {narrow && (
          <button onClick={open} style={{ padding: 0, border: 'none', background: 'none', marginTop: 12, width: '100%', cursor: 'pointer' }}>
            <img src={frame(v.vid)} alt="" loading="lazy" style={{ width: '100%', borderRadius: 12, display: 'block', aspectRatio: '16/9', objectFit: 'cover' }} />
          </button>
        )}
        {v.summary && <p style={{ fontSize: 15.5, lineHeight: 1.6, color: T.sub, margin: '12px 0 0' }}>{v.summary}</p>}
        {shown.length > 0 && (
          <ul style={{ margin: '10px 0 0', paddingLeft: 18, color: T.sub, fontSize: 14, lineHeight: 1.6 }}>
            {shown.map((k, i) => <li key={i}>{k}</li>)}
          </ul>
        )}
        {points.length > 3 && (
          <button onClick={() => setMore(!more)} style={{ background: 'none', border: 'none', color: T.acc, padding: '4px 0 0', fontSize: 13, cursor: 'pointer' }}>
            {more ? 'fewer key points' : `${points.length - 3} more key point${points.length - 3 > 1 ? 's' : ''}`}
          </button>
        )}
        {!v.summary && !points.length && (
          <p style={{ fontSize: 13.5, color: T.faint, margin: '12px 0 0' }}>
            {v.transcript === 'done' ? 'summary coming tonight' : 'summary arrives once its transcript is collected'}
          </p>
        )}
        {v.why && <p style={{ fontSize: 13.5, color: T.muted, margin: '10px 0 0', fontStyle: 'italic' }}>Why HN recommends it: {v.why}</p>}

        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 16 }}>
          {(v.recommenders ?? 0) > 0 && (
            <IconButton T={T} title="Hacker News commenters who recommend it" onClick={open}>▲ {v.recommenders}</IconButton>
          )}
          <IconButton T={T} title={saved ? 'saved' : 'save for later'} active={saved} onClick={() => onSave(v.vid)}>
            {saved ? '★ saved' : '☆ save'}
          </IconButton>
          <IconButton T={T} title="share" onClick={share}>↗ share</IconButton>
          <span style={{ fontFamily: mono, fontSize: 12, color: T.faint }}>
            {[clock(v.duration_s), v.views ? `${count(v.views)} views` : '', ago(v.published)].filter(Boolean).join(' · ')}
          </span>
          {v.transcript === 'done' && <Pill T={T} color={T.acc}>transcript ready</Pill>}
          <span style={{ flex: 1 }} />
          <button onClick={() => go(`view=study&v=${v.vid}`)} style={{ background: T.acc, color: T.accText, border: 'none',
            borderRadius: 999, padding: '7px 15px', fontSize: 13, fontWeight: 800, cursor: 'pointer' }}>
            study it →
          </button>
        </div>
      </div>
      {!narrow && (
        <button onClick={open} style={{ padding: 0, border: `1px solid ${T.line}`, borderRadius: 12, overflow: 'hidden',
          cursor: 'pointer', background: 'none', alignSelf: 'start' }}>
          <img src={frame(v.vid)} alt="" loading="lazy" style={{ width: '100%', display: 'block', aspectRatio: '16/9', objectFit: 'cover' }} />
        </button>
      )}
    </article>
  )
}

interface FeedCardProps {
  T: Theme
  f: Feed
  onFollow: (f: Feed) => void
}

function FeedCard({ T, f, onFollow }: FeedCardProps) {
  return (
    <div style={{ border: `1px solid ${T.line}`, borderRadius: 16, padding: 16, display: 'flex', flexDirection: 'column', gap: 8, background: T.panel }}>
      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
        <span style={{ width: 42, height: 42, flex: '0 0 42px', borderRadius: 11, background: `${T.acc}1f`, color: T.acc,
          display: 'grid', placeItems: 'center', fontSize: 19 }}>{KIND_ICON[f.kind] || '◎'}</span>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 16, fontWeight: 760, color: T.text }}>{f.name}</div>
          <div style={{ fontSize: 13, color: T.muted, marginTop: 2 }}>{f.owner}</div>
          <div style={{ fontSize: 13.5, color: T.sub, marginTop: 6, lineHeight: 1.45, display: '-webkit-box',
            WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{f.description}</div>
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 'auto' }}>
        <span style={{ fontFamily: mono, fontSize: 12, color: T.faint }}>
          {f.followers} follower{f.followers === 1 ? '' : 's'}{f.videos ? ` · ${count(f.videos)} videos` : ''}
        </span>
        <span style={{ flex: 1 }} />
        <button onClick={() => onFollow(f)} style={{ borderRadius: 999, padding: '7px 15px', fontSize: 13, fontWeight: 750, cursor: 'pointer',
          border: f.following ? `1px solid ${T.line}` : 'none', background: f.following ? 'transparent' : T.acc,
          color: f.following ? T.muted : T.accText }}>
          {f.following ? 'Following' : '+ Follow'}
        </button>
      </div>
    </div>
  )
}

interface CreateFeedProps {
  T: Theme
  areas: CatalogArea[]
  me: string
  onMade: (id: string) => void
}

function CreateFeed({ T, areas, me, onMade }: CreateFeedProps) {
  const [name, setName] = useState('')
  const [keywords, setKeywords] = useState('')
  const [area, setArea] = useState('')
  const [error, setError] = useState('')
  const field = { padding: '9px 12px', borderRadius: 10, border: `1px solid ${T.line}`, background: T.bg, color: T.text, fontSize: 14 }
  const make = async () => {
    const res = await fetch(`${API}/feeds`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, keywords, area_id: area || null, follower: me }) }).catch(() => null)
    const raw: unknown = res ? await res.json().catch(() => null) : null
    const d = raw && typeof raw === 'object' ? raw as { id?: unknown, error?: unknown } : null
    if (!d || typeof d.id !== 'string') { setError(typeof d?.error === 'string' ? d.error : 'could not create the feed'); return }
    onMade(d.id)
  }
  return (
    <div style={{ border: `1px solid ${T.line}`, borderRadius: 16, padding: 16, display: 'grid', gap: 10, marginBottom: 14 }}>
      <input value={name} onChange={e => setName(e.target.value)} placeholder="Feed name, e.g. Chip making" style={field} />
      <input value={keywords} onChange={e => setKeywords(e.target.value)} placeholder="Keywords, comma separated: semiconductor, lithography" style={field} />
      <select value={area} onChange={e => setArea(e.target.value)} style={field}>
        <option value="">any area</option>
        {areas.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
      </select>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
        <button onClick={make} disabled={!name.trim() || !keywords.trim()} style={{ background: T.acc, color: T.accText, border: 'none',
          borderRadius: 999, padding: '8px 16px', fontWeight: 800, cursor: 'pointer' }}>Create and follow</button>
        {error && <span style={{ color: '#d0533f', fontSize: 13 }}>{error}</span>}
      </div>
    </div>
  )
}

interface FeedsProps {
  T: Theme
  me: string
  narrow: boolean
  onClose: () => void
  onChange: () => void
}

function Feeds({ T, me, narrow, onClose, onChange }: FeedsProps) {
  const [tab, setTab] = useState<'discover' | 'yours'>('discover')
  const [q, setQ] = useState('')
  const [list, setList] = useState<Feed[] | null>(null)
  const [creating, setCreating] = useState(false)
  const [areas, setAreas] = useState<CatalogArea[]>([])

  const load = useCallback(async () => {
    const qs = new URLSearchParams({ follower: me, q, mine: tab === 'yours' ? 'true' : 'false', limit: '120' })
    setList(await jsonOr<Feed[]>(`${API}/feeds?${qs}`, []))
  }, [me, q, tab])
  useEffect(() => { const t = setTimeout(() => { void load() }, 200); return () => clearTimeout(t) }, [load])
  useEffect(() => { void jsonOr<CatalogOverview | null>(`${API}/overview`, null).then(o => setAreas(o?.areas || [])) }, [])

  const follow = async (f: Feed) => {
    const res = await fetch(`${API}/follow`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ feed_id: f.id, follower: me, on: !f.following }) }).catch(() => null)
    const raw: unknown = res?.ok ? await res.json() : null
    const d = raw && typeof raw === 'object' ? raw as { following?: unknown, followers?: unknown } : null
    if (!d) return
    setList(l => (l || []).map(x => (x.id === f.id
      ? { ...x, following: d.following === true, followers: typeof d.followers === 'number' ? d.followers : x.followers }
      : x)))
    onChange()
  }

  const seg = (id: 'discover' | 'yours', label: string) => (
    <button onClick={() => setTab(id)} style={{ border: 'none', borderRadius: 999, padding: '7px 14px', fontSize: 14, cursor: 'pointer',
      background: tab === id ? T.panel : 'transparent', color: tab === id ? T.acc : T.muted, fontWeight: 700 }}>{label}</button>
  )
  return (
    <div onClick={onClose} style={{ position: 'fixed', inset: 0, background: '#0008', zIndex: 50, display: 'grid', placeItems: 'center', padding: narrow ? 0 : 24 }}>
      <div onClick={e => e.stopPropagation()} style={{ width: 'min(1100px, 100%)', height: narrow ? '100%' : 'min(820px, 92vh)', background: T.bg,
        border: `1px solid ${T.line}`, borderRadius: narrow ? 0 : 20, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', padding: 16, borderBottom: `1px solid ${T.line}` }}>
          <div style={{ fontSize: 20, fontWeight: 800 }}>Feeds</div>
          <div style={{ display: 'flex', background: `${T.line}66`, borderRadius: 999, padding: 3 }}>
            {seg('yours', 'Yours')}{seg('discover', 'Discover')}
          </div>
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search feeds"
            style={{ flex: '1 1 200px', minWidth: 0, padding: '9px 14px', borderRadius: 999, border: `1px solid ${T.line}`, background: T.panel, color: T.text, fontSize: 14 }} />
          <button onClick={() => setCreating(!creating)} style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 999,
            padding: '8px 16px', fontWeight: 800, cursor: 'pointer' }}>+ Create feed</button>
          <button onClick={onClose} title="close" style={{ background: 'none', border: 'none', color: T.muted, fontSize: 22, cursor: 'pointer' }}>×</button>
        </div>
        <div style={{ overflowY: 'auto', padding: 16 }}>
          {creating && <CreateFeed T={T} areas={areas} me={me} onMade={() => { setCreating(false); setTab('yours'); onChange() }} />}
          {list === null && <div style={{ color: T.faint }}>loading feeds…</div>}
          {list?.length === 0 && (
            <div style={{ color: T.faint, padding: '20px 0' }}>
              {tab === 'yours' ? 'You follow no feeds yet. Discover has every area, topic and channel.' : 'No feed matches that.'}
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : '1fr 1fr', gap: 14 }}>
            {(list || []).map(f => <FeedCard key={f.id} T={T} f={f} onFollow={follow} />)}
          </div>
        </div>
      </div>
    </div>
  )
}

export default function ExploreFeed() {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [me] = useState(followerId)
  const [tab, setTab] = useState<'foryou' | 'trending' | 'feed'>('foryou')
  const [feedId, setFeedId] = useState('')
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<CatalogCard[]>([])
  const [done, setDone] = useState(false)
  const [loading, setLoading] = useState(true)
  const [offline, setOffline] = useState(false)
  const [mine, setMine] = useState<Feed[]>([])
  const [showFeeds, setShowFeeds] = useState(() => new URLSearchParams(location.search).has('feeds'))
  useEffect(() => {
    const sync = () => setShowFeeds(new URLSearchParams(location.search).has('feeds'))
    addEventListener('popstate', sync)
    return () => removeEventListener('popstate', sync)
  }, [])
  const openFeeds = () => go('view=explore&feeds=1')
  const closeFeeds = () => go('view=explore')
  const [saved, setSaved] = useState(readSaved)
  // Every SHUFFLE_S seconds the list reshuffles (a new seed). The Feeds dialog, a hidden tab
  // or having loaded more pages holds it; the button pauses it until pressed again.
  const [seed, setSeed] = useState(0)
  const [round, setRound] = useState(0)
  const [stopped, setStopped] = useState(false)
  const [hidden, setHidden] = useState(() => document.hidden)
  useEffect(() => {
    const vis = () => setHidden(document.hidden)
    document.addEventListener('visibilitychange', vis)
    return () => document.removeEventListener('visibilitychange', vis)
  }, [])

  const loadMine = useCallback(() => {
    void jsonOr<Feed[]>(`${API}/feeds?${new URLSearchParams({ follower: me, mine: 'true', limit: '50' })}`, []).then(setMine)
  }, [me])
  useEffect(loadMine, [loadMine])

  const page = useCallback(async (offset: number): Promise<CatalogCard[]> => {
    const qs = new URLSearchParams({ tab, follower: me, q: query, offset: String(offset), limit: String(PAGE) })
    if (feedId) qs.set('feed_id', feedId)
    if (seed) qs.set('shuffle', String(seed))
    const rows = await jsonOr<CatalogCard[] | null>(`${API}/feed?${qs}`, null)
    setOffline(rows === null)
    return rows || []
  }, [tab, feedId, query, me, seed])

  useEffect(() => {
    let alive = true
    setLoading(true)
    void page(0).then(rows => {
      if (!alive) return
      setItems(rows); setDone(rows.length < PAGE); setLoading(false)
      setRound(r => r + 1)   // the line starts over once the new videos are on screen
    })
    return () => { alive = false }
  }, [page])
  const reshuffle = () => setSeed(1 + Math.floor(Math.random() * 2 ** 31))
  const paused = stopped || hidden || showFeeds || loading || items.length > PAGE

  const more = async () => {
    setLoading(true)
    const rows = await page(items.length)
    setItems(xs => [...xs, ...rows]); setDone(rows.length < PAGE); setLoading(false)
  }

  const save = (vid: string) => setSaved(s => {
    const next = new Set(s)
    next.has(vid) ? next.delete(vid) : next.add(vid)
    try { localStorage.setItem('kedu.saved', JSON.stringify([...next])) } catch { /* private window */ }
    return next
  })

  const pick = (t: 'foryou' | 'trending' | 'feed', f = '') => { setTab(t); setFeedId(f) }
  const chip = (active: boolean, label: ReactNode, onClick: () => void, key: string) => (
    <button key={key} onClick={onClick} style={{ border: 'none', borderRadius: 999, padding: '8px 16px', fontSize: 15, cursor: 'pointer',
      whiteSpace: 'nowrap', background: active ? `${T.acc}24` : 'transparent', color: active ? T.acc : T.text, fontWeight: 650 }}>{label}</button>
  )

  return (
    <Shell T={T} theme={theme} setTheme={setTheme}>
      <div style={{ maxWidth: 1080, margin: '0 auto', padding: narrow ? '14px 16px 80px' : '18px 24px 80px' }}>
        <form onSubmit={e => { e.preventDefault(); setQuery(q.trim()) }} style={{ marginTop: 8 }}>
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search 53,000 lectures, talks and explainers"
            style={{ width: '100%', boxSizing: 'border-box', padding: '16px 22px', borderRadius: 999, border: `1px solid ${T.line}`,
              background: T.panel, color: T.text, fontSize: 17 }} />
        </form>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 16, flexWrap: narrow ? 'nowrap' : 'wrap', overflowX: 'auto' }}>
          <div style={{ display: 'flex', gap: 2, background: `${T.line}55`, borderRadius: 999, padding: 4 }}>
            {chip(tab === 'foryou' && !feedId, 'For you', () => pick('foryou'), 'fy')}
            {chip(tab === 'trending' && !feedId, 'Trending', () => pick('trending'), 'tr')}
            {chip(false, '+ Feeds', () => openFeeds(), 'fe')}
          </div>
          {mine.map(f => chip(feedId === f.id, f.name, () => pick('feed', f.id), f.id))}
        </div>

        {tab === 'foryou' && !feedId && !mine.length && !offline && (
          <div style={{ marginTop: 14, padding: '12px 16px', border: `1px dashed ${T.line}`, borderRadius: 14, color: T.sub, fontSize: 14,
            display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            Follow a few feeds and this page becomes yours. For now it shows the best of everything.
            <button onClick={() => openFeeds()} style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 999,
              padding: '6px 14px', fontWeight: 800, cursor: 'pointer' }}>pick feeds</button>
          </div>
        )}
        {query && <div style={{ marginTop: 12, color: T.muted, fontSize: 13.5 }}>
          results for “{query}” <button onClick={() => { setQ(''); setQuery('') }} style={{ background: 'none', border: 'none', color: T.acc, cursor: 'pointer' }}>clear</button>
        </div>}
        {offline && <div style={{ marginTop: 16, color: T.faint }}>The catalog API is offline (KEDU_CATALOG_DB_URL on the server).</div>}

        {!offline && items.length > 1 && (
          <ShuffleBar T={T} round={round} paused={paused} onTogglePause={() => setStopped(s => !s)} onDone={reshuffle} />
        )}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 18 }}>
          {items.map(v => <Card key={v.vid} T={T} v={v} narrow={narrow} saved={saved.has(v.vid)} onSave={save} />)}
          {!loading && !items.length && !offline && <div style={{ color: T.faint, padding: '30px 0' }}>Nothing here yet.</div>}
          {loading && <div style={{ color: T.faint, padding: '20px 0' }}>loading…</div>}
          {!loading && !done && items.length > 0 && (
            <button onClick={more} style={{ alignSelf: 'center', background: 'transparent', border: `1px solid ${T.line}`, color: T.text,
              borderRadius: 999, padding: '10px 22px', cursor: 'pointer' }}>more</button>
          )}
        </div>
      </div>
      {showFeeds && <Feeds T={T} me={me} narrow={narrow} onClose={closeFeeds} onChange={loadMine} />}
    </Shell>
  )
}
