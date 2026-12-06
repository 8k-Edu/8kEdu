// @ts-check
import React, { useEffect, useRef, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import markUrl from './assets/mark.png'
import { P, mono, thumb } from './surface.jsx'

/** @typedef {import('./surface.jsx').Theme} Theme */

/** @typedef {(id: string) => void} OpenVideo */

/**
 * @typedef {object} GalleryVideo
 * @property {string} id
 * @property {string} title
 * @property {{ count: string, mix: [string, number][], peek: [string, string, string][] }} inside
 * @property {string} [tag]
 * @property {boolean} [agent]
 */

/**
 * @typedef {object} Scene
 * @property {string} key
 * @property {() => React.ReactElement} C
 * @property {string} title
 * @property {string} blurb
 */

// ambient attention-field — the app's own widget, alive, reacting to the cursor
/** @param {{ light?: boolean }} props */
export function AttentionField({ light = false }) {
  const ref = useRef(/** @type {HTMLCanvasElement|null} */ (null))
  useEffect(() => {
    const cv = ref.current
    const ctx = cv?.getContext('2d')
    const parent = cv?.parentElement
    if (!cv || !ctx || !parent) return
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    let raf = 0, t = 0, mx = -999, my = -999, w = 0, h = 0, cols = 0, rows = 0
    const GAP = 6, CELL = 26
    const resize = () => {
      const r = parent.getBoundingClientRect()
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      w = r.width; h = r.height
      cv.width = w * dpr; cv.height = h * dpr; cv.style.width = w + 'px'; cv.style.height = h + 'px'
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      cols = Math.ceil(w / (CELL + GAP)) + 1; rows = Math.ceil(h / (CELL + GAP)) + 1
    }
    resize(); window.addEventListener('resize', resize)
    const onMove = (/** @type {PointerEvent} */ e) => { const r = cv.getBoundingClientRect(); mx = e.clientX - r.left; my = e.clientY - r.top }
    const onLeave = () => { mx = -999; my = -999 }
    parent.addEventListener('pointermove', onMove)
    parent.addEventListener('pointerleave', onLeave)
    const draw = () => {
      ctx.clearRect(0, 0, w, h)
      for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
        const x = i * (CELL + GAP), y = j * (CELL + GAP)
        let v = 0.5 + 0.5 * Math.sin(t * 0.9 + i * 0.55 + j * 0.4 + Math.sin(t * 0.3 + j))
        v *= 0.35
        const dx = x + CELL / 2 - mx, dy = y + CELL / 2 - my
        const glow = Math.exp(-(dx * dx + dy * dy) / 9000)
        const lit = Math.min(1, v + glow * 0.95)
        if (light) {
          const g = Math.round(150 - lit * 60), rr = Math.round(120 - lit * 90), b = Math.round(110 - lit * 90)
          ctx.fillStyle = `rgba(${rr},${g},${b},${0.05 + lit * 0.5})`
        } else {
          const g = Math.round(90 + lit * 150), rr = Math.round(20 + lit * 40), b = Math.round(15 + lit * 40)
          ctx.fillStyle = `rgba(${rr},${g},${b},${0.10 + lit * 0.82})`
        }
        const s = CELL * (0.62 + lit * 0.38), o = (CELL - s) / 2
        ctx.beginPath(); ctx.roundRect(x + o, y + o, s, s, 5); ctx.fill()
      }
      t += 0.016
      raf = requestAnimationFrame(draw)
    }
    if (reduced) { t = 2; draw(); cancelAnimationFrame(raf) } else draw()
    return () => { cancelAnimationFrame(raf); window.removeEventListener('resize', resize)
      parent.removeEventListener('pointermove', onMove); parent.removeEventListener('pointerleave', onLeave) }
  }, [light])
  return <canvas ref={ref} style={{ position: 'absolute', inset: 0, display: 'block' }} aria-hidden="true" />
}

// 8kEdu mark — a pixel grid that "upscales": dim/sparse corner → bright/dense corner (720p → 8K)
/** @param {{ size?: number, wordColor?: string }} props */
export function Logo({ size = 40, wordColor = '#f2f6ec' }) {
  // brand mark: play-button dissolving into the pixel-8 (assets/mark.png, transparent)
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: size * 0.3 }}>
      <motion.img src={markUrl} alt="8kEdu logo" width={Math.round(size * 1.07)} height={size}
        style={{ display: 'block', objectFit: 'contain' }}
        initial={{ opacity: 0, scale: 0.6, rotate: -8 }} animate={{ opacity: 1, scale: 1, rotate: 0 }}
        transition={{ type: 'spring', stiffness: 220, damping: 16 }} />
      <span style={{ fontSize: size * 0.7, fontWeight: 800, letterSpacing: '-.03em', color: wordColor }}>
        <span style={{ color: '#63b524' }}>8k</span>Edu
      </span>
    </span>
  )
}

// ————— the "drop a lecture → artifacts burst out" showcase —————
// Every card is a hand-drawn mini-render of a REAL artifact (real code, real numbers,
// real frames from the lecture) — not an icon.
/** @type {import('react').CSSProperties} */
const cardBase = { width: 196, height: 162, borderRadius: 14, overflow: 'hidden', flexShrink: 0, position: 'relative', boxShadow: '0 18px 40px -18px rgba(0,0,0,.55)' }
/**
 * @param {object} props
 * @param {React.ReactNode} props.children
 * @param {string} [props.color]
 */
const Badge = ({ children, color = '#7bd33f' }) => (
  <span style={{ position: 'absolute', top: 8, left: 8, zIndex: 2, fontFamily: mono, fontSize: 9, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', background: '#0a0d08d9', color, borderRadius: 5, padding: '3px 7px' }}>{children}</span>
)

const NotebookCard = () => (
  <div style={{ ...cardBase, background: '#0d1117', border: '1px solid #26302a' }}>
    <Badge>notebook</Badge>
    <div style={{ display: 'flex', gap: 4, padding: '9px 10px 6px', justifyContent: 'flex-end' }}>
      {['#ff5f57', '#febc2e', '#28c840'].map(c => <span key={c} style={{ width: 7, height: 7, borderRadius: 4, background: c }} />)}
    </div>
    <pre style={{ margin: 0, padding: '2px 12px', fontFamily: mono, fontSize: 8.5, lineHeight: 1.55 }}>
      <span style={{ color: '#ff7b72' }}>import</span><span style={{ color: '#c9d1d9' }}> numpy </span><span style={{ color: '#ff7b72' }}>as</span><span style={{ color: '#c9d1d9' }}> np{'\n'}</span>
      <span style={{ color: '#c9d1d9' }}>T = </span><span style={{ color: '#79c0ff' }}>8{'\n'}</span>
      <span style={{ color: '#c9d1d9' }}>tril = np.tril(np.ones((T,T))){'\n'}</span>
      <span style={{ color: '#c9d1d9' }}>wei = tril / tril.</span><span style={{ color: '#d2a8ff' }}>sum</span><span style={{ color: '#c9d1d9' }}>(1)</span>
    </pre>
    <div style={{ margin: '6px 12px', padding: '6px 8px', background: '#010409', borderRadius: 7, fontFamily: mono, fontSize: 8, color: '#7ee787', lineHeight: 1.5 }}>
      [[1.  0.  0. ]{'\n'} [0.5 0.5 0. ]{'\n'} [0.33 0.33 0.33]]
    </div>
    <div style={{ position: 'absolute', right: 12, bottom: 10, display: 'flex', alignItems: 'flex-end', gap: 3, height: 26 }}>
      {[10, 16, 22, 26].map((h, i) => <span key={i} style={{ width: 9, height: h, background: `rgba(126,231,135,${.4 + i * .15})`, borderRadius: 2 }} />)}
    </div>
  </div>
)

const MindmapCard = () => (
  <div style={{ ...cardBase, background: '#0c130f', border: '1px solid #26302a' }}>
    <Badge>mind map</Badge>
    <svg viewBox="0 0 216 172" style={{ width: '100%', height: '100%' }}>
      {[
        'M108,88 C88,70 70,62 50,54', 'M108,88 C128,68 148,60 168,50',
        'M108,88 C84,108 66,116 46,124', 'M108,88 C132,110 152,118 172,126', 'M108,88 C110,58 110,44 108,30',
      ].map((d, i) => <path key={i} d={d} stroke="#3f5a33" strokeWidth="1.4" fill="none" />)}
      {(/** @type {[number, number, string, string, string][]} */ ([
        [108, 88, 'attention', '#8ee23e', '#12240c'],
        [50, 50, 'queries', '#c9d1d9', '#161d18'], [170, 46, 'keys', '#c9d1d9', '#161d18'],
        [44, 128, 'values', '#c9d1d9', '#161d18'], [174, 130, 'softmax', '#c9d1d9', '#161d18'], [108, 26, 'heads ×8', '#c9d1d9', '#161d18'],
      ])).map(([x, y, t, fg, bgc], i) => (
        <g key={i}>
          <rect x={x - (i === 0 ? 34 : 26)} y={y - 11} width={i === 0 ? 68 : 52} height={22} rx={11} fill={bgc} stroke={i === 0 ? '#8ee23e' : '#2c3a2e'} strokeWidth={i === 0 ? 1.4 : 1} />
          <text x={x} y={y + 3.5} textAnchor="middle" fontFamily={mono} fontSize={i === 0 ? 10 : 9} fill={fg} fontWeight={i === 0 ? 700 : 400}>{t}</text>
        </g>
      ))}
    </svg>
  </div>
)

const FlashcardCard = () => (
  <div style={{ ...cardBase, background: 'linear-gradient(160deg,#182013,#0e1410)', border: '1px solid #26302a', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
    <Badge>flashcards</Badge>
    <div style={{ position: 'absolute', width: 158, height: 104, borderRadius: 10, background: '#e8e4d5', transform: 'rotate(6deg) translate(10px,8px)' }} />
    <div style={{ position: 'relative', width: 162, height: 108, borderRadius: 10, background: '#f7f4e9', transform: 'rotate(-2.5deg)', padding: '12px 14px', boxShadow: '0 8px 18px -8px rgba(0,0,0,.5)' }}>
      <div style={{ fontFamily: mono, fontSize: 8.5, color: '#8a8467', letterSpacing: '.1em' }}>CARD 12 / 55</div>
      <div style={{ fontSize: 12.5, fontWeight: 700, color: '#1d2416', lineHeight: 1.35, marginTop: 6 }}>
        What does temperature do to softmax?
      </div>
      <div style={{ position: 'absolute', bottom: 10, right: 14, fontFamily: mono, fontSize: 9, color: '#5c9500', fontWeight: 700 }}>flip ›</div>
    </div>
  </div>
)

const ChartCard = () => (
  <div style={{ ...cardBase, background: '#fbfdf8', border: '1px solid #d7e0cc' }}>
    <Badge color="#3f8f18">charts</Badge>
    <svg viewBox="0 0 216 172" style={{ width: '100%', height: '100%' }}>
      {[40, 72, 104, 136].map(y => <line key={y} x1="26" y1={y} x2="200" y2={y} stroke="#e4ebdb" strokeWidth="1" />)}
      {[54, 92, 130, 168].map((x, i) => <rect key={x} x={x} y={140 - [26, 52, 34, 66][i]} width="18" height={[26, 52, 34, 66][i]} rx="3" fill="#bfe39b" />)}
      <path d="M28,132 C70,132 84,128 104,104 C124,80 150,48 198,38" stroke="#3f8f18" strokeWidth="2.6" fill="none" strokeLinecap="round" />
      <circle cx="198" cy="38" r="4" fill="#3f8f18" />
      <text x="30" y="160" fontFamily={mono} fontSize="9.5" fill="#7c8a6e">GELU(x) · from 106:38</text>
    </svg>
  </div>
)

const DashboardCard = () => (
  <div style={{ ...cardBase, background: '#0b0f14', border: '1px solid #26302a' }}>
    <Badge>dashboard</Badge>
    <div style={{ display: 'flex', gap: 7, padding: '28px 10px 0' }}>
      <div style={{ flex: 1.25 }}>
        {/* Keyframes are private: vite.config.js 404s /<id>/frames/*, so only the public
            thumbnail can stand in for the player here. */}
        <img src={thumb('kCc8FmEb1nY')} alt="" style={{ width: '100%', aspectRatio: '16/9', objectFit: 'cover', borderRadius: 6, border: '1px solid #22292f' }} />
        <div style={{ position: 'relative', height: 10, background: '#141a21', borderRadius: 5, marginTop: 6 }}>
          {[12, 25, 38, 55, 63, 78, 90].map((p, i) => (
            <span key={p} style={{ position: 'absolute', left: `${p}%`, top: 2, width: 3, height: 6, borderRadius: 2, background: ['#b48eff', '#ffab70', '#79c0ff', '#56d364', '#79c0ff', '#ff9bce', '#e3b341'][i] }} />
          ))}
        </div>
      </div>
      <div style={{ flex: 1 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 3 }}>
          {[0.9, 0.2, 0.15, 0.5, 0.95, 0.3, 0.25, 0.6, 0.85].map((v, i) => (
            <span key={i} style={{ aspectRatio: '1', borderRadius: 3, background: `rgba(123,211,63,${v})` }} />
          ))}
        </div>
        <div style={{ height: 5, background: '#141a21', borderRadius: 3, marginTop: 8, position: 'relative' }}>
          <span style={{ position: 'absolute', left: '58%', top: -3, width: 11, height: 11, borderRadius: 6, background: '#7bd33f' }} />
        </div>
        <div style={{ fontFamily: mono, fontSize: 7.5, color: '#5d6b78', marginTop: 7 }}>T = 1.85 · live</div>
      </div>
    </div>
    <div style={{ position: 'absolute', bottom: 9, left: 10, fontFamily: mono, fontSize: 8, color: '#56d364' }}>55 touchable moments</div>
  </div>
)

const SheetCard = () => (
  <div style={{ ...cardBase, background: '#ffffff', border: '1px solid #d7e0cc' }}>
    <Badge color="#3f8f18">sheets</Badge>
    <table style={{ width: '100%', marginTop: 26, borderCollapse: 'collapse', fontFamily: mono, fontSize: 8.5 }}>
      <thead><tr style={{ background: '#eef4e6' }}>
        {['', 'A', 'B', 'C'].map(h => <th key={h} style={{ border: '1px solid #e0e8d6', padding: '3px 6px', color: '#7c8a6e', fontWeight: 600 }}>{h}</th>)}
      </tr></thead>
      <tbody>
        {[['1', 'home price', '$300,000', ''], ['2', 'down', '10%', '$30,000'], ['3', 'rate', '6.5%', ''], ['4', 'PMI / mo', '$112.50', '⚠'], ['5', 'payment', '$1,908.82', '✓']].map(r => (
          <tr key={r[0]}>{r.map((c, j) => (
            <td key={j} style={{ border: '1px solid #e8eee0', padding: '3px 6px', color: j === 0 ? '#a9b59c' : c.startsWith('$1,9') ? '#3f8f18' : '#333d2b', fontWeight: c.startsWith('$1,9') ? 700 : 400, background: j === 0 ? '#f6f9f1' : '#fff' }}>{c}</td>
          ))}</tr>
        ))}
      </tbody>
    </table>
  </div>
)

const SlidesCard = () => (
  <div style={{ ...cardBase, background: '#10150f', border: '1px solid #26302a', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
    <Badge>slides</Badge>
    <div style={{ position: 'absolute', width: 150, height: 96, borderRadius: 8, background: '#232b1e', transform: 'translate(14px,12px) rotate(4deg)' }} />
    <div style={{ position: 'absolute', width: 150, height: 96, borderRadius: 8, background: '#2e3627', transform: 'translate(7px,6px) rotate(2deg)' }} />
    <div style={{ position: 'relative', width: 156, height: 100, borderRadius: 8, background: '#fbfdf8', padding: '12px 14px', boxShadow: '0 10px 22px -10px rgba(0,0,0,.6)' }}>
      <div style={{ fontSize: 11.5, fontWeight: 800, color: '#1d2416', letterSpacing: '-.01em' }}>Self-Attention</div>
      <div style={{ width: 34, height: 3, background: '#7bd33f', borderRadius: 2, margin: '5px 0 8px' }} />
      {[86, 70, 78].map((w, i) => <div key={i} style={{ width: w, height: 4, background: '#dde5d3', borderRadius: 2, marginTop: 5 }} />)}
      <div style={{ position: 'absolute', bottom: 8, right: 12, fontFamily: mono, fontSize: 8, color: '#a9b59c' }}>12 / 18</div>
    </div>
  </div>
)

const ConceptCard = () => (
  <div style={{ ...cardBase, background: 'linear-gradient(150deg,#15240c,#0a1206)', border: '1px solid #2c4318', padding: '30px 18px 16px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
    <Badge>key idea</Badge>
    <div style={{ fontSize: 34, lineHeight: .8, color: '#7bd33f', fontFamily: 'Georgia,serif' }}>“</div>
    <div style={{ fontSize: 13.5, fontWeight: 650, color: '#e9f2df', lineHeight: 1.45, fontStyle: 'italic' }}>
      Attention is just a data-dependent weighted average.
    </div>
    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
      <span style={{ fontFamily: mono, fontSize: 9, background: '#1f6feb26', color: '#79c0ff', borderRadius: 4, padding: '2px 6px' }}>57:11</span>
      <span style={{ fontFamily: mono, fontSize: 9, color: '#66735b' }}>Karpathy · Let's build GPT</span>
    </div>
  </div>
)

// creator studio — artifacts get remixed into decks, posts, threads
const RemixCard = () => (
  <div style={{ ...cardBase, background: '#101509', border: '1px solid #2c4318', padding: '26px 12px 10px' }}>
    <Badge>creator studio</Badge>
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, height: '100%' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
        {[['▤', 'chart'], ['❝', 'quote'], ['⌗', 'code']].map(([g, t]) => (
          <div key={t} style={{ display: 'flex', gap: 5, alignItems: 'center', background: '#1a2213', border: '1px solid #2c3a24', borderRadius: 7, padding: '5px 8px' }}>
            <span style={{ color: '#8ee23e', fontSize: 11 }}>{g}</span>
            <span style={{ fontFamily: mono, fontSize: 8.5, color: '#b9c7ab' }}>{t}</span>
          </div>
        ))}
      </div>
      <div style={{ color: '#7bd33f', fontSize: 16 }}>→</div>
      <div style={{ flex: 1, alignSelf: 'stretch', display: 'flex', flexDirection: 'column', gap: 5, paddingBottom: 4 }}>
        <div style={{ flex: 1.5, background: '#fbfdf8', borderRadius: 7, padding: '7px 9px' }}>
          <div style={{ fontSize: 8.5, fontWeight: 800, color: '#1d2416' }}>Your next talk</div>
          <div style={{ width: 26, height: 2.5, background: '#7bd33f', borderRadius: 2, margin: '3px 0 5px' }} />
          <div style={{ display: 'flex', gap: 4 }}>
            <span style={{ flex: 1, height: 22, background: '#e4ebda', borderRadius: 4 }} />
            <span style={{ flex: 1, height: 22, background: '#cfe6b4', borderRadius: 4 }} />
          </div>
        </div>
        <div style={{ flex: 1, background: '#151b0e', border: '1px solid #2c3a24', borderRadius: 7, padding: '5px 9px' }}>
          <div style={{ fontFamily: mono, fontSize: 7.5, color: '#8ee23e' }}>@you · thread 🧵</div>
          <div style={{ width: '85%', height: 3.5, background: '#2c3a24', borderRadius: 2, marginTop: 4 }} />
          <div style={{ width: '60%', height: 3.5, background: '#2c3a24', borderRadius: 2, marginTop: 3 }} />
        </div>
      </div>
    </div>
  </div>
)

/** @type {Scene[]} */
const SCENES = [
  { key: 'dashboard', C: DashboardCard, title: 'A dashboard you can touch', blurb: 'Every figure in the video becomes a live widget beside the player — drag the matrix, sweep the temperature, watch it recompute.' },
  { key: 'notebook', C: NotebookCard, title: 'Notebooks with the video\'s own code', blurb: 'The code on screen becomes runnable Python in your browser — sliders wired to the variables. Export to Jupyter for tonight\'s lab.' },
  { key: 'mindmap', C: MindmapCard, title: 'The lecture\'s concept graph', blurb: 'See how every idea hangs together — one glance instead of two hours of scrubbing.' },
  { key: 'flashcards', C: FlashcardCard, title: 'Flashcards that mint themselves', blurb: 'Key questions extracted per chapter, scheduled for spaced recall. Study the lecture, not your notes.' },
  { key: 'chart', C: ChartCard, title: 'Every plot, re-plotted live', blurb: 'Curves from the whiteboard become interactive charts — with the exact values the speaker used.' },
  { key: 'sheet', C: SheetCard, title: 'The speaker\'s numbers, editable', blurb: 'Financial and data examples land as sheets — swap in your own numbers and re-run the scenario.' },
  { key: 'slides', C: SlidesCard, title: 'A deck in one click', blurb: 'Selected moments become slides — each one linking back to its live widget for in-class play.' },
  { key: 'concept', C: ConceptCard, title: 'Key ideas, quotable', blurb: 'The claims that matter, timestamped and cited — ready for your notes or your newsletter.' },
  { key: 'remix', C: RemixCard, title: 'Creator studio: remix everything', blurb: 'Creators and educators reuse any artifact — charts into decks, quotes into threads, notebooks into courses. One lecture, endless content.' },
]

// a continuously flowing river of artifacts — never parks, slows on hover
/** @param {{ T: Theme }} props */
export function ArtifactCarousel({ T }) {
  const reduced = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const refs = useRef(/** @type {(HTMLDivElement|null)[]} */ ([]))
  const wrapRef = useRef(/** @type {HTMLDivElement|null} */ (null))
  const [centerIdx, setCenterIdx] = useState(0)
  const st = useRef({ t: 0, target: 0, hover: false, last: 0, center: 0 })
  const GAP = 252
  const TOTAL = SCENES.length * GAP
  useEffect(() => {
    if (reduced) return
    const s = st.current
    s.t = s.target = -TOTAL / 2 // scene 0 starts centered
    let raf = 0
    const frame = (/** @type {number} */ now) => {
      const dt = Math.min(.05, (now - (s.last || now)) / 1000)
      s.last = now
      if (!s.hover) s.target += 34 * dt // the river's pace
      s.t += (s.target - s.t) * Math.min(1, dt * 5)
      const stageW = wrapRef.current ? wrapRef.current.offsetWidth : 880
      SCENES.forEach((sc, i) => {
        const el = refs.current[i]
        if (!el) return
        const c = ((((i * GAP - s.t) % TOTAL) + TOTAL) % TOTAL) - TOTAL / 2
        const a = Math.abs(c)
        const scale = Math.max(.74, 2.05 - a * .0052)
        el.style.transform = `translateX(${c}px) translateY(${a * .1}px) rotateY(${Math.max(-30, Math.min(30, -c * .075))}deg) scale(${scale})`
        el.style.opacity = a > stageW / 2 + 80 ? '0' : String(Math.max(.15, 1 - a * .0028))
        el.style.zIndex = String(Math.max(1, 200 - Math.round(a)))
        if (a < GAP / 2 && s.center !== i) { s.center = i; setCenterIdx(i) }
      })
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [reduced])
  const S = SCENES[centerIdx]
  /** @type {import('react').CSSProperties} */
  const arrow = {
    background: T.panel, border: `1px solid ${T.line}`, color: T.text, width: 44, height: 44,
    borderRadius: 999, fontSize: 18, cursor: 'pointer', flexShrink: 0, zIndex: 6,
  }
  return (
    <div style={{ padding: '54px 0 26px', textAlign: 'center' }}
      onMouseEnter={() => { st.current.hover = true }} onMouseLeave={() => { st.current.hover = false }}>
      <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>what comes out</div>
      <h2 style={{ fontSize: 'clamp(24px,3.4vw,34px)', color: T.text, letterSpacing: '-.02em', margin: '10px auto 0', maxWidth: '26ch', textWrap: 'balance' }}>
        Eight artifacts. One drop.
      </h2>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'clamp(6px,2vw,20px)', marginTop: 6 }}>
        <button aria-label="previous" onClick={() => { st.current.target -= GAP }} style={arrow}>‹</button>
        <div ref={wrapRef} style={{ position: 'relative', width: 'min(880px, 82vw)', height: 486, overflow: 'hidden', perspective: 1300 }}>
          {SCENES.map((Sc, i) => (
            <div key={Sc.key} ref={el => { refs.current[i] = el }}
              style={{ position: 'absolute', left: '50%', top: 112, marginLeft: -98,
                transformStyle: 'preserve-3d', willChange: 'transform, opacity',
                ...(reduced && i !== 0 ? { display: 'none' } : null),
                ...(reduced && i === 0 ? { transform: 'scale(2.05)' } : null) }}>
              <Sc.C />
            </div>
          ))}
          <AnimatePresence mode="wait">
            <motion.div key={S.key}
              initial={reduced ? false : { opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8, transition: { duration: .18 } }}
              style={{ position: 'absolute', left: 0, right: 0, bottom: 0 }}>
              <div style={{ color: T.text, fontSize: 19, fontWeight: 750 }}>{S.title}</div>
              <div style={{ color: T.muted, fontSize: 13.5, lineHeight: 1.5, maxWidth: '48ch', margin: '5px auto 0' }}>{S.blurb}</div>
            </motion.div>
          </AnimatePresence>
        </div>
        <button aria-label="next" onClick={() => { st.current.target += GAP }} style={arrow}>›</button>
      </div>
    </div>
  )
}

// typewriter headline — types itself when scrolled into view, caret keeps blinking
/**
 * @param {object} props
 * @param {string} props.text
 * @param {Theme} props.T
 */
export function TypeTitle({ text, T }) {
  const ref = useRef(/** @type {HTMLHeadingElement|null} */ (null))
  const [on, setOn] = useState(false)
  const [n, setN] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ob = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setOn(true); ob.disconnect() } }, { rootMargin: '-40px' })
    ob.observe(el)
    return () => ob.disconnect()
  }, [])
  useEffect(() => {
    if (!on || n >= text.length) return
    const id = setTimeout(() => setN(x => x + 1), 55)
    return () => clearTimeout(id)
  }, [on, n, text])
  return (
    <h2 ref={ref} style={{ fontSize: 'clamp(24px,3.4vw,34px)', color: T.text, letterSpacing: '-.02em', margin: '10px auto 4px' }}>
      <span style={{ position: 'relative', display: 'inline-block' }}>
        <span style={{ visibility: 'hidden' }}>{text}</span>
        <span style={{ position: 'absolute', left: 0, top: 0, width: '100%', textAlign: 'left' }}>
          {text.slice(0, n)}
          <motion.span animate={{ opacity: [1, 0, 1] }} transition={{ duration: .9, repeat: Infinity }}
            style={{ display: 'inline-block', width: '.5ch', height: '.9em', background: T.acc, verticalAlign: '-0.08em', marginLeft: 3, borderRadius: 2 }} />
        </span>
      </span>
    </h2>
  )
}

// animated vector backdrops for the market tiles — one little world per persona
/**
 * @param {object} props
 * @param {string} props.kind
 * @param {string} props.color
 */
export function MarketBG({ kind, color }) {
  /** @type {import('react').CSSProperties} */
  const wrap = { position: 'absolute', inset: 0, pointerEvents: 'none', overflow: 'hidden', zIndex: 0 }
  if (kind === 'student') return ( // math drifting up from tonight's lab
    <div style={wrap} aria-hidden="true">
      {['∑', '∫', 'π', '∂', 'x²'].map((g, i) => (
        <motion.span key={i}
          animate={{ y: [16, -110], opacity: [0, .85, 0] }}
          transition={{ duration: 5.5 + i * 1.1, repeat: Infinity, delay: i * 1.2, ease: 'linear' }}
          style={{ position: 'absolute', bottom: -14, left: `${10 + i * 19}%`, fontFamily: mono,
            fontSize: 16 + (i % 3) * 7, fontWeight: 700, color: color + '30' }}>{g}</motion.span>
      ))}
    </div>
  )
  if (kind === 'teacher') return ( // a deck shuffling itself
    <div style={wrap} aria-hidden="true">
      {[0, 1, 2].map(i => (
        <motion.span key={i}
          animate={{ y: [0, -5, 0], opacity: [.5, 1, .5] }}
          transition={{ duration: 3.4, repeat: Infinity, delay: i * .55, ease: 'easeInOut' }}
          style={{ position: 'absolute', right: 12 + i * 12, bottom: 8 + i * 10, width: 62, height: 40,
            border: `1.5px solid ${color}38`, borderRadius: 6, background: color + '0d' }}>
          <span style={{ display: 'block', margin: '7px 8px 0', height: 3, borderRadius: 2, background: color + '45', width: 26 }} />
          <span style={{ display: 'block', margin: '4px 8px 0', height: 2, borderRadius: 2, background: color + '2b', width: 38 }} />
        </motion.span>
      ))}
    </div>
  )
  if (kind === 'creator') return ( // an equalizer that never stops
    <div style={wrap} aria-hidden="true">
      {[...Array(9)].map((_, i) => (
        <motion.span key={i}
          animate={{ scaleY: [.25, 1, .4, .85, .25] }}
          transition={{ duration: 2.1 + (i % 4) * .35, repeat: Infinity, delay: i * .13, ease: 'easeInOut' }}
          style={{ position: 'absolute', bottom: 0, left: `${7 + i * 10}%`, width: 5, height: 36,
            transformOrigin: 'bottom', background: color + '38', borderRadius: '3px 3px 0 0' }} />
      ))}
    </div>
  )
  return ( // researcher — a constellation of findings
    <svg viewBox="0 0 220 170" preserveAspectRatio="xMidYMid slice" aria-hidden="true" style={wrap}>
      {[[30, 128, 80, 62], [80, 62, 158, 98], [158, 98, 122, 146], [80, 62, 190, 34]].map(([x1, y1, x2, y2], i) => (
        <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke={color} strokeWidth="1" opacity=".14" />
      ))}
      {[[30, 128, 4], [80, 62, 5], [158, 98, 4], [122, 146, 3], [190, 34, 3.5]].map(([cx, cy, r], i) => (
        <motion.circle key={i} cx={cx} cy={cy} r={r} fill={color}
          animate={{ opacity: [.15, .55, .15] }}
          transition={{ duration: 2.6, repeat: Infinity, delay: i * .5, ease: 'easeInOut' }} />
      ))}
    </svg>
  )
}

const HOW_STEPS = [
  { n: '01', title: 'Drop a lecture', body: 'Paste any YouTube link — a 2-hour course or a 10-minute explainer. Any topic.', tag: 'you · 5 seconds' },
  { n: '02', title: 'The agent watches it', body: 'Nemotron Omni reads the frames and transcript — every figure, equation and code block, with the speaker\'s actual numbers.', tag: 'agent · vision + reasoning' },
  { n: '03', title: 'Artifacts appear', body: 'A touchable dashboard, runnable notebooks, flashcards, mind maps, charts, sheets and slides — minted from the video itself.', tag: 'agent · builds & verifies' },
  { n: '04', title: 'Learn, remix, repeat', body: 'Tweak and run everything. Export to Jupyter, decks or threads. The agent keeps watching for new uploads on a heartbeat.', tag: 'you + agent · forever' },
]

/** @param {{ T: Theme }} props */
export function HowItWorks({ T }) {
  return (
    <div style={{ maxWidth: 940, margin: '0 auto', padding: '54px 24px 10px' }}>
      <div style={{ textAlign: 'center' }}>
        <div style={{ fontFamily: mono, fontSize: 12, letterSpacing: '.2em', textTransform: 'uppercase', color: T.acc }}>how it works</div>
        <h2 style={{ fontSize: 'clamp(24px,3.4vw,34px)', color: T.text, letterSpacing: '-.02em', margin: '10px auto 26px', maxWidth: '28ch', textWrap: 'balance' }}>
          From link to lab in one drop.
        </h2>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 12 }}>
        {HOW_STEPS.map((s, i) => (
          <motion.div key={s.n}
            initial={{ opacity: 0, y: 22 }} whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true, margin: '-60px' }}
            transition={{ delay: i * 0.1, type: 'spring', stiffness: 160, damping: 20 }}
            className="edu-card"
            style={{ position: 'relative', background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: '18px 16px 16px' }}>
            <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
              <span style={{ fontFamily: mono, fontSize: 26, fontWeight: 800, color: T.acc, letterSpacing: '-.02em' }}>{s.n}</span>
              {i < HOW_STEPS.length - 1 && <span style={{ color: T.faint, fontSize: 16 }}>→</span>}
            </div>
            <div style={{ color: T.text, fontSize: 15.5, fontWeight: 750, marginTop: 8 }}>{s.title}</div>
            <div style={{ color: T.muted, fontSize: 12.5, lineHeight: 1.55, marginTop: 6 }}>{s.body}</div>
            <div style={{ fontFamily: mono, fontSize: 9.5, color: T.faint, marginTop: 12, letterSpacing: '.06em', textTransform: 'uppercase' }}>{s.tag}</div>
          </motion.div>
        ))}
      </div>
    </div>
  )
}

// the hero loop — a lecture pours into the funnel, an artifact comes out. Forever.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {OpenVideo} props.onOpen
 */
export function HeroDrop({ T, onOpen }) {
  const reduced = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const [cycle, setCycle] = useState(0)
  useEffect(() => {
    if (reduced) return
    const id = setInterval(() => setCycle(c => c + 1), 4400)
    return () => clearInterval(id)
  }, [reduced])
  const scene = SCENES[cycle % SCENES.length]
  const Art = scene.C
  // shelf of artifacts already minted this session (newest right)
  /** @type {{ s: Scene, k: number }[]} */
  const made = []
  for (let k = Math.max(0, cycle - 6); k < cycle; k++) made.push({ s: SCENES[k % SCENES.length], k })
  return (
    <div style={{ position: 'relative', marginTop: 6 }}>
      <div style={{ position: 'relative', height: 545 }}>
        {/* funnel */}
        <svg width="640" height="250" viewBox="0 0 640 250" aria-hidden="true"
          style={{ position: 'absolute', top: 30, left: '50%', transform: 'translateX(-50%)', zIndex: 0, maxWidth: '96vw' }}>
          <path d="M20,6 L620,6 L365,150 L365,244 L275,244 L275,150 Z"
            fill={T.panel} stroke={T.line} strokeWidth="1.8" opacity=".9" />
          <path d="M20,6 L620,6" stroke={T.acc} strokeWidth="2.5" opacity=".55" />
          {/* mouth flash when the lecture lands */}
          {!reduced && (
            <motion.path key={`flash-${cycle}`} d="M20,6 L620,6" stroke={T.acc} strokeWidth="4"
              initial={{ opacity: 0 }} animate={{ opacity: [0, .95, 0] }}
              transition={{ delay: 1.35, duration: .55 }} />
          )}
        </svg>
        {/* the lecture card — arcs in, sinks into the throat */}
        <motion.button key={`vid-${cycle}`} onClick={() => onOpen('kCc8FmEb1nY')}
          initial={reduced ? false : { x: -340, y: -170, opacity: 0, rotate: -16 }}
          animate={reduced ? { opacity: 1 } : {
            x: [-340, -220, -95, -10, 0, 0],
            y: [-170, -150, -85, -14, 0, 92],
            rotate: [-16, -11, -5, 1, 0, 0],
            scale: [1, 1, 1, 1, .92, .26],
            opacity: [0, 1, 1, 1, 1, 0],
          }}
          transition={{ delay: .15, duration: 1.55, times: [0, .2, .42, .6, .7, 1], ease: 'easeIn' }}
          style={{ position: 'absolute', top: 0, left: '50%', marginLeft: -125, width: 250, zIndex: 2,
            background: T.panel, border: `1px solid ${T.line}`, borderRadius: 13, padding: 7, cursor: 'pointer',
            textAlign: 'left', overflow: 'hidden', boxShadow: '0 30px 60px -24px rgba(0,0,0,.6)' }}>
          <div style={{ position: 'relative' }}>
            <img src="https://i.ytimg.com/vi/kCc8FmEb1nY/mqdefault.jpg" alt=""
              style={{ width: '100%', aspectRatio: '16/9', objectFit: 'cover', borderRadius: 8, display: 'block' }} />
            <span style={{ position: 'absolute', right: 5, bottom: 5, fontFamily: mono, fontSize: 9.5, background: '#000c', color: '#fff', borderRadius: 4, padding: '1px 5px' }}>1:56:20</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '6px 3px 1px' }}>
            <span style={{ color: T.text, fontSize: 11.5, fontWeight: 700 }}>Karpathy — Let's build GPT</span>
            <span style={{ fontFamily: mono, fontSize: 9, color: T.acc }}>▶</span>
          </div>
        </motion.button>
        {/* distillate dripping from the stem */}
        {!reduced && [0, 1].map(i => (
          <motion.span key={i}
            animate={{ opacity: [0, 1, 0], y: [0, 34] }}
            transition={{ delay: 1.6 + i * .4, duration: .9, repeat: Infinity, repeatDelay: 1.2, ease: 'easeIn' }}
            style={{ position: 'absolute', top: 272, left: `calc(50% + ${(i - .5) * 14}px)`, width: 8, height: 8, borderRadius: 2, background: T.acc, zIndex: 0 }} />
        ))}
        {/* the artifact — the star. Pops out of the stem, holds, slides to the shelf */}
        <AnimatePresence>
          <motion.div key={`art-${cycle}`}
            initial={reduced ? false : { y: -36, scale: .2, opacity: 0 }}
            animate={{ y: 12, scale: 1.34, opacity: 1 }}
            exit={{ y: 130, scale: .42, opacity: 0, transition: { duration: .45, ease: 'easeIn' } }}
            transition={{ delay: reduced ? 0 : 1.7, type: 'spring', stiffness: 130, damping: 16 }}
            style={{ position: 'absolute', top: 292, left: '50%', marginLeft: -98, zIndex: 3, transformOrigin: '50% 0%' }}>
            <Art />
          </motion.div>
        </AnimatePresence>
        {/* caption for the artifact on stage */}
        <motion.div key={`cap-${cycle}`}
          initial={reduced ? false : { opacity: 0 }} animate={{ opacity: 1 }}
          transition={{ delay: reduced ? 0 : 2.1 }}
          style={{ position: 'absolute', top: 522, left: 0, right: 0, textAlign: 'center', fontFamily: mono, fontSize: 11.5, color: T.acc, zIndex: 3 }}>
          {scene.title}
        </motion.div>
      </div>
      {/* the shelf — everything minted so far */}
      <div style={{ height: 96, marginTop: 16, display: 'flex', alignItems: 'flex-start', justifyContent: 'center', gap: 8 }}>
        {made.map(({ s, k }) => (
          <motion.div key={k} initial={{ scale: .5, opacity: 0, y: -16 }} animate={{ scale: 1, opacity: .9, y: 0 }}
            transition={{ type: 'spring', stiffness: 180, damping: 20 }}
            style={{ width: 86, height: 71, overflow: 'hidden', borderRadius: 8, border: `1px solid ${T.line}`, flexShrink: 0 }}>
            <div style={{ transform: 'scale(.439)', transformOrigin: 'top left' }}><s.C /></div>
          </motion.div>
        ))}
        {made.length > 0 && (
          <div style={{ alignSelf: 'center', fontFamily: mono, fontSize: 10, color: T.faint, marginLeft: 6 }}>
            {cycle >= SCENES.length ? '∞ on a heartbeat' : `+${SCENES.length - cycle} more…`}
          </div>
        )}
      </div>
    </div>
  )
}

// centered video coverflow — one shelf per genre, in flow
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {OpenVideo} props.onOpen
 * @param {GalleryVideo[]} props.vids
 */
export function VideoCarousel({ T, onOpen, vids }) {
  const reduced = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const [idx, setIdx] = useState(0)
  const [paused, setPaused] = useState(false)
  const many = vids.length > 1
  /** @param {number} n */
  const go = (n) => setIdx((n + vids.length) % vids.length)
  useEffect(() => {
    if (reduced || paused || !many) return
    const id = setInterval(() => go(idx + 1), 4200)
    return () => clearInterval(id)
  }, [idx, paused, reduced, many])
  /** @type {import('react').CSSProperties} */
  const arrow = { background: T.panel, border: `1px solid ${T.line}`, color: T.text, width: 44, height: 44, borderRadius: 999, fontSize: 18, cursor: 'pointer', flexShrink: 0, zIndex: 6, visibility: many ? 'visible' : 'hidden' }
  // 3+ videos: full coverflow; 2: center + right wing; 1: lone centered card
  /** @type {number[]} */
  const offs = vids.length >= 3 ? [-1, 0, 1] : vids.length === 2 ? [0, 1] : [0]
  return (
    <div style={{ textAlign: 'center' }} onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'clamp(6px,2vw,20px)' }}>
        <button aria-label="previous" onClick={() => go(idx - 1)} style={arrow}>‹</button>
        <div style={{ position: 'relative', width: 'min(900px, 84vw)', height: 400, overflow: 'hidden', perspective: 1300 }}>
          {offs.map(off => {
            const i = (idx + off + vids.length) % vids.length
            const v = vids[i]
            const center = off === 0
            const xo = typeof window !== 'undefined' ? Math.min(300, window.innerWidth * 0.28) : 300
            const xShift = vids.length === 2 ? -xo / 2 : 0 // balance the pair around the middle
            return (
              <motion.div key={v.id}
                animate={{ x: off * xo + xShift, rotateY: off * -24, scale: center ? 1.08 : .8, opacity: center ? 1 : .38, zIndex: center ? 5 : 1 }}
                transition={reduced ? { duration: 0 } : { type: 'spring', stiffness: 150, damping: 22 }}
                onClick={() => center ? onOpen(v.id) : go(idx + off)}
                style={{ position: 'absolute', left: '50%', top: 16, marginLeft: -170, width: 340, cursor: 'pointer', transformStyle: 'preserve-3d' }}>
                <div style={{ background: T.panel, border: `1px solid ${center ? T.acc + '66' : T.line}`, borderRadius: 16, overflow: 'hidden', textAlign: 'left', boxShadow: center ? '0 30px 70px -28px rgba(0,0,0,.6)' : 'none' }}>
                  <img src={`https://i.ytimg.com/vi/${v.id}/mqdefault.jpg`} alt=""
                    style={{ width: '100%', aspectRatio: '16/9', objectFit: 'cover', display: 'block' }} />
                  <div style={{ padding: '10px 12px 12px' }}>
                    <div style={{ fontSize: 13, color: T.text, fontWeight: 650, lineHeight: 1.35, minHeight: 35 }}>{v.title}</div>
                    <div style={{ display: 'flex', gap: 2, height: 5, borderRadius: 3, overflow: 'hidden', marginTop: 8 }}>
                      {v.inside.mix.map(([c, n], j) => <span key={j} style={{ flex: n, background: c, borderRadius: 2 }} />)}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 7 }}>
                      <span style={{ fontFamily: mono, fontSize: 10, color: T.acc }}>{v.inside.count}</span>
                      <span style={{ fontFamily: mono, fontSize: 10, color: T.faint }}>{center ? 'open →' : ''}</span>
                    </div>
                    {center && (
                      <div style={{ marginTop: 8, borderTop: `1px solid ${T.line}`, paddingTop: 7 }}>
                        {v.inside.peek.map(([t, label, c]) => (
                          <div key={t} style={{ display: 'flex', gap: 7, alignItems: 'center', marginTop: 3 }}>
                            <span style={{ fontFamily: mono, fontSize: 9, color: '#79c0ff', background: '#1f6feb22', borderRadius: 3, padding: '1px 4px', flexShrink: 0 }}>{t}</span>
                            <span style={{ width: 6, height: 6, borderRadius: 3, background: c, flexShrink: 0 }} />
                            <span style={{ fontSize: 11, color: T.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{label}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </motion.div>
            )
          })}
        </div>
        <button aria-label="next" onClick={() => go(idx + 1)} style={arrow}>›</button>
      </div>
      {many && (
        <div style={{ display: 'flex', gap: 6, justifyContent: 'center', marginTop: 4 }}>
          {vids.map((v, i) => (
            <button key={v.id} aria-label={v.title} onClick={() => go(i)}
              style={{ width: i === idx ? 20 : 7, height: 7, borderRadius: 4, border: 'none', cursor: 'pointer', background: i === idx ? T.acc : T.line, transition: 'all .25s', padding: 0 }} />
          ))}
        </div>
      )}
    </div>
  )
}
