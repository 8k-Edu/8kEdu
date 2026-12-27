import type { ReactNode } from 'react'
import { Suspense, lazy, useEffect, useState } from 'react'
import { specFromHash } from './remix.js'
import { appRoot, isQualityPath, videoFromLocation } from './route.js'

const Landing = lazy(() => import('./Home').then(m => ({ default: m.Landing })))
const CommunityView = lazy(() => import('./Home').then(m => ({ default: m.CommunityView })))
const LearnView = lazy(() => import('./Home').then(m => ({ default: m.LearnView })))
const LectureView = lazy(() => import('./lab').then(m => ({ default: m.Lecture })))
const AgentDashboard = lazy(() => import('./dashboards').then(m => ({ default: m.AgentDashboard })))
const RecursiveDashboard = lazy(() => import('./dashboards').then(m => ({ default: m.RecursiveDashboard })))
const PerfDashboard = lazy(() => import('./dashboards').then(m => ({ default: m.PerfDashboard })))
const StudyGuide = lazy(() => import('./StudyGuidePage'))
const ExploreFeed = lazy(() => import('./ExploreFeed'))
const ExploreGuides = lazy(() => import('./ExploreGuides'))
const Library = lazy(() => import('./Library'))
const About = lazy(() => import('./About'))
const ConceptPage = lazy(() => import('./ConceptPage'))
const EmbedView = lazy(() => import('./EmbedView'))
const QualityPage = lazy(() => import('./QualityPage'))

const DEFAULT_URL = 'https://www.youtube.com/watch?v=kCc8FmEb1nY'

const parseVideoId = (url: string): string | null => {
  const m = url.match(/(?:v=|youtu\.be\/|embed\/)([\w-]{11})/) || url.match(/^([\w-]{11})$/)
  return m ? m[1] : null
}

const loading = <div style={{ padding: 24, color: '#8b9682', fontSize: 13 }}>loading…</div>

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
  let page: ReactNode
  if (view === 'agent') page = <AgentDashboard onExit={exitView} />
  else if (view === 'graph') page = <RecursiveDashboard onExit={exitView} />
  else if (view === 'perf') page = <PerfDashboard onExit={exitView} />
  else if (view === 'learn') page = <LearnView onExit={exitView} onOpen={open} />
  else if (view === 'community') page = <CommunityView onExit={exitView} onOpen={open} />
  else if (view === 'study') page = <StudyGuide key={videoId} videoId={videoId || 'kCc8FmEb1nY'} onExit={exitView} />
  else if (view === 'explore') page = <ExploreFeed />
  else if (view === 'guides') page = <ExploreGuides />
  else if (view === 'library') page = <Library />
  else if (view === 'about') page = <About />
  else if (view === 'concept') page = <ConceptPage slug={conceptSlug} onExit={exitView} />
  else if (view === 'embed') page = <EmbedView />
  else if (view === 'quality' || isQualityPath(pathname)) page = <QualityPage key={videoId || 'quality'} videoId={videoId} />
  else page = videoId ? <LectureView key={`${videoId}-${role}`} videoId={videoId} role={role} /> : <Landing onOpen={open} />
  return <Suspense fallback={loading}>{page}</Suspense>
}
