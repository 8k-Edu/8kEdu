import type { ComponentType } from 'react'
import { useEffect, useMemo, useState } from 'react'
import type { Variants } from 'framer-motion'
import { motion } from 'framer-motion'
import { restore, signInGuest, signOut } from './supa.js'
import { RightRail } from './RightRail'
import { Lecture, specFromHash } from './lab'
import { AgentDashboard, PerfDashboard, RecursiveDashboard } from './dashboards'
import {
  ArtifactCarousel, AttentionField, HeroDrop, HowItWorks, MarketBG, TypeTitle, VideoCarousel,
} from './gallery'
import { ConceptPage, ExploreFeed, ExploreGuides, StudyGuide } from './views'
import Library from './Library'
import EmbedView from './EmbedView'
import About from './About'
import QualityPage from './QualityPage'
import AppShell from './Sidebar'
import { AnalyzeOwn } from './AnalyzeOwn'
import { KitStyles, P, SurfaceBar, go, mono, useTheme } from './surface'
import { widgetColor } from './widgets'
import { appRoot, isQualityPath, videoFromLocation } from './route.js'

type Theme = import('./surface').Theme
type Identity = import('./api-types').Identity
type Artifact = import('./api-types').Artifact
type PubFeedResponse = import('./api-types').PubFeedResponse
type PubVoteResponse = import('./api-types').PubVoteResponse
type GalleryVideo = import('./gallery').GalleryVideo
type OpenVideo = (id: string, role?: string | null) => void

interface AgentLibraryVideo {
  video_id: string
  title: string
  genre?: string
  widgets: number
  widget_kinds?: string[]
}

interface GalleryCategory {
  name: string
  icon: string
  videos: GalleryVideo[]
}

interface LectureProps {
  videoId: string
  role: string | null
}

interface AnalyzeOwnProps {
  T: Theme
  onOpen: OpenVideo
}

const DEFAULT_URL = 'https://www.youtube.com/watch?v=kCc8FmEb1nY' // Karpathy — Let's build GPT

// the showcase shelf — videos with pipeline data available, grouped by theme.
// `inside` = the real artifacts the agent produced from each (sneak peek).
const CATEGORIES: GalleryCategory[] = [
  {
    name: 'AI & STEM', icon: '🧠',
    videos: [
      { id: 'kCc8FmEb1nY', title: "Karpathy — Let's build GPT from scratch",
        inside: { count: '55 touchable moments', mix: [['#79c0ff', 17], ['#ffab70', 16], ['#b48eff', 11], ['#56d364', 10], ['#ff9bce', 1]],
          peek: [['57:11', 'Masked self-attention, live', '#ffab70'], ['106:38', 'GELU curve you can drag', '#56d364'], ['63:20', 'The tril trick — runnable numpy', '#ff9bce']] } },
    ],
  },
]
const VIDEOS = CATEGORIES.flatMap(c => c.videos.map(v => ({ ...v, tag: c.name })))

const MARKETS: [string, string, string, string, string, string, string, number, string][] = [
  ['student', '🎓', 'Students', '$400B', 'e-learning', '1.5B learners', 'tonight\'s lab, from tonight\'s lecture', .92, '#79c0ff'],
  ['teacher', '👩‍🏫', 'Teachers', '$160B', 'edtech tools', '85M educators', 'one-click decks, live in class', .55, '#ffab70'],
  ['creator', '✍️', 'Creators', '$250B', 'creator economy', '200M creators', 'one lecture → endless content', .72, '#ff9bce'],
  ['researcher', '🔬', 'Researchers', '$35B', 'research tools', '10M researchers', 'mint the widget you need', .3, '#b48eff'],
]

const GENRE_TO_CAT: Record<string, string> = { ai_stem: 'AI & STEM', how_to: 'How-To', real_estate: 'Real estate', finance: 'Fintech & markets', cooking: 'Cooking', fitness: 'Fitness', unknown: 'More' }
const CAT_ICON: Record<string, string> = { 'AI & STEM': '🧠', 'How-To': '🍳', 'Real estate': '🏠', 'Fintech & markets': '💰', 'Cooking': '🍜', 'Fitness': '🏋️', 'More': '✨' }
const FEED_SORTS: ('hot' | 'new')[] = ['hot', 'new']

function isLibraryResponse(value: unknown): value is { ok: true; videos: AgentLibraryVideo[] } {
  if (typeof value !== 'object' || value === null) return false
  const d = value as { ok?: unknown, videos?: unknown }
  return d.ok === true && Array.isArray(d.videos)
}

function errorText(value: unknown, fallback: string): string {
  if (typeof value === 'object' && value !== null) {
    const { error } = value as { error?: unknown }
    if (typeof error === 'string' && error) return error
  }
  return fallback
}

function mergeGallery(live: AgentLibraryVideo[] | null | undefined): GalleryCategory[] {
  const cats = CATEGORIES.map(c => ({ ...c, videos: [...c.videos] }))
  const byName: Record<string, GalleryCategory> = Object.fromEntries(cats.map(c => [c.name, c] as [string, GalleryCategory]))
  const seen = new Set(VIDEOS.map(v => v.id))
  for (const v of (live || [])) {
    if (seen.has(v.video_id)) continue
    seen.add(v.video_id)
    const name = (v.genre && GENRE_TO_CAT[v.genre]) || 'More'
    let cat: GalleryCategory | undefined = byName[name]
    if (!cat) { cat = { name, icon: CAT_ICON[name] || '✨', videos: [] }; byName[name] = cat; cats.push(cat) }
    const kinds = (v.widget_kinds || []).filter(Boolean)
    const mix: [string, number][] = kinds.length
      ? kinds.map(k => [widgetColor(k) || '#8ee23e', 1] as [string, number])
      : [['#8ee23e', 1]]
    cat.videos.push({
      id: v.video_id, title: v.title, agent: true,
      inside: {
        count: `${v.widgets} widget${v.widgets === 1 ? '' : 's'} · added by the curator`,
        mix,
        peek: [['new', 'freshly framed by Nemotron', '#8ee23e'], ['live', `${v.widgets} interactive widgets`, '#79c0ff']],
      },
    })
  }
  return cats
}

const parseVideoId = (url: string): string | null => {
  const m = url.match(/(?:v=|youtu\.be\/|embed\/)([\w-]{11})/) || url.match(/^([\w-]{11})$/)
  return m ? m[1] : null
}


interface LandingProps {
  onOpen: OpenVideo
}

function Landing({ onOpen }: LandingProps) {
  const [url, setUrl] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [T, theme, setTheme] = useTheme()
  const [live, setLive] = useState<AgentLibraryVideo[] | null>(null)
  useEffect(() => {
    fetch(P + '/agent/library').then(r => r.json()).then((raw) => {
      const body: unknown = raw
      if (isLibraryResponse(body)) setLive(body.videos)
    }).catch(() => {})
  }, [])
  const gallery = useMemo(() => mergeGallery(live), [live])
  // An idle visitor moves on to Explore after 10s. Any interaction (typing a link, asking the
  // assistant, scrolling the gallery) cancels it, and it happens once per tab, so someone who
  // comes back to Home on purpose is not bounced away again. replaceState keeps Back sane.
  useEffect(() => {
    const KEY = '8kedu-home-autojump'
    try { if (sessionStorage.getItem(KEY)) return } catch { /* storage blocked: still jump */ }
    const events = ['pointerdown', 'keydown', 'wheel', 'touchstart'] as const
    const cancel = () => {
      clearTimeout(timer)
      events.forEach(e => removeEventListener(e, cancel))
      try { sessionStorage.setItem(KEY, '1') } catch { /* ignore */ }
    }
    const timer = setTimeout(() => {
      cancel()
      history.replaceState({}, '', `${appRoot(location.pathname)}?view=explore`)
      dispatchEvent(new PopStateEvent('popstate'))
    }, 10_000)
    events.forEach(e => addEventListener(e, cancel, { passive: true }))
    return () => { clearTimeout(timer); events.forEach(e => removeEventListener(e, cancel)) }
  }, [])
  const submit = () => {
    const id = parseVideoId(url.trim())
    if (!id) { setErr('paste a YouTube link (or 11-char video id)'); return }
    // dropped a fresh video → the lecture auto-starts the agent on it (one-action demo)
    sessionStorage.setItem('8kedu-auto-process', id)
    onOpen(id)
  }
  const rise: Variants = { hide: { opacity: 0, y: 16 }, show: { opacity: 1, y: 0, transition: { type: 'spring', stiffness: 120, damping: 18 } } }
  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
      <KitStyles acc={T.acc} />
      {/* HERO */}
      <div style={{ position: 'relative', overflow: 'hidden', borderBottom: `1px solid ${T.line}` }}>
        <AttentionField light={T.field} />
        <div style={{ position: 'absolute', inset: 0, background: `radial-gradient(760px 360px at 50% 44%, transparent, ${T.solid}dd 80%)` }} />
        <motion.div style={{ position: 'relative', maxWidth: 940, margin: '0 auto', padding: '52px 24px 68px', textAlign: 'center' }}
          initial="hide" animate="show" variants={{ show: { transition: { staggerChildren: 0.09, delayChildren: 0.05 } } }}>
          <motion.div variants={rise} style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.24em', textTransform: 'uppercase', color: T.acc }}>
            <span className="edu-pulse">●</span>&nbsp; the resolution of understanding
          </motion.div>
          <motion.h1 variants={rise} style={{ fontSize: 'clamp(28px,4.4vw,46px)', lineHeight: 1.06, letterSpacing: '-.03em', margin: '12px auto 0', textWrap: 'balance', color: T.text, maxWidth: '26ch' }}>
            1 lecture, 8 ways to learn it. Understand <span style={{ color: T.acc }}>8× faster</span>.
          </motion.h1>
          <motion.p variants={rise} style={{ fontSize: 'clamp(14px,1.9vw,17px)', color: T.sub, margin: '10px auto 0', fontWeight: 600 }}>
            An autonomous agent watches any lecture — and makes it touchable.
          </motion.p>
          <motion.div variants={rise}><HeroDrop T={T} onOpen={onOpen} /></motion.div>
          <motion.div variants={rise} style={{ display: 'flex', gap: 10, maxWidth: 540, margin: '18px auto 0', position: 'relative', zIndex: 2 }}>
            <input className="edu-in" value={url} onChange={e => { setUrl(e.target.value); setErr(null) }}
              onKeyDown={e => e.key === 'Enter' && submit()} placeholder="drop a video to learn…"
              style={{ flex: 1, minWidth: 0, background: T.panel, color: T.text, border: `1px solid ${T.line}`, borderRadius: 12, padding: '15px 16px', fontSize: 15 }} />
            <motion.button className="edu-open" onClick={submit} whileTap={{ scale: 0.96 }}
              style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 12, padding: '15px 28px', fontSize: 15, fontWeight: 800, cursor: 'pointer', whiteSpace: 'nowrap' }}>
              learn →
            </motion.button>
          </motion.div>
          {err && <div style={{ color: '#e5484d', fontSize: 13, marginTop: 10 }}>{err}</div>}
        </motion.div>
      </div>

      <AnalyzeOwnView T={T} onOpen={onOpen} />

      {/* LOOK CLOSER — full-size artifact carousel */}
      <ArtifactCarousel T={T} />

      {/* WHO IT'S FOR — markets */}
      <div style={{ maxWidth: 940, margin: '0 auto', padding: '30px 24px 0' }}>
        <div style={{ textAlign: 'center' }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>who it's for</div>
          <TypeTitle text="Four markets. One engine." T={T} />
          <div style={{ color: T.muted, fontSize: 13.5 }}>every video analyzed once is cached for all — marginal cost per learner → 0</div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, marginTop: 18 }}>
          {MARKETS.map(([key, icon, title, big, label, pop, hook, arc, c], i) => (
            <motion.button key={key} onClick={() => onOpen('kCc8FmEb1nY', key)}
              initial={{ opacity: 0, y: 20 }} whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: '-40px' }}
              transition={{ delay: i * .08, type: 'spring', stiffness: 170, damping: 20 }}
              className="edu-card" whileHover={{ borderColor: c + '77' }}
              style={{ textAlign: 'left', background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14,
                padding: '16px 16px 14px', cursor: 'pointer', position: 'relative', overflow: 'hidden' }}>
              <MarketBG kind={key} color={c} />
              {/* market-share arc glyph */}
              <svg width="46" height="46" viewBox="0 0 46 46" style={{ position: 'absolute', top: 14, right: 12, opacity: .9, zIndex: 1 }}>
                <circle cx="23" cy="23" r="18" fill="none" stroke={T.line} strokeWidth="5" />
                <motion.circle cx="23" cy="23" r="18" fill="none" stroke={c} strokeWidth="5" strokeLinecap="round"
                  strokeDasharray={2 * Math.PI * 18}
                  initial={{ strokeDashoffset: 2 * Math.PI * 18 }}
                  whileInView={{ strokeDashoffset: 2 * Math.PI * 18 * (1 - arc) }}
                  viewport={{ once: true }} transition={{ delay: .3 + i * .1, duration: .9, ease: 'easeOut' }}
                  transform="rotate(-90 23 23)" />
              </svg>
              <span style={{ position: 'relative', zIndex: 1, display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span style={{ fontSize: 13, fontWeight: 700, color: T.muted }}>{icon} {title}</span>
                <span style={{ fontFamily: mono, fontSize: 'clamp(30px,3.4vw,38px)', fontWeight: 800, color: c, letterSpacing: '-.03em', lineHeight: 1.1, marginTop: 6 }}>{big}</span>
                <span style={{ fontFamily: mono, fontSize: 11, color: T.faint, textTransform: 'uppercase', letterSpacing: '.08em' }}>{label}</span>
                <span style={{ fontSize: 12.5, color: T.text, fontWeight: 650, marginTop: 10 }}>{pop}</span>
                <span style={{ fontSize: 11.5, color: T.muted }}>{hook}</span>
              </span>
            </motion.button>
          ))}
        </div>
      </div>

      {/* HOW IT WORKS */}
      <HowItWorks T={T} />

      {/* BODY */}
      <div style={{ maxWidth: 940, margin: '0 auto', padding: '44px 24px 80px', display: 'flex', flexDirection: 'column', gap: 18 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ fontFamily: mono, color: T.faint, fontSize: 12, textTransform: 'uppercase', letterSpacing: '.14em', textAlign: 'center' }}>
            ready to touch — any topic, not just code
          </div>
          {gallery.map((cat, ci) => (
            <motion.div key={cat.name}
              initial={{ opacity: 0, y: 30 }} whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: '-60px' }}
              transition={{ type: 'spring', stiffness: 120, damping: 20, delay: ci * .06 }}>
              <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'center', gap: 8, marginBottom: 2 }}>
                <span style={{ fontSize: 15, fontWeight: 700, color: T.text }}>{cat.icon} {cat.name}</span>
                <span style={{ fontSize: 11.5, color: T.faint }}>{cat.videos.length} lecture{cat.videos.length > 1 ? 's' : ''}</span>
              </div>
              <VideoCarousel T={T} onOpen={onOpen} vids={cat.videos.map(v => ({ ...v, tag: cat.name }))} />
            </motion.div>
          ))}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, padding: '18px 0 4px' }}>
          <div style={{ color: T.sub, fontSize: 14.5, textAlign: 'center', maxWidth: '46ch' }}>
            Every lecture above also reads as a study guide — skim the grounded moments before you watch.
          </div>
          <button onClick={() => go('view=explore')} className="edu-open"
            style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 999,
              padding: '12px 26px', fontSize: 14.5, fontWeight: 800, cursor: 'pointer' }}>
            explore every lecture →
          </button>
        </div>

        <div style={{ color: T.faint, fontSize: 12, fontFamily: mono }}>
          yt-dlp → keyframes → Nemotron Omni → spec JSON → live widgets · python in-browser via pyodide · remix = a URL
          <br />
          Inference supported by <a href="https://bf16.ai" target="_blank" rel="noopener" style={{ color: T.acc }}>bf16.ai</a>
        </div>
      </div>
      <RightRail T={T} />
    </AppShell>
  )
}

// ————— R2: Community — the remix network —————
interface CommunityViewProps {
  onExit: () => void
  onOpen: OpenVideo
}

function CommunityView({ onExit, onOpen }: CommunityViewProps) {
  const [T, theme, setTheme] = useTheme()
  const [sort, setSort] = useState<'hot' | 'new'>('hot')
  const [items, setItems] = useState<Artifact[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [me, setMe] = useState<Identity | null>(null)
  const [authBusy, setAuthBusy] = useState(false)
  useEffect(() => { void restore().then(setMe) }, [])
  const login = async () => { setAuthBusy(true); try { setMe(await signInGuest()) } finally { setAuthBusy(false) } }
  const logout = async () => { await signOut(); setMe(null) }
  const load = async (s?: 'hot' | 'new') => {
    try {
      const r = await fetch(P + `/pub/feed?sort=${s ?? sort}`)
      const d = await r.json() as PubFeedResponse
      if (d.ok) { setItems(d.items); setErr(null) } else setErr(d.error)
    } catch { setErr('agent api offline — start agent/api.py') }
  }
  useEffect(() => { void load() }, [sort])
  const setVotes = (id: number, n: number) => setItems(x => x.map(a => a.id === id ? { ...a, votes: n } : a))
  const upvoteVia = async (id: number, voter: Identity | null) => {
    const r = await fetch(P + '/pub/vote', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(voter?.token ? { Authorization: `Bearer ${voter.token}` } : {}),
      },
      body: JSON.stringify({ artifact_id: id, voter: voter?.uid || `me-${Math.floor(Date.now() / 1)}` }),
    })
    const d = await r.json() as PubVoteResponse
    if (d.ok) setVotes(id, d.votes)
  }
  const upvote = async (id: number) => {
    let voter = me
    if (!voter) {
      setAuthBusy(true)
      try { voter = await signInGuest(); setMe(voter) } finally { setAuthBusy(false) }
    }
    if (voter.client && voter.mode === 'cloud') {
      try {
        const { error } = await voter.client.from('votes').insert({ artifact_id: id, voter: voter.uid })
        if (error && error.code !== '23505') return upvoteVia(id, voter)
        const { count } = await voter.client.from('votes').select('*', { count: 'exact', head: true }).eq('artifact_id', id)
        if (typeof count === 'number') setVotes(id, count)
        return
      } catch { return upvoteVia(id, voter) }
    }
    try { await upvoteVia(id, voter) } catch {}
  }
  const remix = async (id: number) => {
    try {
      await fetch(P + '/pub/fork', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(me?.token ? { Authorization: `Bearer ${me.token}` } : {}),
        },
        body: JSON.stringify({ artifact_id: id }),
      })
      void load()
    } catch {}
  }
  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <KitStyles acc={T.acc} />
      <div style={{ maxWidth: 1080, margin: '0 auto', padding: '18px 24px 70px' }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb="community"
          right={me ? (
            <button onClick={logout} title={`${me.mode === 'cloud' ? 'signed in (cloud identity)' : 'guest — enable Supabase anonymous sign-ins for cloud identity'} · click to sign out`}
              style={{ display: 'flex', alignItems: 'center', gap: 7, background: T.panel, border: `1px solid ${T.line}`, color: T.text, borderRadius: 999, padding: '5px 12px 5px 6px', fontSize: 13, cursor: 'pointer' }}>
              <span style={{ width: 22, height: 22, borderRadius: 11, background: T.acc, color: T.accText, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 11, fontWeight: 800 }}>{me.handle.replace('guest-', '')[0]?.toUpperCase() || 'G'}</span>
              <span style={{ fontFamily: mono, fontSize: 12 }}>{me.handle}</span>
              <span title={me.mode === 'cloud' ? 'cloud identity' : 'local guest'} style={{ fontSize: 11 }}>{me.mode === 'cloud' ? '☁' : '🕶'}</span>
            </button>
          ) : (
            <button onClick={login} disabled={authBusy}
              style={{ background: T.acc, border: 'none', color: T.accText, borderRadius: 999, padding: '7px 16px', fontSize: 13, fontWeight: 700, cursor: authBusy ? 'default' : 'pointer', opacity: authBusy ? .6 : 1 }}>
              {authBusy ? 'signing in…' : 'Sign in as guest'}
            </button>
          )} />

        <div style={{ marginTop: 26, textAlign: 'center' }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>the remix network</div>
          <h1 style={{ fontSize: 'clamp(26px,4vw,42px)', letterSpacing: '-.03em', margin: '8px 0 0', textWrap: 'balance' }}>Every artifact is a remix waiting to happen.</h1>
          <p style={{ color: T.sub, fontSize: 15, marginTop: 8 }}>learners publish what the agent made · upvote the best · fork any of it into your own</p>
          <div style={{ display: 'inline-flex', gap: 4, marginTop: 16, background: T.panel, border: `1px solid ${T.line}`, borderRadius: 999, padding: 4 }}>
            {FEED_SORTS.map(s => (
              <button key={s} onClick={() => setSort(s)} style={{ background: sort === s ? T.acc : 'transparent', color: sort === s ? T.accText : T.muted, border: 'none', borderRadius: 999, padding: '6px 18px', fontSize: 13, fontWeight: 700, cursor: 'pointer', textTransform: 'capitalize' }}>{s === 'hot' ? '🔥 hot' : '🆕 new'}</button>
            ))}
          </div>
        </div>

        {err && <div style={{ color: '#e5484d', fontSize: 13, marginTop: 16, textAlign: 'center' }}>{err}</div>}

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(260px,1fr))', gap: 14, marginTop: 26 }}>
          {items.map((a, i) => {
            // the avatar and "open" button print near-black on `tint`, so it stays light in
            // both themes — T.muted would go dark-olive under the light palette.
            const tint = widgetColor(a.widget) || '#8b9682'
            return (
              <motion.div key={a.id} initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * .04, .4) }}
                className="edu-card" style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
                {/* thumbnail band tinted by widget type */}
                <div style={{ position: 'relative', height: 96, background: `linear-gradient(135deg, ${tint}22, ${tint}05)`, borderBottom: `1px solid ${T.line}`, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <img src={`https://i.ytimg.com/vi/${a.video_id}/mqdefault.jpg`} alt="" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', opacity: .28 }} />
                  <span style={{ position: 'relative', fontFamily: mono, fontSize: 11, fontWeight: 700, color: tint, background: '#0009', border: `1px solid ${tint}55`, borderRadius: 6, padding: '4px 10px', textTransform: 'uppercase', letterSpacing: '.06em' }}>{a.widget}</span>
                  {a.remixed_from && <span style={{ position: 'absolute', top: 8, right: 8, fontFamily: mono, fontSize: 9, color: T.text, background: '#0009', borderRadius: 5, padding: '2px 7px' }}>⑃ remix</span>}
                </div>
                <div style={{ padding: '12px 13px 13px', display: 'flex', flexDirection: 'column', gap: 8, flex: 1 }}>
                  <div style={{ fontSize: 13.5, fontWeight: 650, color: T.text, lineHeight: 1.35, minHeight: 36 }}>{a.title}</div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontFamily: mono, fontSize: 11, color: T.faint }}>
                    <span style={{ width: 18, height: 18, borderRadius: 9, background: tint, color: '#0a0d08', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 10, fontWeight: 800 }}>{a.owner[0].toUpperCase()}</span>
                    by {a.owner}
                  </div>
                  <div style={{ display: 'flex', gap: 6, marginTop: 'auto' }}>
                    <button onClick={() => upvote(a.id)} style={{ display: 'flex', alignItems: 'center', gap: 5, background: T.bg, border: `1px solid ${T.line}`, color: T.text, borderRadius: 8, padding: '7px 11px', fontSize: 12.5, fontWeight: 700, cursor: 'pointer' }}>▲ {a.votes}</button>
                    <button onClick={() => remix(a.id)} style={{ flex: 1, background: T.bg, border: `1px solid ${T.line}`, color: T.text, borderRadius: 8, padding: '7px', fontSize: 12.5, fontWeight: 600, cursor: 'pointer' }}>⑃ remix</button>
                    <button onClick={() => onOpen(a.video_id)} style={{ background: tint, border: 'none', color: '#0a0d08', borderRadius: 8, padding: '7px 12px', fontSize: 12.5, fontWeight: 800, cursor: 'pointer' }}>open</button>
                  </div>
                </div>
              </motion.div>
            )
          })}
        </div>
        {!items.length && !err && <div style={{ color: T.faint, textAlign: 'center', marginTop: 40 }}>no public artifacts yet</div>}
        <div style={{ textAlign: 'center', marginTop: 26, fontFamily: mono, fontSize: 12, color: T.faint }}>
          a remix is just a URL · publish is one tap · <span style={{ color: T.muted }}>{me ? (me.mode === 'cloud' ? `signed in · one vote each (RLS) · ${me.handle}` : `guest · ${me.handle} · enable Supabase anonymous sign-ins for cloud identity`) : 'sign in to vote'}</span>
        </div>
      </div>
    </div>
  )
}

// ————— R1: Learn — dynamic curriculum, Duolingo-style —————
interface LearnPathVideo {
  id: string
  title: string
}

interface LearnPath {
  id: number
  label: string
  rationale: string
  video_ids: string[]
  videos: LearnPathVideo[]
  est_minutes: number
}

interface LearnProposal {
  goal_id: number
  subject: string
  titles: Record<string, string>
  paths: LearnPath[]
}

interface LearnUnit {
  video_id: string
  title: string
  widgets: number
}

interface LearnCourse {
  units: LearnUnit[]
}

function isLearnPath(value: unknown): value is LearnPath {
  if (typeof value !== 'object' || value === null) return false
  const p = value as { id?: unknown, label?: unknown, rationale?: unknown, video_ids?: unknown, videos?: unknown, est_minutes?: unknown }
  return typeof p.id === 'number' && typeof p.label === 'string' && typeof p.rationale === 'string'
    && Array.isArray(p.video_ids) && Array.isArray(p.videos) && typeof p.est_minutes === 'number'
}

function isLearnProposal(value: unknown): value is LearnProposal {
  if (typeof value !== 'object' || value === null) return false
  const p = value as { ok?: unknown, goal_id?: unknown, subject?: unknown, titles?: unknown, paths?: unknown }
  return p.ok === true && typeof p.goal_id === 'number' && typeof p.subject === 'string'
    && typeof p.titles === 'object' && p.titles !== null && !Array.isArray(p.titles)
    && Array.isArray(p.paths) && p.paths.every(isLearnPath)
}

function isLearnUnit(value: unknown): value is LearnUnit {
  if (typeof value !== 'object' || value === null) return false
  const u = value as { video_id?: unknown, title?: unknown, widgets?: unknown }
  return typeof u.video_id === 'string' && typeof u.title === 'string' && typeof u.widgets === 'number'
}

function isLearnCourse(value: unknown): value is LearnCourse {
  if (typeof value !== 'object' || value === null) return false
  const c = value as { ok?: unknown, units?: unknown }
  return c.ok === true && Array.isArray(c.units) && c.units.every(isLearnUnit)
}

interface LearnViewProps {
  onExit: () => void
  onOpen: OpenVideo
}

function LearnView({ onExit, onOpen }: LearnViewProps) {
  const [T, theme, setTheme] = useTheme()
  const [stage, setStage] = useState<'intake' | 'paths' | 'course'>('intake')
  const [subject, setSubject] = useState('')
  const [kind, setKind] = useState('subject')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [proposal, setProposal] = useState<LearnProposal | null>(null)
  const [course, setCourse] = useState<LearnCourse | null>(null)

  const SUGGEST = ['Reinforcement Learning', 'Deep Learning', 'How to buy my first house', 'How to make sourdough']

  const propose = async (subj?: string) => {
    const s = (subj ?? subject).trim()
    if (!s) { setErr('type a subject'); return }
    setSubject(s); setBusy(true); setErr(null)
    try {
      const r = await fetch(P + '/agent/learn/propose', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ subject: s, kind }) })
      const d: unknown = await r.json()
      if (!isLearnProposal(d)) { setErr(errorText(d, 'propose failed')); setBusy(false); return }
      setProposal(d); setStage('paths')
    } catch { setErr('agent api offline — start agent/api.py') }
    setBusy(false)
  }
  const choose = async (path_id: number) => {
    if (!proposal) return
    setBusy(true)
    try {
      const r = await fetch(P + '/agent/learn/choose', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ goal_id: proposal.goal_id, path_id, titles: proposal.titles }) })
      const d: unknown = await r.json()
      if (!isLearnCourse(d)) { setErr(errorText(d, 'choose failed')); setBusy(false); return }
      setCourse(d); setStage('course')
    } catch { setErr('choose failed') }
    setBusy(false)
  }

  const topbar = <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit} crumb="learn" />

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <KitStyles acc={T.acc} />
      <div style={{ maxWidth: 900, margin: '0 auto', padding: '18px 24px 70px' }}>
        {topbar}

        {stage === 'intake' && (
          <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} style={{ marginTop: 64, textAlign: 'center' }}>
            <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>learn anything</div>
            <h1 style={{ fontSize: 'clamp(30px,5vw,52px)', letterSpacing: '-.03em', margin: '12px auto 0', textWrap: 'balance', maxWidth: '18ch' }}>What do you want to learn?</h1>
            <p style={{ color: T.sub, fontSize: 16, marginTop: 10 }}>the agent finds the videos, sequences a course, makes every step touchable.</p>
            <div style={{ display: 'flex', gap: 8, justifyContent: 'center', marginTop: 20, flexWrap: 'wrap' }}>
              {[['subject', 'a subject'], ['concept', 'a concept'], ['how-to', 'a how-to']].map(([k, lbl]) => (
                <button key={k} onClick={() => setKind(k)} style={{ background: kind === k ? T.acc : T.panel, color: kind === k ? T.accText : T.text, border: `1px solid ${kind === k ? T.acc : T.line}`, borderRadius: 999, padding: '7px 16px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>{lbl}</button>
              ))}
            </div>
            <div style={{ display: 'flex', gap: 10, maxWidth: 560, margin: '16px auto 0' }}>
              <input className="edu-in" value={subject} onChange={e => { setSubject(e.target.value); setErr(null) }} onKeyDown={e => e.key === 'Enter' && propose()}
                placeholder="e.g. Reinforcement Learning" autoFocus
                style={{ flex: 1, minWidth: 0, background: T.panel, color: T.text, border: `1px solid ${T.line}`, borderRadius: 12, padding: '15px 16px', fontSize: 15 }} />
              <motion.button onClick={() => propose()} whileTap={{ scale: .96 }} disabled={busy}
                style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 12, padding: '15px 26px', fontSize: 15, fontWeight: 800, cursor: busy ? 'wait' : 'pointer', whiteSpace: 'nowrap', opacity: busy ? .6 : 1 }}>
                {busy ? 'finding…' : 'build my course →'}
              </motion.button>
            </div>
            {err && <div style={{ color: '#e5484d', fontSize: 13, marginTop: 10 }}>{err}</div>}
            <div style={{ display: 'flex', gap: 8, justifyContent: 'center', marginTop: 22, flexWrap: 'wrap' }}>
              {SUGGEST.map(s => (
                <button key={s} onClick={() => propose(s)} style={{ background: 'transparent', color: T.muted, border: `1px dashed ${T.line}`, borderRadius: 999, padding: '6px 14px', fontSize: 12.5, cursor: 'pointer' }}>{s}</button>
              ))}
            </div>
          </motion.div>
        )}

        {stage === 'paths' && proposal && (
          <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} style={{ marginTop: 40 }}>
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>the agent found {proposal.paths.reduce((m, p) => Math.max(m, p.video_ids.length), 0)} videos · pick a path</div>
              <h1 style={{ fontSize: 'clamp(24px,3.6vw,36px)', letterSpacing: '-.03em', margin: '10px 0 0', textWrap: 'balance' }}>Your course for “{proposal.subject}”</h1>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))', gap: 14, marginTop: 24 }}>
              {proposal.paths.map((p, i) => (
                <motion.div key={p.id} initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * .1 }}
                  className="edu-card" style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 18, display: 'flex', flexDirection: 'column' }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
                    <span style={{ fontSize: 18, fontWeight: 750 }}>{p.label}</span>
                    <span style={{ fontFamily: mono, fontSize: 11, color: T.faint }}>{p.video_ids.length} videos · ~{Math.round(p.est_minutes / 60 * 10) / 10}h</span>
                  </div>
                  <div style={{ color: T.muted, fontSize: 13, marginTop: 6, lineHeight: 1.5 }}>{p.rationale}</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 12 }}>
                    {p.videos.map((v, j) => (
                      <div key={v.id} style={{ display: 'flex', gap: 9, alignItems: 'center' }}>
                        <span style={{ fontFamily: mono, fontSize: 10, color: T.faint, width: 16 }}>{String(j + 1).padStart(2, '0')}</span>
                        <img src={`https://i.ytimg.com/vi/${v.id}/default.jpg`} alt="" style={{ width: 44, height: 26, objectFit: 'cover', borderRadius: 4, flexShrink: 0 }} />
                        <span style={{ fontSize: 12, color: T.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{v.title}</span>
                      </div>
                    ))}
                  </div>
                  <motion.button onClick={() => choose(p.id)} whileTap={{ scale: .97 }} disabled={busy}
                    style={{ marginTop: 16, background: T.acc, color: T.accText, border: 'none', borderRadius: 10, padding: '12px', fontSize: 14, fontWeight: 800, cursor: busy ? 'wait' : 'pointer', opacity: busy ? .6 : 1 }}>
                    start this path →
                  </motion.button>
                </motion.div>
              ))}
            </div>
            <div style={{ textAlign: 'center', marginTop: 16 }}>
              <button onClick={() => setStage('intake')} style={{ background: 'none', border: 'none', color: T.muted, fontSize: 13, cursor: 'pointer', textDecoration: 'underline' }}>← different subject</button>
            </div>
          </motion.div>
        )}

        {stage === 'course' && proposal && course && (
          <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} style={{ marginTop: 40 }}>
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>your course · {course.units.length} units</div>
              <h1 style={{ fontSize: 'clamp(24px,3.6vw,36px)', letterSpacing: '-.03em', margin: '10px 0 4px', textWrap: 'balance' }}>“{proposal.subject}” — built for you</h1>
              <p style={{ color: T.muted, fontSize: 13.5 }}>the agent processes each unit into touchable widgets · complete one to unlock the next</p>
            </div>
            {/* Duolingo-style unit spine */}
            <div style={{ maxWidth: 560, margin: '30px auto 0', position: 'relative' }}>
              {course.units.map((u, i) => {
                const unlocked = i === 0 || (course.units[i - 1]?.widgets ?? 0) > 0
                const ready = u.widgets > 0
                return (
                  <motion.div key={u.video_id} initial={{ opacity: 0, x: i % 2 ? 30 : -30 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: i * .12, type: 'spring', stiffness: 140, damping: 18 }}
                    style={{ display: 'flex', justifyContent: i % 2 ? 'flex-end' : 'flex-start', marginBottom: 14 }}>
                    <button disabled={!unlocked}
                      onClick={() => {
                        if (!unlocked) return
                        // unprocessed but unlocked → open the lecture and auto-start the agent on it
                        if (!ready) sessionStorage.setItem('8kedu-auto-process', u.video_id)
                        onOpen(u.video_id)
                      }}
                      style={{ display: 'flex', gap: 12, alignItems: 'center', width: 'min(420px,86%)', textAlign: 'left',
                        background: T.panel, border: `1px solid ${ready ? T.acc + '66' : T.line}`, borderRadius: 16, padding: 12,
                        cursor: unlocked ? 'pointer' : 'default', opacity: unlocked ? 1 : .5 }}>
                      <span style={{ width: 42, height: 42, borderRadius: 999, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
                        fontSize: 18, fontWeight: 800, background: ready ? T.acc : T.line, color: ready ? T.accText : T.faint }}>
                        {ready ? '▶' : (unlocked ? i + 1 : '🔒')}
                      </span>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontSize: 13.5, fontWeight: 650, color: T.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{u.title}</div>
                        <div style={{ fontFamily: mono, fontSize: 10.5, color: ready ? '#56d364' : T.faint, marginTop: 2 }}>
                          {ready ? `✓ ${u.widgets} widgets ready — tap to learn` : (unlocked ? '⚡ tap to process now — agent ingests + mints widgets' : 'locked')}
                        </div>
                      </div>
                    </button>
                  </motion.div>
                )
              })}
            </div>
            <div style={{ textAlign: 'center', marginTop: 20, fontFamily: mono, fontSize: 12, color: T.faint }}>
              processing runs on the agent's heartbeat · <a href="?view=agent" style={{ color: T.acc }}>watch it live →</a>
            </div>
          </motion.div>
        )}
      </div>
    </div>
  )
}


const LectureView: ComponentType<LectureProps> = Lecture
const AnalyzeOwnView: ComponentType<AnalyzeOwnProps> = AnalyzeOwn

export default function App() {
  const [view, setView] = useState<string | null>(() => new URLSearchParams(location.search).get('view'))
  const [videoId, setVideoId] = useState<string | null>(() => {
    const linked = videoFromLocation(location.pathname, location.search)
    if (linked) return linked
    if (isQualityPath(location.pathname)) return null
    return specFromHash() ? parseVideoId(DEFAULT_URL) : null // remix links open the default lecture
  })
  const [role, setRole] = useState<string | null>(() => new URLSearchParams(location.search).get('role'))
  const [conceptSlug, setConceptSlug] = useState<string | undefined>(() => new URLSearchParams(location.search).get('c') ?? undefined)
  const [pathname, setPathname] = useState(() => location.pathname)
  const open = (id: string, r?: string | null) => {
    history.pushState({}, '', `${appRoot(location.pathname)}?v=${id}${r ? `&role=${r}` : ''}`)
    setView(null)   // leave community/learn so the lesson actually renders
    setVideoId(id)
    setRole(r ?? null)
    setConceptSlug(undefined)
    setPathname(location.pathname)
  }
  useEffect(() => {
    const sync = () => {
      const p = new URLSearchParams(location.search)
      setVideoId(videoFromLocation(location.pathname, location.search))
      setRole(p.get('role'))
      setView(p.get('view'))
      setConceptSlug(p.get('c') ?? undefined)
      setPathname(location.pathname)
    }
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])
  useEffect(() => { window.scrollTo(0, 0) }, [view, videoId, conceptSlug, pathname])
  const exitView = () => {
    history.pushState({}, '', appRoot(location.pathname))
    setView(null)
    setVideoId(null)
    setRole(null)
    setConceptSlug(undefined)
    setPathname(location.pathname)
  }
  if (view === 'agent') return <AgentDashboard onExit={exitView} />
  if (view === 'graph') return <RecursiveDashboard onExit={exitView} />
  if (view === 'perf') return <PerfDashboard onExit={exitView} />
  if (view === 'learn') return <LearnView onExit={exitView} onOpen={open} />
  if (view === 'community') return <CommunityView onExit={exitView} onOpen={open} />
  if (view === 'study') return <StudyGuide key={videoId} videoId={videoId || 'kCc8FmEb1nY'} onExit={exitView} />
  if (view === 'explore') return <ExploreFeed />
  if (view === 'guides') return <ExploreGuides />
  if (view === 'library') return <Library />
  if (view === 'about') return <About />
  if (view === 'concept') return <ConceptPage slug={conceptSlug} onExit={exitView} />
  if (view === 'embed') return <EmbedView />
  if (view === 'quality' || isQualityPath(pathname)) return <QualityPage key={videoId || 'quality'} videoId={videoId} />
  return videoId ? <LectureView key={`${videoId}-${role}`} videoId={videoId} role={role} /> : <Landing onOpen={open} />
}
