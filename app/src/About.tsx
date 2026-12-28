import type { CSSProperties, ReactNode } from 'react'
import AppShell from './Sidebar'
import { go, mono, useNarrow, useTheme } from './surface'

type Theme = import('./surface').Theme

const REPO = 'https://github.com/8k-Edu/8kEdu'

interface SectionProps {
  T: Theme
  kicker: string
  title: string
  children: ReactNode
}

function Section({ T, kicker, title, children }: SectionProps) {
  return (
    <section style={{ marginTop: 56 }}>
      <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>{kicker}</div>
      <h2 style={{ fontSize: 'clamp(22px,3vw,30px)', letterSpacing: '-.02em', margin: '8px 0 12px' }}>{title}</h2>
      <div style={{ color: T.sub, fontSize: 16, lineHeight: 1.65 }}>{children}</div>
    </section>
  )
}

interface CtaProps {
  T: Theme
  primary?: boolean
  onClick?: () => void
  href?: string
  children: ReactNode
}

function Cta({ T, primary, onClick, href, children }: CtaProps) {
  const style: CSSProperties = { display: 'inline-block', borderRadius: 999, padding: '11px 22px', fontSize: 15, fontWeight: 800,
    cursor: 'pointer', textDecoration: 'none', background: primary ? T.acc : 'transparent',
    color: primary ? T.accText : T.text, border: primary ? 'none' : `1px solid ${T.line}` }
  return href
    ? <a href={href} target="_blank" rel="noopener" style={style}>{children}</a>
    : <button onClick={onClick} style={style}>{children}</button>
}

// Public page for people who have not used 8kEdu yet. Claims stay factual: this page is also
// what gets linked from grant and cloud-credit applications.
export default function About() {
  const [T, theme, setTheme] = useTheme()
  const narrow = useNarrow()
  const card: CSSProperties = { background: T.panel, border: `1px solid ${T.line}`, borderRadius: 16, padding: 18 }
  return (
    <AppShell T={T} theme={theme} setTheme={setTheme}>
      <div style={{ maxWidth: 980, margin: '0 auto', padding: narrow ? '18px 16px 80px' : '48px 28px 96px' }}>
        <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>
          open-source lecture widgets
        </div>
        <h1 style={{ fontSize: 'clamp(32px,5vw,54px)', lineHeight: 1.05, letterSpacing: '-.03em', margin: '12px 0 0', maxWidth: '18ch' }}>
          Lectures you can touch.
        </h1>
        <p style={{ fontSize: 'clamp(16px,2vw,19px)', color: T.sub, lineHeight: 1.6, maxWidth: '58ch', marginTop: 16 }}>
          8kEdu turns a YouTube lecture into interactive widgets pinned to the moment they explain: a matrix you can
          multiply, an attention map you can edit, a softmax with a temperature slider, a Python notebook that runs in
          your browser. Every widget links back to the second of video it came from.
        </p>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginTop: 24 }}>
          <Cta T={T} primary onClick={() => go('v=kCc8FmEb1nY')}>Open the sample lecture →</Cta>
          <Cta T={T} onClick={() => go('view=explore')}>Browse the catalog</Cta>
          <Cta T={T} href={REPO}>Source on GitHub ↗</Cta>
        </div>

        <div role="img" aria-label="demo recording placeholder" style={{ marginTop: 40, aspectRatio: '16/9', borderRadius: 18,
          border: `1px dashed ${T.line}`, background: `linear-gradient(135deg, ${T.acc}14, transparent 60%), ${T.panel}`,
          display: 'grid', placeItems: 'center', color: T.faint, fontFamily: mono, fontSize: 13, textAlign: 'center', padding: 20 }}>
          demo recording goes here: lecture plays, a widget appears beside it, the learner drags a slider
        </div>

        <Section T={T} kicker="how it works" title="From a video to widgets in one pass">
          <div style={{ display: 'grid', gridTemplateColumns: narrow ? '1fr' : 'repeat(3, 1fr)', gap: 14 }}>
            {[
              ['1 · ingest', 'The transcript, chapters and keyframes are pulled from the lecture.'],
              ['2 · analyze', 'A vision-language model reads each keyframe with the words around it and writes a widget spec as JSON.'],
              ['3 · play', 'The app renders each spec live on the timeline. Learners edit, remix, share and export it.'],
            ].map(([h, body]) => (
              <div key={h} style={card}>
                <div style={{ fontFamily: mono, fontSize: 12, color: T.acc, fontWeight: 700 }}>{h}</div>
                <div style={{ fontSize: 14.5, marginTop: 8 }}>{body}</div>
              </div>
            ))}
          </div>
          <p style={{ marginTop: 14 }}>
            Each analysed lecture adds to a shared concept graph, so the next lecture that covers the same idea costs
            fewer model calls. Moments export to Jupyter, Markdown, slides and Anki.
          </p>
        </Section>

        <Section T={T} kicker="browser extension" title="Works on the YouTube page you already have open">
          The Chrome extension adds a side panel to YouTube. Point at a figure on the paused frame and it becomes a
          widget, without ingesting the whole video first. It can run against a model on your own machine, your own
          API key, or the 8kEdu server.{' '}
          <a href={`${REPO}/tree/dev/extension#readme`} target="_blank" rel="noopener" style={{ color: T.acc }}>Install it from source ↗</a>
        </Section>

        <Section T={T} kicker="the catalog" title="The lectures worth your time, already sorted">
          The Explore feed and Library index talks that Hacker News commenters keep recommending (HackerTube) and a
          hand-tiered list of educational channels (TristanTube), with summaries and key points as transcripts are
          collected. Follow feeds by area, topic or channel, and open any lecture as a video page or a study guide.
          <div style={{ marginTop: 14 }}><Cta T={T} onClick={() => go('view=library')}>Open the library</Cta></div>
        </Section>

        <Section T={T} kicker="open source" title="MIT licensed, built in the open">
          The pipeline, the server, the app and the extension are all in one public repository under the MIT license.
          The widget spec is documented as a JSON Schema, and third-party widget kinds can plug in through a sandboxed
          plugin API. Run it locally with <code style={{ fontFamily: mono }}>uv sync</code> and{' '}
          <code style={{ fontFamily: mono }}>npm run dev</code>, or self-host it on one server.
          <div style={{ marginTop: 14, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            <Cta T={T} href={REPO}>Read the code ↗</Cta>
            <Cta T={T} href={`${REPO}/blob/dev/AGENTS.md`}>Contribute ↗</Cta>
          </div>
        </Section>

        <div style={{ marginTop: 40, color: T.faint, fontSize: 12.5 }}>
          Inference supported by <a href="https://bf16.ai" target="_blank" rel="noopener" style={{ color: T.acc }}>bf16.ai</a>.
        </div>
      </div>
    </AppShell>
  )
}
