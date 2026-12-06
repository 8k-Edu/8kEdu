// @ts-check
import React, { useEffect, useMemo, useState } from 'react'
import { RightRail } from './RightRail.jsx'
import AppShell from './Sidebar.jsx'
import { buildConceptIndex, liveConcepts } from './studyguide.js'
import {
  CATALOG, KIND_COLOR, P, Pill, formatTimelineTime, go, jsonOr, mono, thumb, useNarrow, useTheme, videoData,
} from './surface.jsx'

/** @typedef {import('./surface.jsx').Theme} Theme */
/** @typedef {import('./surface.jsx').VideoData} VideoData */
/** @typedef {import('./api-types').Concept} Concept */
/** @typedef {import('./api-types').PubFeedResponse} PubFeedResponse */
/** @typedef {import('./api-types').PubVoteResponse} PubVoteResponse */

/**
 * @typedef {object} Summary
 * @property {number} count
 * @property {[string, number][]} kinds
 * @property {string} blurb
 * @property {number} span
 */

/**
 * @typedef {object} GuideItem
 * @property {string} id
 * @property {string} title
 * @property {string} [channel]
 * @property {string} [tag]
 * @property {VideoData} data
 * @property {Summary} stats
 * @property {Concept[]} concepts
 */

/**
 * @typedef {object} VoteEntry
 * @property {number} count
 * @property {number} artifactId
 */

/**
 * @typedef {object} LibraryVideo
 * @property {string} video_id
 * @property {string} [title]
 * @property {string} [channel]
 * @property {string} [genre]
 */

/**
 * @typedef {object} LibraryResponse
 * @property {boolean} [ok]
 * @property {LibraryVideo[]} [videos]
 */

/** @type {React.ComponentType<{ T: Theme }>} */
const RightRailChecked = /** @type {React.ComponentType<{ T: Theme }>} */ (
  /** @type {unknown} */ (RightRail))

/** @param {Concept[]} concepts @returns {Summary} */
const summarise = (concepts) => {
  const live = liveConcepts(concepts)
  /** @type {Record<string, number>} */
  const kinds = {}
  for (const c of live) kinds[c.widget ?? ''] = (kinds[c.widget ?? ''] || 0) + 1
  return {
    count: live.length,
    kinds: Object.entries(kinds).sort((a, b) => b[1] - a[1]),
    blurb: live.find(c => c.explanation)?.explanation || '',
    span: live.length ? live[live.length - 1].time : 0,
  }
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {GuideItem} props.item
 * @param {VoteEntry} [props.votes]
 * @param {(item: GuideItem) => void} props.onVote
 * @param {boolean} props.narrow
 */
function Card({ T, item, votes, onVote, narrow }) {
  const s = item.stats
  return (
    <article style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 16,
      display: 'grid', gridTemplateColumns: narrow ? '48px minmax(0,1fr)' : '48px minmax(0,1fr) 168px', gap: 14, alignItems: 'start' }}>
      <button onClick={() => onVote(item)} disabled={!votes}
        title={votes ? 'upvote' : 'community API offline — start agent/api.py'}
        style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2, padding: '6px 0',
          background: 'transparent', border: `1px solid ${T.line}`, borderRadius: 9,
          color: votes?.count ? T.acc : T.faint, cursor: votes ? 'pointer' : 'not-allowed' }}>
        <span style={{ fontSize: 13 }}>▲</span>
        <span style={{ fontFamily: mono, fontSize: 12, fontWeight: 700 }}>{votes?.count ?? '—'}</span>
      </button>

      <div style={{ minWidth: 0 }}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 7 }}>
          <Pill T={T} color={T.acc}>{item.channel || 'unknown teacher'}</Pill>
          {item.tag && <Pill T={T}>{item.tag}</Pill>}
          <span title="last grounded moment" style={{ fontFamily: mono, fontSize: 11, color: T.faint }}>
            grounded to {formatTimelineTime(s.span)}
          </span>
        </div>
        <button onClick={() => go(`view=study&v=${item.id}`)}
          style={{ background: 'none', border: 'none', padding: 0, textAlign: 'left', cursor: 'pointer' }}>
          <h2 style={{ fontSize: 17, fontWeight: 740, letterSpacing: '-.02em', margin: 0, color: T.text }}>{item.title}</h2>
        </button>
        <p style={{ fontSize: 13.5, lineHeight: 1.6, color: T.sub, margin: '7px 0 0' }}>
          {s.blurb || 'pipeline data is present but no explanation was grounded for this lecture.'}
        </p>
        <div style={{ display: 'flex', gap: 7, alignItems: 'center', flexWrap: 'wrap', marginTop: 10 }}>
          <span style={{ fontFamily: mono, fontSize: 11.5, fontWeight: 700, color: T.text }}>{s.count} live widgets</span>
          {s.kinds.map(([k, n]) => <Pill key={k} T={T} color={KIND_COLOR[k]}>{k} {n}</Pill>)}
        </div>
        <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
          <button onClick={() => go(`view=study&v=${item.id}`)} style={{ background: T.acc, color: T.accText,
            border: 'none', borderRadius: 999, padding: '6px 14px', fontSize: 12.5, fontWeight: 800, cursor: 'pointer' }}>
            study guide →
          </button>
          <button onClick={() => go(`v=${item.id}`)} style={{ background: 'transparent', border: `1px solid ${T.line}`,
            color: T.text, borderRadius: 999, padding: '6px 14px', fontSize: 12.5, cursor: 'pointer' }}>
            open the lab
          </button>
        </div>
      </div>

      {!narrow && (
        <button onClick={() => go(`view=study&v=${item.id}`)}
          style={{ padding: 0, border: `1px solid ${T.line}`, borderRadius: 10, overflow: 'hidden', cursor: 'pointer', background: 'none' }}>
          <img src={thumb(item.id)} alt="" style={{ width: '100%', display: 'block' }} />
        </button>
      )}
    </article>
  )
}

export default function ExploreGuides() {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const [items, setItems] = useState(/** @type {GuideItem[]} */ ([]))
  const [votes, setVotes] = useState(/** @type {Record<string, VoteEntry>} */ ({}))
  const [live, setLive] = useState(/** @type {number | null} */ (null))
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let alive = true
    const boot = async () => {
      const lib = await jsonOr(`${P}/agent/library`, /** @type {LibraryResponse | null} */ (null))
      const extra = (lib?.videos || []).filter(v => !CATALOG.some(c => c.id === v.video_id))
        .map(v => ({ id: v.video_id, title: v.title || v.video_id, channel: v.channel || '', tag: v.genre || '' }))
      if (alive) setLive(lib?.ok ? (lib.videos || []).length : null)
      const roster = [...CATALOG, ...extra]
      const loaded = await Promise.all(roster.map(async v => ({ ...v, data: await videoData(v.id) })))
      if (!alive) return
      setItems(loaded.map(v => ({ ...v, stats: summarise(v.data.concepts), concepts: v.data.concepts })))
      setLoading(false)
    }
    boot()
    jsonOr(`${P}/pub/feed?sort=hot`, /** @type {PubFeedResponse | null} */ (null)).then(feed => {
      if (!alive || !feed?.ok) return
      /** @type {Record<string, VoteEntry>} */
      const by = {}
      for (const a of feed.items || []) {
        const cur = by[a.video_id] || { count: 0, artifactId: a.id }
        by[a.video_id] = { count: cur.count + Number(a.votes || 0), artifactId: cur.artifactId }
      }
      setVotes(by)
    })
    return () => { alive = false }
  }, [])

  /** @param {GuideItem} item */
  const upvote = async (item) => {
    const entry = votes[item.id]
    if (!entry) return
    try {
      const res = await fetch(`${P}/pub/vote`, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ artifact_id: entry.artifactId, voter: 'demo' }),
      })
      const d = /** @type {PubVoteResponse | null} */ (/** @type {unknown} */ (res.ok ? await res.json() : null))
      if (d?.ok) setVotes(v => ({ ...v, [item.id]: { ...entry, count: d.votes } }))
    } catch { /* offline feed stays read-only */ }
  }

  const teachers = useMemo(() => {
    /** @type {Record<string, { name: string, lectures: number, widgets: number }>} */
    const by = {}
    for (const it of items) {
      if (!it.channel) continue
      const t = by[it.channel] || { name: it.channel, lectures: 0, widgets: 0 }
      t.lectures += 1; t.widgets += it.stats.count
      by[it.channel] = t
    }
    return Object.values(by).sort((a, b) => b.widgets - a.widgets)
  }, [items])

  const concepts = useMemo(() => buildConceptIndex(items).filter(n => n.crossVideo).slice(0, 8), [items])
  const totalWidgets = items.reduce((n, it) => n + it.stats.count, 0)

  const rail = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14 }

  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
      <div style={{ maxWidth: 1180, margin: '0 auto', padding: narrow ? '6px 16px 80px' : '18px 24px 80px' }}>
        <div style={{ marginTop: 8 }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>explore</div>
          <h1 style={{ fontSize: 'clamp(26px,3.6vw,38px)', letterSpacing: '-.03em', margin: '8px 0 0' }}>
            Lectures, read as study guides.
          </h1>
          <div style={{ color: T.sub, fontSize: 14.5, marginTop: 7 }}>
            {items.length} lecture{items.length === 1 ? '' : 's'} · {totalWidgets} grounded interactive moments
            {live === null ? ' · library API offline, showing the committed demo set' : ` · ${live} in the live library`}
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1fr) minmax(250px,300px)', gap: 24, marginTop: 22, alignItems: 'start' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {loading && <div style={{ color: T.faint, fontSize: 13, padding: '30px 0' }}>loading the library…</div>}
            {items.map(it => <Card key={it.id} T={T} item={it} votes={votes[it.id]} onVote={upvote} narrow={narrow} />)}
          </div>

          <aside style={{ position: narrow ? 'static' : 'sticky', top: 18, display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={rail}>
              <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 10 }}>Teachers to follow</div>
              {teachers.map(t => (
                <div key={t.name} style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '6px 0' }}>
                  <span style={{ width: 26, height: 26, borderRadius: 13, background: `${T.acc}22`, color: T.acc,
                    display: 'grid', placeItems: 'center', fontSize: 12, fontWeight: 800 }}>{t.name[0]}</span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 12.5, color: T.text, fontWeight: 650, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.name}</div>
                    <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{t.lectures} lecture{t.lectures === 1 ? '' : 's'} · {t.widgets} widgets</div>
                  </div>
                </div>
              ))}
              {!teachers.length && <div style={{ fontSize: 12, color: T.faint }}>—</div>}
            </div>

            <div style={rail}>
              <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 4 }}>Taught by more than one teacher</div>
              <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint, marginBottom: 9 }}>the cross-video graph</div>
              {concepts.map(n => (
                <button key={n.slug} onClick={() => go(`view=concept&c=${n.slug}`)}
                  style={{ display: 'flex', width: '100%', gap: 8, alignItems: 'center', background: 'none',
                    border: 'none', padding: '5px 0', color: T.muted, fontSize: 12.5, cursor: 'pointer', textAlign: 'left' }}>
                  <span style={{ flex: 1 }}>{n.name}</span>
                  <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{n.exemplars.length} · {n.videoIds.length} vids</span>
                </button>
              ))}
              {!concepts.length && !loading && <div style={{ fontSize: 12, color: T.faint }}>no concept appears in two lectures yet</div>}
            </div>
          </aside>
        </div>
      </div>
      <RightRailChecked T={T} />
    </AppShell>
  )
}
