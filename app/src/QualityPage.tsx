import type { CSSProperties, ReactNode } from 'react'
import { useEffect, useState } from 'react'
import AppShell from './Sidebar'
import EduMeter, { goQuality } from './EduMeter'
import { SCALE_ROWS, WEIGHTS, colorForLevel, colorForScore, meterInfo } from './meter.js'
import { P, Pill, formatTimelineTime, go, jsonOr, mono, useNarrow, useTheme } from './surface'
import { widgetColor } from './widgets'

type Theme = import('./surface').Theme
type CatalogCard = import('./api-types').CatalogCard
type QualityMoment = import('./api-types').QualityMoment
type QualityReport = import('./api-types').QualityReport

const DIM_COLORS = ['#4fe3ff', '#8fd14f', '#ffd166', '#ff9bce']
const ISSUE_COLOR = '#d0685a'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isQualityReport(value: unknown): value is QualityReport {
  return isRecord(value) && value.ok === true && typeof value.vid === 'string'
    && typeof value.score === 'number' && meterInfo(value.edu_meter) !== null
}

function asMoments(value: unknown): QualityMoment[] {
  if (!Array.isArray(value)) return []
  const out: QualityMoment[] = []
  for (const item of value) {
    if (!isRecord(item) || typeof item.label !== 'string' || typeof item.start !== 'number' || typeof item.end !== 'number') continue
    out.push({
      start: item.start,
      end: item.end,
      label: item.label,
      reason: typeof item.reason === 'string' ? item.reason : undefined,
      weight: typeof item.weight === 'number' ? item.weight : undefined,
      covered: item.covered === true,
    })
  }
  return out
}

function asStrings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string' && v.trim().length > 0) : []
}

function scoreOf(section: unknown, key: string): number {
  if (!isRecord(section)) return 0
  const raw = section[key]
  const value = typeof raw === 'number' && Number.isFinite(raw) ? raw : 0
  return Math.max(0, Math.min(100, Math.round(value)))
}

function weightOf(section: unknown, key: string, fallback: number): number {
  if (!isRecord(section)) return fallback
  const raw = section[key]
  return typeof raw === 'number' && Number.isFinite(raw) ? raw : fallback
}

function widgetTypesOf(widgets: unknown): [string, number][] {
  if (!isRecord(widgets) || !isRecord(widgets.types)) return []
  return Object.entries(widgets.types)
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && Number.isFinite(entry[1]))
    .sort((a, b) => b[1] - a[1])
}

function scoredDate(iso: unknown): string {
  if (typeof iso !== 'string' || !iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' })
}

interface PanelProps {
  T: Theme
  narrow: boolean
  children: ReactNode
  style?: CSSProperties
}

function Panel({ T, narrow, children, style }: PanelProps) {
  return (
    <section style={{ background: T.panel, border: `1px solid ${T.line}`, borderRadius: 20,
      padding: narrow ? 18 : 26, ...style }}>
      {children}
    </section>
  )
}

interface HeadingProps {
  T: Theme
  narrow: boolean
  eyebrow: string
  title: string
  sub?: string
}

function SectionHeading({ T, narrow, eyebrow, title, sub }: HeadingProps) {
  return (
    <div>
      <div style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>{eyebrow}</div>
      <h2 style={{ fontSize: narrow ? 22 : 28, letterSpacing: '-.025em', lineHeight: 1.15, margin: '6px 0 0', color: T.text }}>{title}</h2>
      {sub && <p style={{ fontSize: 14.5, lineHeight: 1.6, color: T.sub, margin: '8px 0 0' }}>{sub}</p>}
    </div>
  )
}

const buttonStyle = (T: Theme, accent = false): CSSProperties => ({
  background: accent ? T.acc : T.panel,
  color: accent ? T.accText : T.text,
  border: accent ? 'none' : `1px solid ${T.line}`,
  borderRadius: 999,
  padding: '8px 17px',
  fontSize: 13.5,
  fontWeight: accent ? 800 : 650,
  cursor: 'pointer',
  textDecoration: 'none',
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
})

function QualityExplainer({ T, narrow }: { T: Theme; narrow: boolean }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 10 }}>
      <section style={{ borderRadius: 24, border: `1px solid ${T.line}`,
        background: `radial-gradient(560px 280px at 86% 18%, ${T.acc}1f, transparent 70%), ${T.panel}`,
        padding: narrow ? 20 : 34, display: 'grid', gap: narrow ? 18 : 34,
        gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'minmax(0,1fr) auto', alignItems: 'center' }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontFamily: mono, fontSize: 11.5, letterSpacing: '.22em', textTransform: 'uppercase', color: T.acc }}>
            quality standard · rubric edu-meter-v1
          </div>
          <h1 style={{ fontSize: 'clamp(38px,6vw,64px)', letterSpacing: '-.045em', lineHeight: 0.98, margin: '12px 0 0', color: T.text }}>
            EDU-METER
          </h1>
          <p style={{ fontSize: narrow ? 15.5 : 17, lineHeight: 1.6, color: T.sub, margin: '14px 0 0', maxWidth: '58ch' }}>
            A first-class quality rating for the interactive widgets 8kEdu builds from a lecture.
            Eight resolutions, from <strong style={{ color: T.text }}>1K</strong> to <strong style={{ color: T.text }}>8K</strong> — higher means more accurate,
            more interactive, more useful, and closer to covering the whole lecture.
          </p>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 16 }}>
            <Pill T={T} color={T.acc}>1K–8K scale</Pill>
            <Pill T={T} color="#ffd166">8K = S tier</Pill>
            <Pill T={T}>analyzed videos only</Pill>
          </div>
        </div>
        <div style={{ display: 'flex', justifyContent: 'center' }}>
          <EduMeter T={T} value="8K" tier="S" size="lg" />
        </div>
      </section>

      <Panel T={T} narrow={narrow}>
        <SectionHeading T={T} narrow={narrow} eyebrow="what it grades" title="The widgets 8kEdu generates — nothing else."
          sub="Four weighted dimensions describe the generated widget set. Together they add up to 100% of the score." />
        <div style={{ display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'repeat(2, minmax(0,1fr))', gap: 12, marginTop: 18 }}>
          {WEIGHTS.map((dim, i) => {
            const color = DIM_COLORS[i % DIM_COLORS.length]
            return (
              <div key={dim.key} style={{ border: `1px solid ${T.line}`, borderRadius: 16, padding: 16, background: T.bg }}>
                <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10 }}>
                  <span style={{ fontSize: 16, fontWeight: 760, color: T.text }}>{dim.label}</span>
                  <span style={{ fontFamily: mono, fontSize: 20, fontWeight: 800, color: T.text }}>{dim.weight}%</span>
                </div>
                <div style={{ height: 6, borderRadius: 999, background: T.line, overflow: 'hidden', margin: '10px 0 12px' }}>
                  <div style={{ width: `${dim.weight}%`, height: '100%', borderRadius: 999, background: color }} />
                </div>
                <p style={{ fontSize: 13.5, lineHeight: 1.55, color: T.sub, margin: 0 }}>{dim.blurb}</p>
              </div>
            )
          })}
        </div>
        <div style={{ marginTop: 16, border: `1px dashed ${T.line}`, borderRadius: 14, padding: 16 }}>
          <div style={{ fontFamily: mono, fontSize: 11, letterSpacing: '.14em', textTransform: 'uppercase', color: T.faint }}>
            what it does not grade
          </div>
          <ul style={{ margin: '10px 0 0', paddingLeft: 18, color: T.sub, fontSize: 13.5, lineHeight: 1.7 }}>
            <li>Not the lecture itself: not the topic, speaker, production value, or popularity.</li>
            <li>Not the share-page experience or the reading experience of the study guide.</li>
            <li>Not audience ratings or engagement. X post readiness is an internal check and is separate from EDU-METER.</li>
            <li>Only lectures that have been analyzed and scored get a meter. Unscored videos show nothing — no placeholder grade.</li>
          </ul>
        </div>
      </Panel>

      <Panel T={T} narrow={narrow}>
        <SectionHeading T={T} narrow={narrow} eyebrow="the scale" title="Eight resolutions, top down."
          sub="The score maps to a resolution grade: 8K is the top of the scale, 1K the bottom. Each grade also carries a letter tier." />
        <div style={{ overflowX: 'auto', marginTop: 16 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14, minWidth: 560 }}>
            <thead>
              <tr style={{ textAlign: 'left', color: T.faint, fontFamily: mono, fontSize: 10.5, letterSpacing: '.12em', textTransform: 'uppercase' }}>
                <th style={{ padding: '0 12px 10px 0', fontWeight: 700 }}>Meter</th>
                <th style={{ padding: '0 12px 10px 0', fontWeight: 700 }}>Tier</th>
                <th style={{ padding: '0 12px 10px 0', fontWeight: 700 }}>Score</th>
                <th style={{ padding: '0 0 10px', fontWeight: 700 }}>What it means</th>
              </tr>
            </thead>
            <tbody>
              {SCALE_ROWS.map(row => {
                const color = colorForLevel(row.level)
                const top = row.level === 8
                const swatch = top
                  ? (T.field ? 'linear-gradient(135deg,#c78a12,#0d9ab5)' : 'linear-gradient(135deg,#ffd45e,#4fe3ff)')
                  : color
                return (
                  <tr key={row.label} style={{ borderTop: `1px solid ${T.line}`, background: top ? `${color}10` : 'transparent' }}>
                    <td style={{ padding: '12px 12px 12px 0', whiteSpace: 'nowrap' }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 9, fontFamily: mono, fontSize: 15, fontWeight: 800, color: T.text }}>
                        <span aria-hidden="true" style={{ width: 20, height: 20, borderRadius: 10, background: swatch,
                          boxShadow: top ? `0 0 10px ${color}88` : 'none', display: 'inline-block' }} />
                        {row.label}
                      </span>
                    </td>
                    <td style={{ padding: '12px 12px 12px 0' }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 13.5, fontWeight: 750, color: T.text }}>
                        <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4, background: swatch }} />
                        {row.tier}
                      </span>
                    </td>
                    <td style={{ padding: '12px 12px 12px 0', fontFamily: mono, fontSize: 12.5, color: T.muted, whiteSpace: 'nowrap' }}>{row.range}</td>
                    <td style={{ padding: '12px 0', color: T.sub, lineHeight: 1.5 }}>{row.blurb}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Panel>

      <div style={{ display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'repeat(2, minmax(0,1fr))', gap: 16 }}>
        <Panel T={T} narrow={narrow}>
          <SectionHeading T={T} narrow={narrow} eyebrow="hard fails" title="Some things are disqualifying." />
          <p style={{ fontSize: 14, lineHeight: 1.65, color: T.sub, margin: '12px 0 0' }}>
            A critical failure overrides the weighted score: if the generated widget set is empty, fails to run, or
            teaches something factually or mathematically wrong, the video hard-fails to <strong style={{ color: T.text }}>F</strong>.
            Strong coverage or polish elsewhere cannot rescue a hard fail.
          </p>
        </Panel>
        <Panel T={T} narrow={narrow}>
          <SectionHeading T={T} narrow={narrow} eyebrow="coverage" title="Coverage counts key moments, not widget count." />
          <p style={{ fontSize: 14, lineHeight: 1.65, color: T.sub, margin: '12px 0 0' }}>
            A judge reads the lecture and marks its important moments — each with a time range, a label, and a weight.
            Coverage asks whether the generated widgets actually cover those moments. A pile of widgets that skips the
            lecture’s central ideas scores low on coverage.
          </p>
        </Panel>
      </div>

      <Panel T={T} narrow={narrow} style={{ background: `linear-gradient(135deg, ${T.panel}, ${T.quote})` }}>
        <SectionHeading T={T} narrow={narrow} eyebrow="judge & automation" title="Scored automatically, with a dated receipt." />
        <p style={{ fontSize: 14, lineHeight: 1.65, color: T.sub, margin: '12px 0 0', maxWidth: '72ch' }}>
          EDU-METER is generated automatically. A judge model reviews each lecture’s generated widgets against the rubric
          and produces the subscores, the important moments, strengths, and issues. Every report stores its rubric version,
          judge model, and scored date so a score is reproducible and attributable.
        </p>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 14 }}>
          <Pill T={T} color={T.acc}>rubric edu-meter-v1</Pill>
          <Pill T={T} color="#4fe3ff">judge glm-5.3-flash</Pill>
          <Pill T={T}>X post readiness · internal</Pill>
        </div>
        <div style={{ marginTop: 18 }}>
          <button onClick={() => go('view=explore')} style={buttonStyle(T, true)}>browse scored lectures →</button>
        </div>
      </Panel>
    </div>
  )
}

type LoadState =
  | { state: 'loading' }
  | { state: 'ok', report: QualityReport }
  | { state: 'missing' }
  | { state: 'error' }

interface DetailProps {
  T: Theme
  narrow: boolean
  videoId: string
}

function QualityDetail({ T, narrow, videoId }: DetailProps) {
  const [load, setLoad] = useState<LoadState>({ state: 'loading' })
  const [card, setCard] = useState<CatalogCard | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let live = true
    setLoad({ state: 'loading' })
    const run = async () => {
      try {
        const res = await fetch(`${P}/api/quality/${encodeURIComponent(videoId)}`)
        const raw: unknown = await res.json().catch(() => null)
        if (!live) return
        if (res.ok && isQualityReport(raw)) { setLoad({ state: 'ok', report: raw }); return }
        const notScored = res.status === 404 || (isRecord(raw) && raw.ok === false)
        setLoad({ state: notScored ? 'missing' : 'error' })
      } catch {
        if (live) setLoad({ state: 'error' })
      }
    }
    void run()
    return () => { live = false }
  }, [videoId, attempt])

  useEffect(() => {
    let live = true
    setCard(null)
    void jsonOr<CatalogCard | { error: unknown } | null>(`${P}/api/catalog/video?vid=${encodeURIComponent(videoId)}`, null)
      .then(c => { if (live) setCard(c && !('error' in c) ? c : null) })
    return () => { live = false }
  }, [videoId])

  const topbar = (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 6 }}>
      <button onClick={() => go('view=explore')} style={buttonStyle(T)}>← back to Explore</button>
      <span style={{ flex: 1 }} />
      <button onClick={() => goQuality(null)} style={buttonStyle(T)}>how EDU-METER works</button>
    </div>
  )

  if (load.state === 'loading') {
    return (
      <div>
        {topbar}
        <Panel T={T} narrow={narrow} style={{ marginTop: 18, textAlign: 'center', padding: narrow ? 30 : 48 }}>
          <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.18em', textTransform: 'uppercase', color: T.faint }}>
            EDU-METER
          </div>
          <div style={{ fontSize: 16, color: T.sub, marginTop: 10 }}>loading the score…</div>
        </Panel>
      </div>
    )
  }

  if (load.state === 'missing' || load.state === 'error') {
    const missing = load.state === 'missing'
    return (
      <div>
        {topbar}
        <div style={{ maxWidth: 640, margin: '42px auto 0' }}>
          <Panel T={T} narrow={narrow} style={{ textAlign: 'center', padding: narrow ? 26 : 40 }}>
            <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>EDU-METER</div>
            <h1 style={{ fontSize: narrow ? 24 : 32, letterSpacing: '-.02em', lineHeight: 1.15, margin: '12px 0 0', textWrap: 'balance' }}>
              {missing ? "This video doesn't have an EDU-METER yet." : 'This EDU-METER could not be loaded right now.'}
            </h1>
            <p style={{ fontSize: 15, lineHeight: 1.65, color: T.sub, margin: '12px 0 0' }}>
              {missing
                ? 'EDU-METER grades the interactive widgets 8kEdu generates for a lecture. Once this lecture is analyzed and scored, its rating appears here and beside its card in Explore.'
                : 'The rating service did not answer. Try again in a moment, or head back to Explore.'}
            </p>
            {card?.title && <div style={{ fontSize: 13.5, color: T.muted, marginTop: 12 }}>{card.title}</div>}
            <div style={{ display: 'flex', gap: 8, justifyContent: 'center', flexWrap: 'wrap', marginTop: 20 }}>
              <button onClick={() => go('view=explore')} style={buttonStyle(T, true)}>← back to Explore</button>
              {!missing && <button onClick={() => setAttempt(n => n + 1)} style={buttonStyle(T)}>retry</button>}
              <button onClick={() => go(`view=study&v=${encodeURIComponent(videoId)}`)} style={buttonStyle(T)}>study guide →</button>
            </div>
          </Panel>
        </div>
      </div>
    )
  }

  const report = load.report
  const info = meterInfo(report.edu_meter)
  const tierColor = info?.color ?? T.acc
  const moments = asMoments(report.important_moments)
  const strengths = asStrings(report.strengths)
  const issues = asStrings(report.issues)
  const widgets: Record<string, unknown> = isRecord(report.widgets) ? report.widgets : {}
  const widgetTotal = typeof widgets.total === 'number' && Number.isFinite(widgets.total) ? widgets.total : 0
  const widgetValid = typeof widgets.valid === 'number' && Number.isFinite(widgets.valid) ? widgets.valid : 0
  const widgetTypes = widgetTypesOf(widgets)
  const score = Math.max(0, Math.min(100, Math.round(typeof report.score === 'number' ? report.score : 0)))
  const rubric = typeof report.rubric_version === 'string' ? report.rubric_version : ''
  const judge = typeof report.judge_model === 'string' ? report.judge_model : ''
  const scored = scoredDate(report.scored_at)
  const title = card?.title || `Lecture ${videoId}`

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {topbar}

      <section style={{ borderRadius: 24, border: `1px solid ${T.line}`,
        background: `radial-gradient(520px 240px at 12% 30%, ${tierColor}1c, transparent 70%), ${T.panel}`,
        padding: narrow ? 20 : 30, display: 'grid', gap: narrow ? 18 : 32,
        gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'auto minmax(0,1fr)', alignItems: 'center' }}>
        <div style={{ display: 'flex', justifyContent: 'center' }}>
          <EduMeter T={T} value={report.edu_meter} tier={report.tier} vid={videoId} size="lg" />
        </div>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <span style={{ fontFamily: mono, fontSize: 11.5, letterSpacing: '.18em', textTransform: 'uppercase', color: tierColor }}>
              {report.tier} tier · {report.edu_meter}
            </span>
            <Pill T={T}>score {score}/100</Pill>
          </div>
          <h1 style={{ fontSize: narrow ? 25 : 34, letterSpacing: '-.025em', lineHeight: 1.15, margin: '10px 0 0', color: T.text, textWrap: 'balance' }}>
            {title}
          </h1>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginTop: 10, color: T.muted, fontSize: 13 }}>
            {card?.channel_name && <span style={{ fontWeight: 650, color: T.sub }}>{card.channel_name}</span>}
            <span style={{ fontFamily: mono, fontSize: 12 }}>{videoId}</span>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 14 }}>
            {rubric && <Pill T={T} color={T.acc}>{rubric}</Pill>}
            {scored && <Pill T={T}>scored {scored}</Pill>}
            {judge && <Pill T={T} color="#4fe3ff">judge {judge}</Pill>}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 16 }}>
            <button onClick={() => go(`view=study&v=${encodeURIComponent(videoId)}`)} style={buttonStyle(T, true)}>
              study this lecture →
            </button>
            <a href={`https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`} target="_blank" rel="noreferrer" style={buttonStyle(T)}>
              watch on YouTube ↗
            </a>
          </div>
        </div>
      </section>

      <Panel T={T} narrow={narrow}>
        <SectionHeading T={T} narrow={narrow} eyebrow="subscores" title="How it scored" />
        <div style={{ display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'repeat(2, minmax(0,1fr))', gap: 12, marginTop: 16 }}>
          {WEIGHTS.map((dim, i) => {
            const value = scoreOf(report.subscores, dim.key)
            const weight = weightOf(report.weights, dim.key, dim.weight)
            return (
              <div key={dim.key} style={{ border: `1px solid ${T.line}`, borderRadius: 16, padding: 16, background: T.bg }}>
                <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10 }}>
                  <span style={{ fontSize: 15, fontWeight: 750, color: T.text }}>{dim.label}</span>
                  <span style={{ fontFamily: mono, fontSize: 24, fontWeight: 800, color: T.text }}>
                    {value}<span style={{ fontSize: 12, color: T.faint, fontWeight: 650 }}>/100</span>
                  </span>
                </div>
                <div style={{ height: 8, borderRadius: 999, background: T.line, overflow: 'hidden', margin: '10px 0 8px' }}>
                  <div style={{ width: `${value}%`, height: '100%', borderRadius: 999,
                    background: value >= 50 ? colorForScore(value) : ISSUE_COLOR }} />
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, fontSize: 12, color: T.muted }}>
                  <span style={{ minWidth: 0 }}>{dim.label} · {weight}% weight</span>
                  <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4, marginTop: 4, flex: '0 0 8px', background: DIM_COLORS[i % DIM_COLORS.length] }} />
                </div>
              </div>
            )
          })}
        </div>
      </Panel>

      <Panel T={T} narrow={narrow}>
        <SectionHeading T={T} narrow={narrow} eyebrow="important moments" title="What the widgets were expected to cover."
          sub="Each weighted key moment from the lecture, and whether the generated widgets cover it." />
        {moments.length > 0 ? (
          <div style={{ marginTop: 10 }}>
            {moments.map((m, i) => (
              <div key={`${m.start}-${i}`} style={{ display: 'grid', alignItems: 'start', gap: narrow ? 8 : 14,
                gridTemplateColumns: narrow ? 'minmax(0,1fr)' : '132px minmax(0,1fr) auto',
                padding: '13px 0', borderTop: i === 0 ? 'none' : `1px solid ${T.line}` }}>
                <div style={{ fontFamily: mono, fontSize: 12, color: T.muted, whiteSpace: 'nowrap' }}>
                  {formatTimelineTime(m.start)}–{formatTimelineTime(m.end)}
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 14.5, fontWeight: 700, color: T.text }}>{m.label}</div>
                  {m.reason && <div style={{ fontSize: 13, lineHeight: 1.5, color: T.muted, marginTop: 4 }}>{m.reason}</div>}
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <span style={{ fontFamily: mono, fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
                    letterSpacing: '.06em', color: m.covered ? T.acc : ISSUE_COLOR,
                    background: m.covered ? `${T.acc}1f` : `${ISSUE_COLOR}1f`, borderRadius: 5, padding: '3px 8px' }}>
                    {m.covered ? '✓ covered' : 'not covered'}
                  </span>
                  {typeof m.weight === 'number' && (
                    <span style={{ fontFamily: mono, fontSize: 10.5, color: T.faint }}>×{m.weight}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p style={{ fontSize: 14, color: T.faint, margin: '14px 0 0' }}>No important moments were recorded for this lecture.</p>
        )}
      </Panel>

      <div style={{ display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'repeat(2, minmax(0,1fr))', gap: 16 }}>
        <Panel T={T} narrow={narrow}>
          <SectionHeading T={T} narrow={narrow} eyebrow="strengths" title="What works" />
          {strengths.length > 0 ? (
            <ul style={{ listStyle: 'none', margin: '14px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 9 }}>
              {strengths.map((s, i) => (
                <li key={i} style={{ display: 'flex', gap: 9, fontSize: 14, lineHeight: 1.55, color: T.sub }}>
                  <span aria-hidden="true" style={{ color: T.acc, fontWeight: 800 }}>✓</span>
                  <span>{s}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p style={{ fontSize: 14, color: T.faint, margin: '14px 0 0' }}>No strengths were listed.</p>
          )}
        </Panel>
        <Panel T={T} narrow={narrow}>
          <SectionHeading T={T} narrow={narrow} eyebrow="issues" title="What holds it back" />
          {issues.length > 0 ? (
            <ul style={{ listStyle: 'none', margin: '14px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 9 }}>
              {issues.map((s, i) => (
                <li key={i} style={{ display: 'flex', gap: 9, fontSize: 14, lineHeight: 1.55, color: T.sub }}>
                  <span aria-hidden="true" style={{ color: ISSUE_COLOR, fontWeight: 800 }}>!</span>
                  <span>{s}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p style={{ fontSize: 14, color: T.faint, margin: '14px 0 0' }}>No issues were listed.</p>
          )}
        </Panel>
      </div>

      <Panel T={T} narrow={narrow}>
        <SectionHeading T={T} narrow={narrow} eyebrow="widgets" title="What was scored" />
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 16 }}>
          <div style={{ flex: '1 1 150px', border: `1px solid ${T.line}`, borderRadius: 14, padding: '13px 15px', background: T.bg }}>
            <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>total widgets</div>
            <div style={{ fontFamily: mono, fontSize: 28, fontWeight: 800, color: T.text, lineHeight: 1.15, marginTop: 4 }}>{widgetTotal}</div>
          </div>
          <div style={{ flex: '1 1 150px', border: `1px solid ${T.line}`, borderRadius: 14, padding: '13px 15px', background: T.bg }}>
            <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '.1em', textTransform: 'uppercase', color: T.faint }}>valid widgets</div>
            <div style={{ fontFamily: mono, fontSize: 28, fontWeight: 800, color: T.text, lineHeight: 1.15, marginTop: 4 }}>{widgetValid}</div>
          </div>
        </div>
        {widgetTypes.length > 0 ? (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 14 }}>
            {widgetTypes.map(([kind, n]) => (
              <Pill key={kind} T={T} color={widgetColor(kind)}>{kind} ×{n}</Pill>
            ))}
          </div>
        ) : (
          <p style={{ fontSize: 13.5, color: T.faint, margin: '14px 0 0' }}>No widget type breakdown was recorded.</p>
        )}
      </Panel>
    </div>
  )
}

export default function QualityPage({ videoId }: { videoId: string | null }) {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
      <div style={{ maxWidth: 1040, margin: '0 auto', padding: narrow ? '14px 16px 80px' : '18px 24px 80px' }}>
        {videoId
          ? <QualityDetail key={videoId} T={T} narrow={narrow} videoId={videoId} />
          : <QualityExplainer T={T} narrow={narrow} />}
      </div>
    </AppShell>
  )
}
