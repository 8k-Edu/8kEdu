import React, { useEffect, useMemo, useState } from 'react'
import { RightRail, openAssistant, useRailOpen } from './RightRail.jsx'
import { buildSections, guideSummary, slugify } from './studyguide.js'
import {
  CATALOG, KIND_COLOR, LiveWidget, Pill, Stamp, SurfaceBar, formatTimelineTime, go, mono,
  thumb, useNarrow, useTheme, useYouTube, videoData,
} from './surface.jsx'

const known = (id) => CATALOG.find(v => v.id === id)

function Meta({ T, label, value }) {
  return (
    <div>
      <div style={{ fontFamily: mono, fontSize: 10, letterSpacing: '.12em', textTransform: 'uppercase', color: T.faint }}>{label}</div>
      <div style={{ fontSize: 14, fontWeight: 700, color: T.text, marginTop: 3 }}>{value}</div>
    </div>
  )
}

function Section({ T, section, onSeek, playing }) {
  return (
    <section id={section.id} style={{ scrollMarginTop: 20, padding: '26px 0 6px', borderTop: `1px solid ${T.line}` }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap' }}>
        <span style={{ fontFamily: mono, fontSize: 12, fontWeight: 700, color: playing ? T.acc : T.faint }}>
          {String(section.index).padStart(2, '0')}
        </span>
        <h2 style={{ fontSize: 21, letterSpacing: '-.02em', margin: 0, fontWeight: 750, flex: 1, minWidth: 220 }}>
          {section.title}
        </h2>
        <Stamp T={T} t={section.start} onSeek={onSeek} />
      </div>

      {section.lead && (
        <blockquote style={{ margin: '14px 0 0', padding: '10px 14px', borderLeft: `2px solid ${T.line}`,
          background: T.quote, borderRadius: '0 8px 8px 0', fontSize: 13.5, lineHeight: 1.65, color: T.sub }}>
          {section.lead}
        </blockquote>
      )}

      {section.entries.map(entry => (
        <div key={`${entry.concept.time}-${entry.concept.title}`} style={{ marginTop: 18 }}>
          <h3 style={{ fontSize: 15.5, fontWeight: 720, margin: 0, color: T.text }}>{entry.concept.title}</h3>
          {entry.concept.explanation && (
            <p style={{ fontSize: 14.5, lineHeight: 1.7, color: T.sub, margin: '7px 0 0' }}>
              {entry.concept.explanation}{' '}
              <Stamp T={T} t={entry.concept.time} onSeek={onSeek} />
            </p>
          )}
          <LiveWidget T={T} spec={entry.concept} onSeek={onSeek} />
          {entry.passage && (
            <p style={{ fontSize: 12.5, lineHeight: 1.6, color: T.faint, margin: '2px 0 0', fontStyle: 'italic' }}>
              “{entry.passage}”
            </p>
          )}
          {entry.repeats.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 9 }}>
              <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>returns at</span>
              {entry.repeats.map(r => <Stamp key={r.time} T={T} t={r.time} onSeek={onSeek} />)}
            </div>
          )}
        </div>
      ))}

      {!section.entries.length && (
        <div style={{ fontFamily: mono, fontSize: 11.5, color: T.faint, marginTop: 12 }}>
          no teachable moment was grounded in this stretch — watch it from {formatTimelineTime(section.start)}
        </div>
      )}
    </section>
  )
}

export default function StudyGuide({ videoId, onExit }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const wide = useNarrow(1100) === false
  const [railOpen] = useRailOpen()
  const [data, setData] = useState(null)
  const [copied, setCopied] = useState(false)
  const { holder, time, seek } = useYouTube(videoId)

  useEffect(() => { let live = true; videoData(videoId).then(d => live && setData(d)); return () => { live = false } }, [videoId])

  const sections = useMemo(
    () => (data ? buildSections(data.chapters, data.concepts, data.cues) : []), [data])
  const summary = useMemo(
    () => (data ? guideSummary(sections, data.concepts) : null), [sections, data])

  const meta = known(videoId)
  const playingIndex = sections.findIndex(s => time >= s.start && time < s.end)

  const cite = () => {
    const title = meta?.title || videoId
    navigator.clipboard?.writeText(
      `8kEdu study guide — ${title}${meta ? ` (${meta.channel})` : ''}. ${summary?.moments ?? 0} grounded interactive moments. ${location.href}`)
    setCopied(true); setTimeout(() => setCopied(false), 1600)
  }

  const railCard = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14 }

  return (
    <div style={{ minHeight: '100vh', background: T.bg, color: T.text }}>
      <div style={{ maxWidth: railOpen && wide ? 1760 : 1180, margin: '0 auto', padding: '18px 24px 80px',
        display: 'grid', gap: 18, alignItems: 'start',
        gridTemplateColumns: railOpen && wide ? 'minmax(0, 1fr) minmax(340px, 30%)' : 'minmax(0, 1fr)' }}>
      <div style={{ minWidth: 0 }}>
        <SurfaceBar T={T} theme={theme} setTheme={setTheme} onExit={onExit}
          crumb={`study guide · ${videoId}`}
          right={<button onClick={() => go(`v=${videoId}`)} style={{ background: T.panel, border: `1px solid ${T.line}`,
            color: T.text, borderRadius: 999, padding: '6px 12px', fontSize: 12.5, cursor: 'pointer' }}>open the lab →</button>} />

        <div style={{ marginTop: 26 }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>
            8kEdu study guide
          </div>
          <h1 style={{ fontSize: 'clamp(26px,3.6vw,38px)', letterSpacing: '-.03em', margin: '8px 0 0', textWrap: 'balance' }}>
            {meta?.title || `Lecture ${videoId}`}
          </h1>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
            {meta && <Pill T={T} color={T.acc}>{meta.channel}</Pill>}
            {meta && <Pill T={T}>{meta.tag}</Pill>}
            {(summary?.kinds || []).map(([k, n]) => <Pill key={k} T={T} color={KIND_COLOR[k]}>{k} ×{n}</Pill>)}
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'minmax(0,1fr) minmax(280px,360px)', gap: 28, marginTop: 24, alignItems: 'start' }}>
          <main style={{ minWidth: 0 }}>
            <div style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 18 }}>
              <div style={{ display: 'flex', gap: 26, flexWrap: 'wrap', marginBottom: 14 }}>
                <Meta T={T} label="grounded to" value={formatTimelineTime(summary?.span || 0)} />
                <Meta T={T} label="sections" value={summary?.sections ?? '—'} />
                <Meta T={T} label="live widgets" value={summary?.moments ?? '—'} />
                <Meta T={T} label="source" value="frames + transcript" />
              </div>
              <div style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.14em', textTransform: 'uppercase', color: T.faint }}>
                overview
              </div>
              <p style={{ fontSize: 15, lineHeight: 1.75, color: T.sub, margin: '8px 0 0' }}>
                This walkthrough follows the lecture end to end. Every heading is a chapter of the video;
                every widget below is the figure the teacher drew at that moment, rebuilt as something you can edit.
                {summary?.highlights?.length ? ` It opens on ${summary.highlights.map(h => h.title.toLowerCase()).join(', ')}.` : ''}
              </p>
              <div style={{ display: 'flex', gap: 8, marginTop: 14, flexWrap: 'wrap' }}>
                <button onClick={openAssistant} style={{ background: T.acc, color: T.accText, border: 'none',
                  borderRadius: 999, padding: '7px 15px', fontSize: 12.5, fontWeight: 800, cursor: 'pointer' }}>
                  ✦ ask this lecture
                </button>
                <button onClick={cite} style={{ background: 'transparent', border: `1px solid ${T.line}`, color: T.text,
                  borderRadius: 999, padding: '7px 15px', fontSize: 12.5, cursor: 'pointer' }}>
                  {copied ? '✓ copied' : '⧉ cite'}
                </button>
              </div>
            </div>

            {!data && <div style={{ color: T.faint, fontSize: 13, padding: '40px 0' }}>loading the pipeline data…</div>}
            {data && !sections.length && (
              <div style={{ color: T.faint, fontSize: 13, padding: '40px 0' }}>
                no concepts.json for <code>{videoId}</code> — run the pipeline on this video first.
              </div>
            )}
            {sections.map(s => (
              <Section key={s.id} T={T} section={s} onSeek={seek} playing={s.index - 1 === playingIndex} />
            ))}
          </main>

          <aside style={{ position: narrow ? 'static' : 'sticky', top: 18, order: narrow ? -1 : 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ borderRadius: 14, overflow: 'hidden', border: `1px solid ${T.line}`, aspectRatio: '16/9', background: '#000' }}>
              <div ref={holder} style={{ width: '100%', height: '100%' }} />
            </div>
            <div style={{ ...railCard, maxHeight: '52vh', overflowY: 'auto' }}>
              <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 9 }}>Contents</div>
              {sections.map(s => (
                <a key={s.id} href={`#${s.id}`}
                  style={{ display: 'flex', gap: 8, alignItems: 'baseline', padding: '5px 0', textDecoration: 'none',
                    color: s.index - 1 === playingIndex ? T.acc : T.muted, fontSize: 12.5 }}>
                  <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{String(s.index).padStart(2, '0')}</span>
                  <span style={{ flex: 1, lineHeight: 1.4 }}>{s.title}</span>
                  {s.widgetCount > 0 && <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>{s.widgetCount}</span>}
                </a>
              ))}
            </div>
            <div style={railCard}>
              <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 8 }}>Concepts in this lecture</div>
              {(summary?.highlights || []).map(h => (
                <button key={h.time} onClick={() => go(`view=concept&c=${slugify(h.title.split(' ')[0])}`)}
                  style={{ display: 'block', width: '100%', textAlign: 'left', background: 'none', border: 'none',
                    padding: '5px 0', color: T.muted, fontSize: 12.5, cursor: 'pointer' }}>
                  ↗ {h.title}
                </button>
              ))}
              <div style={{ fontFamily: mono, fontSize: 10.5, color: T.faint, marginTop: 8 }}>
                every teacher who covers these, side by side
              </div>
            </div>
            <a href={`https://www.youtube.com/watch?v=${videoId}`} target="_blank" rel="noreferrer"
              style={{ ...railCard, display: 'flex', gap: 10, alignItems: 'center', textDecoration: 'none', color: T.muted }}>
              <img src={thumb(videoId)} alt="" style={{ width: 84, borderRadius: 7 }} />
              <span style={{ fontSize: 12 }}>watch on YouTube ↗</span>
            </a>
          </aside>
        </div>
      </div>
      <RightRail T={T} videoId={videoId} cues={data?.cues || []} concepts={data?.concepts} onSeek={seek} />
      </div>
    </div>
  )
}
