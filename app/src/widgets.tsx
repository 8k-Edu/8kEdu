import type { ComponentType, CSSProperties } from 'react'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { evalFormula } from './formula.js'
import './widgets.css'

type WidgetParams = import('./refinement.js').WidgetParams
type WidgetParamValue = import('./refinement.js').WidgetParamValue

type Matrix = number[][]
type OnState = (state: WidgetParams) => void

// ---------- Alammar-style role colors (Illustrated Transformer) ----------
export const ROLE = {
  q: '#b48eff',   // queries — purple
  k: '#ffab70',   // keys — orange
  v: '#79c0ff',   // values — blue
  w: '#56d364',   // weights / outputs — green
}

const card: CSSProperties = {
  background: 'var(--kw-surface)', border: '1px solid var(--kw-line)', borderRadius: 12,
  padding: 16, display: 'flex', flexDirection: 'column', gap: 10,
}

// Value drives lightness, and which way depends on the page behind it: darker-is-more on a
// light background, brighter-is-more on a dark one.
function heatLightness(v: number, lo: number, hi: number): number {
  const t = hi === lo ? 0.5 : Math.max(0, Math.min(1, (v - lo) / (hi - lo)))
  return document.documentElement.dataset.theme === 'light' ? 92 - t * 42 : 18 + t * 38
}

function heat(v: number, lo: number, hi: number, hue = 210): string {
  return `hsl(${hue}, 65%, ${heatLightness(v, lo, hi)}%)`
}

function NumberField({ value, onChange, style }: { value: number, onChange: (value: number) => void, style?: CSSProperties }) {
  const [draft, setDraft] = useState<string | null>(null)
  return (
    <input type="text" inputMode="decimal" data-number value={draft ?? String(value)}
      onFocus={() => setDraft(String(value))}
      onChange={e => {
        const raw = e.target.value
        setDraft(raw)
        if (/^-?(?:\d+\.?\d*|\.\d+)$/.test(raw.trim())) {
          const n = Number(raw)
          if (Number.isFinite(n)) onChange(n)
        }
      }}
      onBlur={() => setDraft(null)}
      style={style} />
  )
}

export const resizeMatrix = (m: Matrix, rows: number, cols: number): Matrix =>
  Array.from({ length: rows }, (_, i) =>
    Array.from({ length: cols }, (_, j) => m[i]?.[j] ?? 0))

const MDIM_MIN = 1, MDIM_MAX = 6

interface DimStepperProps {
  label: string
  value: number
  onChange: (value: number) => void
  color?: string
}

function DimStepper({ label, value, onChange, color }: DimStepperProps) {
  const btn: CSSProperties = {
    background: 'none', border: '1px solid var(--kw-line)', color: 'var(--kw-muted)',
    borderRadius: 4, width: 16, height: 16, fontSize: 10, lineHeight: '13px', padding: 0,
  }
  return (
    <span style={{ display: 'inline-flex', gap: 2, alignItems: 'center', marginLeft: 6 }}>
      <button style={btn} disabled={value <= MDIM_MIN} onClick={() => onChange(value - 1)}>−</button>
      <span style={{ fontSize: 10, color, minWidth: 26, textAlign: 'center' }}>{value} {label}</span>
      <button style={btn} disabled={value >= MDIM_MAX} onClick={() => onChange(value + 1)}>+</button>
    </span>
  )
}

// fill generators — the matrix toolkit
interface Fill {
  key: string
  icon: string
  hint: string
  gen: (r: number, c: number) => Matrix
}
const FILLS: Fill[] = [
  { key: 'dice', icon: '🎲', hint: 'random ints 0–9', gen: (r, c) => grid(r, c, () => Math.floor(Math.random() * 10)) },
  { key: 'noise', icon: '±', hint: 'random −1…1', gen: (r, c) => grid(r, c, () => Math.round((Math.random() * 2 - 1) * 10) / 10) },
  { key: 'eye', icon: 'I', hint: 'identity', gen: (r, c) => grid(r, c, (i, j) => (i === j ? 1 : 0)) },
  { key: 'tril', icon: '◣', hint: 'lower-triangular ones', gen: (r, c) => grid(r, c, (i, j) => (j <= i ? 1 : 0)) },
  { key: 'zeros', icon: '0', hint: 'zeros', gen: (r, c) => grid(r, c, () => 0) },
]
const grid = (r: number, c: number, f: (i: number, j: number) => number): Matrix =>
  Array.from({ length: r }, (_, i) => Array.from({ length: c }, (_, j) => f(i, j)))

interface MatrixToolkitProps {
  m: Matrix
  onChange: (m: Matrix) => void
  color?: string
}

function MatrixToolkit({ m, onChange, color }: MatrixToolkitProps) {
  return (
    <span style={{ display: 'inline-flex', gap: 3, marginLeft: 8 }}>
      {FILLS.map(f => (
        <button key={f.key} title={f.hint}
          onClick={() => onChange(f.gen(m.length, m[0].length))}
          style={{
            background: 'none', border: '1px solid var(--kw-line)', color: color ?? 'var(--kw-muted)',
            borderRadius: 4, minWidth: 18, height: 17, fontSize: 10, lineHeight: '14px', padding: '0 3px',
          }}>{f.icon}</button>
      ))}
    </span>
  )
}

interface MatrixInputProps {
  m: Matrix
  onChange: (m: Matrix) => void
  label: string
  color?: string
  resizable?: boolean
  lockRows?: boolean
  lockCols?: boolean
}

function MatrixInput({ m, onChange, label, color = 'var(--kw-muted)', resizable = true, lockRows = false, lockCols = false }: MatrixInputProps) {
  const [rows, cols] = [m.length, m[0].length]
  return (
    <div>
      <div style={{ fontSize: 12, color, marginBottom: 4, fontWeight: 600, display: 'flex', alignItems: 'center', flexWrap: 'wrap' }}>
        {label}
        {resizable && !lockRows && <DimStepper label="r" value={rows} color={color} onChange={r => onChange(resizeMatrix(m, r, cols))} />}
        {resizable && !lockCols && <DimStepper label="c" value={cols} color={color} onChange={c => onChange(resizeMatrix(m, rows, c))} />}
        <MatrixToolkit m={m} onChange={onChange} color={color} />
      </div>
      <div style={{ display: 'grid', gap: 4, gridTemplateColumns: `repeat(${m[0].length}, auto)`, width: 'fit-content' }}>
        {m.map((row, i) => row.map((v, j) => (
          <NumberField key={`${i}-${j}`} value={v}
            style={{ borderColor: `color-mix(in srgb, ${color} 40%, transparent)` }}
            onChange={n => {
              const next = m.map(r => [...r])
              next[i][j] = n
              onChange(next)
            }} />
        )))}
      </div>
    </div>
  )
}

interface MatrixViewProps {
  m: Matrix
  label: string
  colorize?: boolean
  hue?: number
  color?: string
}

function MatrixView({ m, label, colorize, hue = 210, color = 'var(--kw-muted)' }: MatrixViewProps) {
  const flat = m.flat()
  const [lo, hi] = [Math.min(...flat), Math.max(...flat)]
  return (
    <div>
      <div style={{ fontSize: 12, color, marginBottom: 4, fontWeight: 600 }}>{label}</div>
      <div style={{ display: 'grid', gap: 4, gridTemplateColumns: `repeat(${m[0].length}, auto)`, width: 'fit-content' }}>
        {m.map((row, i) => row.map((v, j) => (
          <div key={`${i}-${j}`} style={{
            width: 52, padding: '5px 0', textAlign: 'center', borderRadius: 6, fontSize: 13,
            background: colorize ? heat(v, lo, hi, hue) : 'var(--kw-inset)', border: '1px solid var(--kw-line)',
            color: colorize
              ? (heatLightness(v, lo, hi) > 55 ? '#0b0f08' : '#f2f6ec')
              : 'var(--kw-text)',
          }}>{Number.isInteger(v) ? v : v.toFixed(2)}</div>
        )))}
      </div>
    </div>
  )
}

const matmul = (a: Matrix, b: Matrix): Matrix =>
  a.map(row => b[0].map((_, j) => row.reduce((s, v, k) => s + v * b[k][j], 0)))

const softmaxRow = (row: number[], temp = 1): number[] => {
  const mx = Math.max(...row)
  const ex = row.map(v => Math.exp((v - mx) / temp))
  const sum = ex.reduce((s, v) => s + v, 0)
  return ex.map(v => v / sum)
}

interface TempSliderProps {
  temp: number
  setTemp: (temp: number) => void
  min?: number
}

function TempSlider({ temp, setTemp, min = 0.05 }: TempSliderProps) {
  return (
    <label style={{ fontSize: 12, color: 'var(--kw-muted)' }}>
      temperature {temp.toFixed(2)} — low = sharp, high = uniform
      <input type="range" min={min} max="5" step="0.05" value={temp} style={{ width: '100%' }}
        onChange={e => setTemp(parseFloat(e.target.value))} />
    </label>
  )
}

// ---------- the four widgets (all report live state via onState) ----------

type MatrixMulParams = WidgetParams & { a?: Matrix, b?: Matrix }

export function MatrixMul({ params, onState }: { params: MatrixMulParams, onState?: OnState }) {
  const [a, setA] = useState<Matrix>(params.a ?? [[1, 2], [3, 4]])
  const [b, setB] = useState<Matrix>(params.b ?? [[5, 6], [7, 8]])
  useEffect(() => { onState?.({ a, b }) }, [a, b, onState])
  const changeA = (next: Matrix) => {
    setA(next)
    if (next[0].length !== b.length) setB(resizeMatrix(b, next[0].length, b[0].length))
  }
  const changeB = (next: Matrix) => {
    setB(next.length === a[0].length ? next : resizeMatrix(next, a[0].length, next[0].length))
  }
  const ok = a[0].length === b.length
  const c = useMemo(() => (ok ? matmul(a, b) : null), [a, b, ok])
  return (
    <div style={card}>
      <div style={{ display: 'flex', gap: 20, alignItems: 'center', flexWrap: 'wrap' }}>
        <MatrixInput m={a} onChange={changeA} label={`A (${a.length}×${a[0].length})`} color={ROLE.q} />
        <span style={{ fontSize: 22, color: 'var(--kw-muted)' }}>×</span>
        <MatrixInput m={b} onChange={changeB} label={`B (${b.length}×${b[0].length}) — rows follow A`} color={ROLE.k} lockRows />
        <span style={{ fontSize: 22, color: 'var(--kw-muted)' }}>=</span>
        {ok && c ? <MatrixView m={c} label="A·B — edit inputs, watch it move" colorize hue={130} color={ROLE.w} />
            : <span style={{ color: 'var(--kw-error)' }}>shape mismatch</span>}
      </div>
    </div>
  )
}

type AttentionParams = WidgetParams & { q?: Matrix, k?: Matrix, temperature?: number }

export function Attention({ params, onState }: { params: AttentionParams, onState?: OnState }) {
  const [q, setQ] = useState<Matrix>(params.q ?? [[1, 0], [0, 1], [1, 1]])
  const [k, setK] = useState<Matrix>(params.k ?? [[1, 0], [0, 1], [1, -1]])
  const [temp, setTemp] = useState(params.temperature ?? 1)
  useEffect(() => { onState?.({ q, k, temperature: temp }) }, [q, k, temp, onState])
  const changeQ = (next: Matrix) => {
    setQ(next)
    if (next[0].length !== k[0].length) setK(resizeMatrix(k, k.length, next[0].length))
  }
  const changeK = (next: Matrix) => {
    setK(next)
    if (next[0].length !== q[0].length) setQ(resizeMatrix(q, q.length, next[0].length))
  }
  const weights = useMemo(() => {
    const kt = k[0].map((_, j) => k.map(r => r[j]))
    const scale = Math.sqrt(q[0].length)
    return matmul(q, kt).map(r => softmaxRow(r.map(v => v / scale), temp))
  }, [q, k, temp])
  return (
    <div style={card}>
      <div style={{ display: 'flex', gap: 20, flexWrap: 'wrap' }}>
        <MatrixInput m={q} onChange={changeQ} label="Q — queries" color={ROLE.q} />
        <MatrixInput m={k} onChange={changeK} label="K — keys (d follows Q)" color={ROLE.k} />
        <MatrixView m={weights} label="softmax(QKᵀ/√d) — attention" colorize hue={130} color={ROLE.w} />
      </div>
      <TempSlider temp={temp} setTemp={setTemp} min={0.1} />
    </div>
  )
}

type SoftmaxParams = WidgetParams & { logits?: number[], temperature?: number }

export function Softmax({ params, onState }: { params: SoftmaxParams, onState?: OnState }) {
  const [logits, setLogits] = useState<number[]>(params.logits ?? [2, 1, 0.5, -1])
  const [temp, setTemp] = useState(params.temperature ?? 1)
  useEffect(() => { onState?.({ logits, temperature: temp }) }, [logits, temp, onState])
  const probs = softmaxRow(logits, temp)
  return (
    <div style={card}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        {logits.map((v, i) => (
          <NumberField key={i} value={v} style={{ borderColor: ROLE.v + '55' }}
            onChange={n => { const next = [...logits]; next[i] = n; setLogits(next) }} />
        ))}
        <button onClick={() => logits.length > 2 && setLogits(logits.slice(0, -1))} style={{
          background: 'none', border: '1px solid var(--kw-line)', color: 'var(--kw-muted)', borderRadius: 6, width: 22, height: 22, fontSize: 12,
        }}>−</button>
        <button onClick={() => logits.length < 8 && setLogits([...logits, 0])} style={{
          background: 'none', border: '1px solid var(--kw-line)', color: 'var(--kw-muted)', borderRadius: 6, width: 22, height: 22, fontSize: 12,
        }}>+</button>
        <button title="random logits" onClick={() => setLogits(logits.map(() => Math.round((Math.random() * 5 - 2) * 10) / 10))} style={{
          background: 'none', border: '1px solid var(--kw-line)', color: 'var(--kw-muted)', borderRadius: 6, width: 22, height: 22, fontSize: 11,
        }}>🎲</button>
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end', height: 120 }}>
        {probs.map((p, i) => (
          <div key={i} style={{ flex: 1, textAlign: 'center', fontSize: 11, color: 'var(--kw-muted)' }}>
            <div style={{ height: p * 100 + 2, background: heat(p, 0, 1, 130), borderRadius: '6px 6px 0 0', transition: 'height .15s' }} />
            {(p * 100).toFixed(0)}%
          </div>
        ))}
      </div>
      <TempSlider temp={temp} setTemp={setTemp} />
    </div>
  )
}

interface RawSlider { name?: string, min?: number, max?: number, value?: number, step?: number }
type FunctionPlotParams = WidgetParams & { sliders?: (string | RawSlider)[], expr?: string }

export function FunctionPlot({ params, onState }: { params: FunctionPlotParams, onState?: OnState }) {
  // the VLM sometimes emits sliders as bare names ("w") and exprs as equations ("y = w*x") —
  // normalize both so a loose spec renders instead of crashing the app
  const sliders = (params.sliders ?? []).map(s =>
    typeof s === 'string'
      ? { name: s, min: -5, max: 5, value: 1 }
      : { name: s.name ?? 'k', min: s.min ?? -5, max: s.max ?? 5, value: s.value ?? 1 })
  const [vals, setVals] = useState<Record<string, number>>(
    Object.fromEntries(sliders.map(s => [s.name, s.value])))
  const expr = String(params.expr ?? 'Math.sin(x)').replace(/^\s*[A-Za-z_]\w*\s*=\s*/, '')
  useEffect(() => {
    onState?.({ expr, sliders: sliders.map(s => ({ ...s, value: vals[s.name] ?? s.value })) })
  }, [vals, expr, onState]) // eslint-disable-line react-hooks/exhaustive-deps
  const fn = useMemo(() => {
    try {
      // demo-scoped: expr comes from our own curated pipeline, args are numbers
      return new Function('x', ...Object.keys(vals), `"use strict"; return (${expr});`) as (x: number, ...args: number[]) => unknown
    } catch { return null }
  }, [expr, vals])
  const pts = useMemo(() => {
    if (!fn) return ''
    const args = Object.values(vals)
    const ys: [number, number][] = []
    for (let i = 0; i <= 200; i++) {
      const x = -6 + (12 * i) / 200
      let y: unknown
      try { y = fn(x, ...args) } catch { y = 0 }
      ys.push([x, typeof y === 'number' && Number.isFinite(y) ? y : 0])
    }
    const ymax = Math.max(4, ...ys.map(p => Math.abs(p[1])))
    return ys.map(([x, y]) => `${((x + 6) / 12) * 400},${100 - (y / ymax) * 90}`).join(' ')
  }, [fn, vals])
  return (
    <div style={card}>
      <code style={{ fontSize: 13, color: ROLE.v }}>y = {expr}</code>
      <svg viewBox="0 0 400 200" style={{ background: 'var(--kw-inset)', borderRadius: 8 }}>
        <line x1="0" y1="100" x2="400" y2="100" stroke="var(--kw-line)" />
        <line x1="200" y1="0" x2="200" y2="200" stroke="var(--kw-line)" />
        <polyline points={pts} fill="none" stroke={ROLE.v} strokeWidth="2" />
      </svg>
      {sliders.map(s => (
        <label key={s.name} style={{ fontSize: 12, color: 'var(--kw-muted)' }}>
          {s.name} = {(vals[s.name] ?? s.value).toFixed(2)}
          <input type="range" min={s.min} max={s.max} step={(s.max - s.min) / 100}
            value={vals[s.name] ?? s.value} style={{ width: '100%' }}
            onChange={e => setVals({ ...vals, [s.name]: parseFloat(e.target.value) })} />
        </label>
      ))}
    </div>
  )
}

// ---------- tier 2: composable grammar — components + exprs, no codegen ----------
// spec: { widget: "composite", components: [{id, type, ...}], }
// expr components recompute from a scope of all earlier component values.

interface CompositeEnv {
  matmul: (a: Matrix, b: Matrix) => Matrix
  softmax: (v: number[], t?: number) => number[]
  rowNormalize: (m: Matrix) => Matrix
  lowerTriOnes: (n: number) => Matrix
  transpose: (m: Matrix) => Matrix
  range: (n: number) => number[]
  round: (x: number, d?: number) => number
  Math: Math
}

const ENV: CompositeEnv = {
  matmul,
  softmax: (v, t = 1) => softmaxRow(v, t),
  rowNormalize: (m) => m.map(r => {
    const s = r.reduce((a, b) => a + b, 0) || 1
    return r.map(v => v / s)
  }),
  lowerTriOnes: (n) => Array.from({ length: n }, (_, i) =>
    Array.from({ length: n }, (_, j) => (j <= i ? 1 : 0))),
  transpose: (m) => m[0].map((_, j) => m.map(r => r[j])),
  range: (n) => Array.from({ length: Math.max(0, Math.floor(n)) }, (_, i) => i),
  round: (x, d = 2) => Math.round(x * 10 ** d) / 10 ** d,
  Math,
}

function evalExpr(expr: string, scope: Record<string, unknown>): unknown {
  try {
    // curated source: exprs come from our pipeline specs, scope values are data
    const names = [...Object.keys(ENV), ...Object.keys(scope)]
    const vals = [...Object.values(ENV), ...Object.values(scope)]
    const fn = new Function(...names, `"use strict"; return (${expr});`) as (...args: unknown[]) => unknown
    return fn(...vals)
  } catch {
    return null
  }
}

type CompositeBase = { id: string, label?: string, color?: string }
type SliderComp = CompositeBase & { type: 'slider', min?: number, max?: number, step?: number, value?: number }
type MatrixComp = CompositeBase & { type: 'matrix', editable?: boolean, value?: Matrix }
type HeatmapComp = CompositeBase & { type: 'heatmap', hue?: number, value?: Matrix }
type BarsComp = CompositeBase & { type: 'bars', hue?: number, value?: number[] }
type PlotComp = CompositeBase & { type: 'plot', expr: string, xmin?: number, xmax?: number }
type TextComp = CompositeBase & { type: 'text', value?: string }
type ValueComp = CompositeBase & { type: 'value', value?: WidgetParamValue }
type CompositeComponent = SliderComp | MatrixComp | HeatmapComp | BarsComp | PlotComp | TextComp | ValueComp

const toMatrix = (v: unknown): Matrix | null => {
  if (!Array.isArray(v)) return null
  const rows: unknown[] = v
  if (!Array.isArray(rows[0])) return null
  return rows as Matrix
}

interface CompositeStageProps {
  comp: CompositeComponent
  value: unknown
  scope: Record<string, unknown>
  onInput: (value: WidgetParamValue) => void
}

function CompositeStage({ comp, value, scope, onInput }: CompositeStageProps) {
  const t = comp.type
  if (t === 'slider') {
    const shown = value as string | number
    return (
      <label style={{ fontSize: 12, color: 'var(--kw-muted)' }}>
        {comp.label ?? comp.id} = {typeof shown === 'number' ? shown.toFixed(comp.step !== undefined && comp.step >= 1 ? 0 : 2) : shown}
        <input type="range" min={comp.min ?? 0} max={comp.max ?? 10} step={comp.step ?? (((comp.max ?? 10) - (comp.min ?? 0)) / 100 || 0.1)}
          value={shown} style={{ width: '100%' }}
          onChange={e => onInput(parseFloat(e.target.value))} />
      </label>
    )
  }
  if (t === 'matrix') {
    const m = toMatrix(value)
    if (!m) return null
    return comp.editable
      ? <MatrixInput m={m} onChange={onInput} label={comp.label ?? comp.id} color={comp.color ?? ROLE.q} />
      : <MatrixView m={m} label={comp.label ?? comp.id} colorize={false} color={comp.color ?? 'var(--kw-muted)'} />
  }
  if (t === 'heatmap') {
    const m = toMatrix(value)
    if (!m) return null
    return <MatrixView m={m} label={comp.label ?? comp.id} colorize hue={comp.hue ?? 130} color={comp.color ?? ROLE.w} />
  }
  if (t === 'bars') {
    const v: number[] = Array.isArray(value) ? value as number[] : []
    const mx = Math.max(1e-9, ...v.map(Math.abs))
    return (
      <div>
        <div style={{ fontSize: 12, color: comp.color ?? ROLE.v, fontWeight: 600, marginBottom: 4 }}>{comp.label ?? comp.id}</div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'flex-end', height: 90 }}>
          {v.map((x, i) => (
            <div key={i} style={{ flex: 1, textAlign: 'center', fontSize: 10, color: 'var(--kw-muted)' }}>
              <div style={{ height: (Math.abs(x) / mx) * 78 + 2, background: heat(x, -mx, mx, comp.hue ?? 210), borderRadius: '4px 4px 0 0', transition: 'height .12s' }} />
              {ENV.round(x)}
            </div>
          ))}
        </div>
      </div>
    )
  }
  if (t === 'plot') {
    const pts: [number, number][] = []
    for (let i = 0; i <= 160; i++) {
      const x = (comp.xmin ?? -6) + ((comp.xmax ?? 6) - (comp.xmin ?? -6)) * i / 160
      const y = evalExpr(comp.expr, { ...scope, x })
      pts.push([x, typeof y === 'number' && Number.isFinite(y) ? y : 0])
    }
    const ymax = Math.max(1e-9, ...pts.map(p => Math.abs(p[1])))
    const poly = pts.map(([x, y]) =>
      `${((x - (comp.xmin ?? -6)) / ((comp.xmax ?? 6) - (comp.xmin ?? -6))) * 400},${100 - (y / ymax) * 88}`).join(' ')
    return (
      <div>
        <div style={{ fontSize: 12, color: comp.color ?? ROLE.v, fontWeight: 600, marginBottom: 4 }}>{comp.label ?? comp.expr}</div>
        <svg viewBox="0 0 400 200" style={{ background: 'var(--kw-inset)', borderRadius: 8, width: '100%' }}>
          <line x1="0" y1="100" x2="400" y2="100" stroke="var(--kw-line)" />
          <polyline points={poly} fill="none" stroke={comp.color ?? ROLE.v} strokeWidth="2" />
        </svg>
      </div>
    )
  }
  if (t === 'text') {
    return <div style={{ fontSize: 13, color: 'var(--kw-text)' }}>{comp.value}</div>
  }
  if (t === 'value') {
    return (
      <div style={{ fontSize: 13, color: 'var(--kw-muted)' }}>
        {comp.label ?? comp.id}: <b style={{ color: 'var(--kw-strong)', fontVariantNumeric: 'tabular-nums' }}>
          {typeof value === 'number' ? ENV.round(value, 4) : JSON.stringify(value)}</b>
      </div>
    )
  }
  return null
}

type CompositeParams = WidgetParams & { components?: CompositeComponent[], inputs?: WidgetParams }

export function Composite({ params, onState }: { params: CompositeParams, onState?: OnState }) {
  const comps = params.components ?? []
  const [inputs, setInputs] = useState<WidgetParams>(() => {
    if (params.inputs) return params.inputs // remixed state from a share link
    const init: WidgetParams = {}
    comps.forEach(c => {
      if (c.type === 'slider') init[c.id] = c.value ?? c.min ?? 0
      else if (c.type === 'matrix' && c.editable) init[c.id] = c.value ?? [[1, 0], [0, 1]]
    })
    return init
  })
  useEffect(() => { onState?.({ ...params, inputs }) }, [inputs]) // eslint-disable-line react-hooks/exhaustive-deps

  // linear dataflow: each component sees all earlier values in scope
  const scope: Record<string, unknown> = {}
  const rendered = comps.map(c => {
    let value: unknown
    if (c.id in inputs) value = inputs[c.id]
    else if ('expr' in c && c.expr) value = evalExpr(c.expr, scope)
    else value = 'value' in c ? c.value : undefined
    scope[c.id] = value
    return (
      <CompositeStage key={c.id} comp={c} value={value} scope={scope}
        onInput={v => setInputs(s => ({ ...s, [c.id]: v }))} />
    )
  })
  return <div style={{ ...card }}>{rendered}</div>
}

// ---------- tier 3: pyodide notebook — real numpy/scipy/sympy/matplotlib ----------

// Primary: jsDelivr CDN (matches installed pyodide npm version). Fallback: local
// vendor under data/pyodide-dist/ (served by Vite's publicDir) — keeps the demo alive
// if the CDN is unreachable. Populate the local dir with scripts/vendor-pyodide.sh.
const PYODIDE_CDN = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/'
const PYODIDE_LOCAL = '/pyodide-dist/'

async function pickIndexURL() {
  try {
    const r = await fetch(PYODIDE_CDN + 'pyodide-lock.json', { method: 'HEAD', cache: 'no-store' })
    if (r.ok) return PYODIDE_CDN
  } catch { /* offline or blocked — fall through to local vendor */ }
  return PYODIDE_LOCAL
}

let pyodidePromise: Promise<import('pyodide').PyodideAPI> | null = null
function getPyodide(): Promise<import('pyodide').PyodideAPI> {
  if (!pyodidePromise) {
    pyodidePromise = (async () => {
      const { loadPyodide } = await import('pyodide')
      const indexURL = await pickIndexURL()
      const py = await loadPyodide({ indexURL })
      await py.loadPackage(['numpy', 'matplotlib'])
      await py.runPythonAsync(`
import sys, io, base64
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# Matplotlib runs in Pyodide and cannot read CSS variables, so these mirror widgets.css.
_THEME_RC = {
    True: {
        "figure.facecolor": "#161b22",
        "axes.facecolor": "#161b22",
        "savefig.facecolor": "#161b22",
        "text.color": "#e6edf3",
        "axes.labelcolor": "#e6edf3",
        "axes.titlecolor": "#e6edf3",
        "xtick.color": "#e6edf3",
        "ytick.color": "#e6edf3",
        "axes.edgecolor": "#30363d",
        "grid.color": "#30363d",
        "legend.edgecolor": "#30363d",
    },
    False: {
        "figure.facecolor": "#ffffff",
        "axes.facecolor": "#ffffff",
        "savefig.facecolor": "#ffffff",
        "text.color": "#1f2328",
        "axes.labelcolor": "#1f2328",
        "axes.titlecolor": "#1f2328",
        "xtick.color": "#1f2328",
        "ytick.color": "#1f2328",
        "axes.edgecolor": "#d0d7de",
        "grid.color": "#d0d7de",
        "legend.edgecolor": "#d0d7de",
    },
}

def _capture(code, env, dark):
    out = io.StringIO()
    old = sys.stdout
    imgs = []
    htmls = []
    old_display = env.get("display_html")
    env["display_html"] = lambda html: htmls.append(str(html)[:50000])
    with matplotlib.rc_context(_THEME_RC[bool(dark)]):
        try:
            sys.stdout = out
            exec(code, env)
            for n in plt.get_fignums():
                buf = io.BytesIO()
                plt.figure(n).savefig(buf, format="png", dpi=80, bbox_inches="tight",
                                      edgecolor="none")
                imgs.append(base64.b64encode(buf.getvalue()).decode())
        finally:
            sys.stdout = old
            if old_display is None:
                env.pop("display_html", None)
            else:
                env["display_html"] = old_display
            plt.close("all")
    return out.getvalue(), imgs, htmls
`)
      return py
    })()
  }
  return pyodidePromise
}

interface NotebookSlider { name: string, min: number, max: number, value: number, step?: number }
type NotebookParams = WidgetParams & { cells?: string[], cell_titles?: string[], sliders?: NotebookSlider[] }
interface NotebookOutput { text: string, imgs: string[], html?: string[], error?: true }
interface PyResult { get: (index: number) => unknown, destroy?: () => void }
interface PyList { toJs: () => string[] }

function HtmlFrame({ html }: { html: string }) {
  const frame = useRef<HTMLIFrameElement | null>(null)
  const [height, setHeight] = useState(320)
  const srcDoc = html.includes('</body>')
    ? html.replace('</body>', '<script>const send=()=>parent.postMessage({type:"kedu:html-height",height:Math.max(document.documentElement.scrollHeight,document.body.scrollHeight)},"*");addEventListener("load",send);setTimeout(send,80);</script></body>')
    : html + '<script>const send=()=>parent.postMessage({type:"kedu:html-height",height:Math.max(document.documentElement.scrollHeight,document.body.scrollHeight)},"*");addEventListener("load",send);setTimeout(send,80);</script>'
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow) return
      const data = e.data as { type?: string, height?: number } | null
      if (data?.type === 'kedu:html-height' && typeof data.height === 'number'
          && Number.isFinite(data.height)) {
        setHeight(Math.max(120, Math.min(900, Math.ceil(data.height))))
      }
    }
    addEventListener('message', onMessage)
    return () => removeEventListener('message', onMessage)
  }, [])
  return (
    <iframe ref={frame} title="interactive notebook output" sandbox="allow-scripts"
      srcDoc={srcDoc} style={{ width: '100%', height, border: 0, display: 'block',
        borderRadius: 8, background: 'transparent' }} />
  )
}

const pageIsDark = () =>
  typeof document === 'undefined' || document.documentElement.dataset.theme !== 'light'

export function Notebook({ params, onState }: { params: NotebookParams, onState?: OnState }) {
  const [cells, setCells] = useState<string[]>(params.cells ?? ['import numpy as np\nprint(np.eye(3))'])
  const [vals, setVals] = useState<Record<string, number>>(
    Object.fromEntries((params.sliders ?? []).map(s => [s.name, s.value]))
  )
  const [outputs, setOutputs] = useState<NotebookOutput[]>([])
  const [shown, setShown] = useState<Set<number>>(() => new Set())
  const [dark, setDark] = useState(pageIsDark)
  const [status, setStatus] = useState<string | null>('loading python… (~10s first time)')
  const runId = useRef(0)
  useEffect(() => { onState?.({ ...params, cells, sliders: (params.sliders ?? []).map(s => ({ ...s, value: vals[s.name] ?? s.value })) }) },
    [cells, vals]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const root = document.documentElement
    const sync = () => setDark(root.dataset.theme !== 'light')
    sync()
    if (typeof MutationObserver === 'undefined') return
    const observer = new MutationObserver(sync)
    observer.observe(root, { attributes: true, attributeFilter: ['data-theme'] })
    return () => observer.disconnect()
  }, [])

  const run = useCallback(async (curCells: string[], curVals: Record<string, number>, isDark: boolean) => {
    const id = ++runId.current
    try {
      const py = await getPyodide()
      if (id !== runId.current) return
      setStatus('running…')
      const env = py.toPy({ ...curVals, dark_mode: isDark })
      await py.runPythonAsync('import builtins')
      const results: NotebookOutput[] = []
      for (const cell of curCells) {
        try {
          const capture = py.globals.get('_capture') as (code: string, env: unknown, dark: boolean) => unknown
          const res = capture(cell, env, isDark) as PyResult
          const text = String(res.get(0))
          const imgs = (res.get(1) as PyList).toJs()
          const html = (res.get(2) as PyList).toJs()
          results.push({ text, imgs, html })
          res.destroy?.()
        } catch (e) {
          results.push({ text: String(e).split('\n').slice(-3).join('\n'), error: true, imgs: [] })
          break
        }
      }
      if (id === runId.current) { setOutputs(results); setStatus(null) }
    } catch (e) {
      if (id === runId.current) setStatus(`python failed to load: ${String(e).slice(0, 80)}`)
    }
  }, [])

  useEffect(() => {
    const t = setTimeout(() => { void run(cells, vals, dark) }, 350) // debounce slider drags
    return () => clearTimeout(t)
  }, [cells, vals, dark, run])

  const toggleCell = (index: number) => setShown(s => {
    const next = new Set(s)
    if (next.has(index)) next.delete(index)
    else next.add(index)
    return next
  })

  return (
    <div style={{ ...card }}>
      {(params.sliders ?? []).map(s => (
        <label key={s.name} style={{ fontSize: 12, color: 'var(--kw-muted)' }}>
          {s.name} = {(vals[s.name] ?? s.value)}
          <input type="range" min={s.min} max={s.max} step={s.step ?? 1}
            value={vals[s.name] ?? s.value} style={{ width: '100%' }}
            onChange={e => setVals({ ...vals, [s.name]: parseFloat(e.target.value) })} />
        </label>
      ))}
      {cells.map((c, i) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--kw-strong)' }}>
              {params.cell_titles?.[i]?.trim() || `Cell ${i + 1}`}
            </span>
            <button type="button" aria-expanded={shown.has(i)} onClick={() => toggleCell(i)}
              style={{
                background: 'none', border: '1px solid var(--kw-line)',
                color: 'var(--kw-muted)', borderRadius: 4, padding: '2px 7px', fontSize: 11, cursor: 'pointer',
              }}>{shown.has(i) ? 'hide code' : '</> code'}</button>
          </div>
          {shown.has(i) && (
            <textarea value={c} spellCheck={false}
              onChange={e => setCells(cs => cs.map((x, j) => (j === i ? e.target.value : x)))}
              rows={Math.min(10, c.split('\n').length + 1)}
              style={{
                width: '100%', background: 'var(--kw-inset)', color: 'var(--kw-text)', border: '1px solid var(--kw-line)',
                borderRadius: 8, padding: 10, fontSize: 12.5, fontFamily: 'ui-monospace, monospace',
                lineHeight: 1.5, resize: 'vertical',
              }} />
          )}
          {outputs[i] && (
            <div style={{ fontSize: 12, fontFamily: 'ui-monospace, monospace', whiteSpace: 'pre-wrap',
                          color: outputs[i].error ? 'var(--kw-error)' : 'var(--kw-ok)', padding: '0 4px' }}>
              {outputs[i].text}
              {outputs[i].imgs?.map((b64, k) => (
                <img key={k} src={`data:image/png;base64,${b64}`} alt="plot"
                  style={{ display: 'block', maxWidth: '100%', borderRadius: 8, marginTop: 6 }} />
              ))}
              {outputs[i].html?.map((h, k) => <HtmlFrame key={k} html={h} />)}
            </div>
          )}
        </div>
      ))}
      <div style={{ fontSize: 11, color: 'var(--kw-muted)' }}>
        {status ?? 'live python (numpy · matplotlib · scipy · sympy on demand) — edit anything, it re-runs'}
      </div>
    </div>
  )
}

type CellAlign = 'left' | 'center' | 'right'
interface MergeSpan { rows: number, cols: number }
interface CellStyle {
  align?: CellAlign
  wrap?: boolean
  shrink?: boolean
  orient?: number
  bold?: boolean
  italic?: boolean
  underline?: boolean
  fill?: string | null
  numFmt?: 'currency' | 'percent' | null
  decimals?: number
  merged?: MergeSpan
  covered?: boolean
}
interface SheetCell { value: string | number, style: CellStyle }
interface CellRange { r0: number, c0: number, r1: number, c1: number }
type CellRef = { row: number, col: number }
type SpreadsheetParams = WidgetParams & { cells?: (string | number | null)[][], features?: string[], highlight?: CellRef }
interface SpreadsheetFeature {
  id: string
  group: string
  label: string
  structural?: boolean
  apply?: (style: CellStyle) => CellStyle
}

const SS_FEATURES: SpreadsheetFeature[] = [
  { id: 'align_left',   group: 'Align',  label: '⯇',    apply: s => ({ ...s, align: 'left' }) },
  { id: 'align_center', group: 'Align',  label: '≡',    apply: s => ({ ...s, align: 'center' }) },
  { id: 'align_right',  group: 'Align',  label: '⯈',    apply: s => ({ ...s, align: 'right' }) },
  { id: 'wrap',         group: 'Align',  label: 'wrap', apply: s => ({ ...s, wrap: !s.wrap }) },
  { id: 'shrink',       group: 'Align',  label: 'shrink', apply: s => ({ ...s, shrink: !s.shrink }) },
  { id: 'orientation',  group: 'Align',  label: '⤡',    apply: s => ({ ...s, orient: s.orient ? 0 : 90 }) },
  { id: 'merge_center', group: 'Align',  label: 'merge', structural: true },
  { id: 'bold',         group: 'Text',   label: 'B',    apply: s => ({ ...s, bold: !s.bold }) },
  { id: 'italic',       group: 'Text',   label: 'I',    apply: s => ({ ...s, italic: !s.italic }) },
  { id: 'underline',    group: 'Text',   label: 'U',    apply: s => ({ ...s, underline: !s.underline }) },
  { id: 'fill',         group: 'Text',   label: '🖌',    apply: s => ({ ...s, fill: s.fill ? null : 'var(--kw-fill)' }) },
  { id: 'currency',     group: 'Number', label: '$',    apply: s => ({ ...s, numFmt: s.numFmt === 'currency' ? null : 'currency' }) },
  { id: 'percent',      group: 'Number', label: '%',    apply: s => ({ ...s, numFmt: s.numFmt === 'percent' ? null : 'percent' }) },
  { id: 'decimals',     group: 'Number', label: '.00',  apply: s => ({ ...s, decimals: ((s.decimals ?? 0) + 1) % 4 }) },
]
const SS_BY_ID = Object.fromEntries(SS_FEATURES.map(f => [f.id, f]))
const colName = (c: number): string => { let s = '', n = c + 1; while (n > 0) { s = String.fromCharCode(65 + (n - 1) % 26) + s; n = Math.floor((n - 1) / 26) } return s }

function fmtDisplay(raw: string | number, grid: import('./formula.js').Grid, style: CellStyle): string | number {
  const v = (typeof raw === 'string' && raw.startsWith('=')) ? evalFormula(raw, grid) : raw
  if (typeof v === 'number') {
    const d = style.decimals ?? (style.numFmt ? 2 : undefined)
    if (style.numFmt === 'currency') return '$' + v.toLocaleString(undefined, { minimumFractionDigits: d ?? 2, maximumFractionDigits: d ?? 2 })
    if (style.numFmt === 'percent') return (v * 100).toFixed(d ?? 0) + '%'
    if (d != null) return v.toFixed(d)
  }
  return v ?? ''
}

export function Spreadsheet({ params, onState }: { params: SpreadsheetParams, onState?: OnState }) {
  const seed: SheetCell[][] = (params.cells && params.cells.length ? params.cells : [['']]).map(
    row => row.map(v => ({ value: v == null ? '' : String(v), style: {} }))
  )
  const cols = Math.max(...seed.map(r => r.length), 3)
  const norm = seed.map(r => { const c = r.slice(); while (c.length < cols) c.push({ value: '', style: {} }); return c })
  const [grid, setGrid] = useState<SheetCell[][]>(norm)
  const [sel, setSel] = useState({ r: 0, c: 0 })
  const [range, setRange] = useState<CellRange | null>(null) // {r0,c0,r1,c1} or null
  const dragging = useRef(false)
  const selectedInput = useRef<HTMLInputElement>(null)
  const spotlight = new Set(params.features ?? [])
  const hi = params.highlight

  useEffect(() => { onState?.({ ...params, cells: grid.map(r => r.map(c => c.value)) }) }, [grid]) // eslint-disable-line
  useEffect(() => {
    if (document.activeElement !== selectedInput.current) selectedInput.current?.focus()
  }, [sel.r, sel.c])

  useEffect(() => {
    const stop = () => { dragging.current = false }
    window.addEventListener('mouseup', stop)
    return () => window.removeEventListener('mouseup', stop)
  }, [])

  const inRange = (r: number, c: number): boolean | null => range && r >= Math.min(range.r0, range.r1) && r <= Math.max(range.r0, range.r1)
    && c >= Math.min(range.c0, range.c1) && c <= Math.max(range.c0, range.c1)

  const rawGrid = grid.map(r => r.map(c => ({ value: c.value, style: c.style })))
  const setCell = (r: number, c: number, patch: Partial<SheetCell>) => setGrid(g => g.map((row, ri) => row.map((cell, ci) =>
    ri === r && ci === c ? { ...cell, ...patch } : cell)))
  const applyFeature = (f: SpreadsheetFeature) => {
    if (f.id === 'merge_center') {
      if (!range) return
      const r0 = Math.min(range.r0, range.r1), c0 = Math.min(range.c0, range.c1)
      const r1 = Math.max(range.r0, range.r1), c1 = Math.max(range.c0, range.c1)
      setGrid(g => g.map((row, ri) => row.map((cell, ci) => {
        if (ri === r0 && ci === c0) return { ...cell, style: { ...cell.style, align: 'center', merged: { rows: r1 - r0 + 1, cols: c1 - c0 + 1 }, covered: false } }
        if (ri >= r0 && ri <= r1 && ci >= c0 && ci <= c1) return { ...cell, style: { ...cell.style, covered: true } }
        return cell
      })))
      return
    }
    const apply = f.apply
    if (apply) setCell(sel.r, sel.c, { style: apply(grid[sel.r][sel.c].style) })
  }
  const groups = ['Align', 'Text', 'Number']

  return (
    <div style={{ ...card }}>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
        {groups.map(gr => (
          <div key={gr} style={{ display: 'flex', gap: 3, alignItems: 'center' }}>
            <span style={{ fontSize: 10, color: 'var(--kw-muted)', marginRight: 2 }}>{gr}</span>
            {SS_FEATURES.filter(f => f.group === gr).map(f => (
              <button key={f.id} onClick={() => applyFeature(f)} title={f.id}
                style={{
                  fontSize: 12, minWidth: 26, height: 24, cursor: 'pointer',
                  border: `1px solid ${spotlight.has(f.id) ? 'var(--kw-gold)' : 'var(--kw-line)'}`,
                  background: spotlight.has(f.id) ? 'var(--kw-gold-soft)' : 'var(--kw-surface)', color: 'var(--kw-strong)',
                  fontWeight: f.id === 'bold' ? 800 : 500, borderRadius: 5,
                }}>{f.label}</button>
            ))}
          </div>
        ))}
      </div>
      <div style={{ overflow: 'auto' }}>
        <table style={{ borderCollapse: 'collapse', fontSize: 13 }}>
          <thead>
            <tr>
              <th style={ssHead}></th>
              {grid[0].map((_, c) => <th key={c} style={ssHead}>{colName(c)}</th>)}
            </tr>
          </thead>
          <tbody>
            {grid.map((row, r) => (
              <tr key={r}>
                <td style={ssHead}>{r + 1}</td>
                {row.map((cell, c) => {
                  const st = cell.style
                  if (st.covered) return null
                  const isHi = hi && hi.row === r && hi.col === c
                  const isSel = sel.r === r && sel.c === c
                  const isInRange = inRange(r, c)
                  return (
                    <td key={c}
                      colSpan={st.merged?.cols}
                      rowSpan={st.merged?.rows}
                      onMouseDown={() => { dragging.current = true; setRange({ r0: r, c0: c, r1: r, c1: c }); setSel({ r, c }) }}
                      onMouseEnter={() => { if (dragging.current) setRange(rg => rg && { ...rg, r1: r, c1: c }) }}
                      style={{
                        border: `1px solid ${isSel ? 'var(--kw-select)' : 'var(--kw-line)'}`,
                        outline: isHi ? '2px solid var(--kw-gold)' : 'none',
                        minWidth: 70, maxWidth: st.wrap ? 90 : 220, height: 26, padding: '2px 6px',
                        textAlign: st.align || (typeof cell.value === 'number' ? 'right' : 'left'),
                        fontWeight: st.bold ? 700 : 400, fontStyle: st.italic ? 'italic' : 'normal',
                        textDecoration: st.underline ? 'underline' : 'none',
                        whiteSpace: st.wrap ? 'normal' : 'nowrap', overflow: 'hidden',
                        background: st.fill || (isInRange && !isSel ? 'var(--kw-select-soft)' : 'transparent'),
                        writingMode: st.orient ? 'vertical-rl' : 'horizontal-tb',
                      }}>
                      <input ref={isSel ? selectedInput : undefined} value={cell.value}
                        onChange={e => setCell(r, c, { value: e.target.value })}
                        onFocus={() => setSel({ r, c })}
                        style={{
                          width: '100%', border: 'none', background: 'transparent', color: 'var(--kw-strong)',
                          font: 'inherit', textAlign: 'inherit', outline: 'none',
                          display: (document.activeElement && isSel) ? undefined : 'none',
                        }} />
                      <span style={{ display: isSel ? 'none' : 'inline' }}>
                        {fmtDisplay(cell.value, rawGrid, st)}</span>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
        <button onClick={() => setGrid(g => [...g, g[0].map(() => ({ value: '', style: {} }))])}
          style={ssAddBtn}>＋ row</button>
        <button onClick={() => setGrid(g => g.map(row => [...row, { value: '', style: {} }]))}
          style={ssAddBtn}>＋ col</button>
      </div>
    </div>
  )
}
const ssHead: CSSProperties = { border: '1px solid var(--kw-line)', background: 'var(--kw-surface)', color: 'var(--kw-muted)', fontSize: 11, padding: '2px 6px', textAlign: 'center' }
const ssAddBtn: CSSProperties = { fontSize: 11, padding: '3px 9px', border: '1px solid var(--kw-line)', background: 'var(--kw-surface)', color: 'var(--kw-muted)', borderRadius: 5, cursor: 'pointer' }

const textValue = (value: unknown): string => (typeof value === 'string' ? value : '')

const parseFlashcardMedia = (value: unknown): { image?: string, audio?: string } => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const record = value as Record<string, unknown>
  const image = textValue(record.image)
  const audio = textValue(record.audio)
  return {
    ...(image ? { image } : {}),
    ...(audio ? { audio } : {}),
  }
}

interface FlashcardMedia {
  image?: string
  audio?: string
  start?: number
  end?: number
}

type FlashcardParams = WidgetParams & {
  front?: string, back?: string, cloze?: string, media?: FlashcardMedia,
}

export function Flashcard({ params }: { params: FlashcardParams }) {
  const front = textValue(params.front)
  const back = textValue(params.back)
  const cloze = textValue(params.cloze).trim()
  const media = parseFlashcardMedia(params.media)
  const [revealed, setRevealed] = useState(false)
  const [entry, setEntry] = useState('')
  const clozeIndex = cloze ? front.toLowerCase().indexOf(cloze.toLowerCase()) : -1
  const blanked = clozeIndex >= 0
  const before = blanked ? front.slice(0, clozeIndex) : front
  const after = blanked ? front.slice(clozeIndex + cloze.length) : ''
  const answer = cloze || back
  const entryMatches = entry.trim() !== '' && entry.trim().toLowerCase() === answer.trim().toLowerCase()
  const mediaView = media.image || media.audio ? (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {media.image && <img src={media.image} alt="" style={{ maxWidth: '100%', borderRadius: 8 }} />}
      {media.audio && <audio controls src={media.audio} style={{ width: '100%' }} />}
    </div>
  ) : null
  if (cloze && blanked) {
    return (
      <div style={{ ...card }}>
        {mediaView}
        <form onSubmit={e => { e.preventDefault(); setRevealed(true) }}
          style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ fontSize: 16, color: 'var(--kw-strong)', lineHeight: 1.6 }}>
            {before}
            <input aria-label="Fill in the blank" value={entry} disabled={revealed}
              onChange={e => setEntry(e.target.value)}
              style={{
                width: 120, background: 'var(--kw-inset)',
                color: 'var(--kw-strong)', border: '1px solid var(--kw-line)', borderRadius: 4,
                padding: '1px 6px', fontSize: 14, fontFamily: 'inherit', margin: '0 2px',
              }} />
            {after}
          </div>
          {!revealed && (
            <div>
              <button type="submit" style={flashcardButton}>Show answer</button>
            </div>
          )}
          {revealed && (
            <div style={{ fontSize: 15, color: 'var(--kw-strong)', borderTop: '1px solid var(--kw-line)', paddingTop: 8 }}>
              {back}
              {entry.trim() && (
                <div style={{ fontSize: 12, color: entryMatches ? 'var(--kw-ok)' : 'var(--kw-error)', marginTop: 4 }}>
                  {entryMatches ? 'Correct' : `Answer: ${answer}`}
                </div>
              )}
            </div>
          )}
        </form>
      </div>
    )
  }
  return (
    <div style={{ ...card }}>
      {mediaView}
      <button type="button" aria-expanded={revealed} onClick={() => setRevealed(r => !r)}
        style={{
          display: 'flex', flexDirection: 'column', gap: 8, width: '100%', padding: 0,
          border: 'none', background: 'transparent', color: 'inherit', textAlign: 'left',
          cursor: 'pointer', font: 'inherit',
        }}>
        <span style={{ fontSize: 16, color: 'var(--kw-strong)' }}>{front}</span>
        {revealed
          ? <span style={{ fontSize: 15, color: 'var(--kw-text)', borderTop: '1px solid var(--kw-line)', paddingTop: 8 }}>{back}</span>
          : <span style={{ fontSize: 11, color: 'var(--kw-muted)' }}>Click or tap to reveal</span>}
      </button>
    </div>
  )
}

const flashcardButton: CSSProperties = {
  fontSize: 12, padding: '4px 10px', border: '1px solid var(--kw-line)',
  background: 'var(--kw-surface)', color: 'var(--kw-strong)', borderRadius: 6, cursor: 'pointer',
}

interface ConjugationForm { label: string, form: string }

const parseConjugationForms = (value: unknown): ConjugationForm[] => {
  if (!Array.isArray(value)) return []
  const forms: ConjugationForm[] = []
  for (const item of value as unknown[]) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) continue
    const record = item as Record<string, unknown>
    const label = textValue(record.label)
    const form = textValue(record.form)
    if (label && form) forms.push({ label, form })
  }
  return forms
}

type ConjugationParams = WidgetParams & {
  lemma?: string, language?: string, headword?: string, note?: string
}

export function Conjugation({ params }: { params: ConjugationParams }) {
  const lemma = textValue(params.lemma)
  const language = textValue(params.language)
  const headword = textValue(params.headword) || lemma
  const note = textValue(params.note)
  const forms = parseConjugationForms(params.forms)
  const conjHead: CSSProperties = {
    textAlign: 'left', fontSize: 11, textTransform: 'uppercase', letterSpacing: 0.6,
    color: 'var(--kw-muted)', borderBottom: '1px solid var(--kw-line)', padding: '4px 8px 4px 0',
  }
  const conjCell: CSSProperties = {
    borderBottom: '1px solid var(--kw-line)', padding: '6px 8px 6px 0',
  }
  return (
    <div style={{ ...card }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <strong style={{ fontSize: 16, color: 'var(--kw-strong)' }}>{headword}</strong>
        {lemma && lemma !== headword && <span style={{ fontSize: 12, color: 'var(--kw-muted)' }}>{lemma}</span>}
        {language && <span style={{ fontSize: 11, color: 'var(--kw-muted)', marginLeft: 'auto' }}>{language}</span>}
      </div>
      <table aria-label={headword ? `Conjugation of ${headword}` : 'Conjugation table'}
        style={{ borderCollapse: 'collapse', width: '100%', fontSize: 13 }}>
        <thead>
          <tr>
            <th scope="col" style={conjHead}>Label</th>
            <th scope="col" style={conjHead}>Form</th>
          </tr>
        </thead>
        <tbody>
          {forms.map((f, i) => (
            <tr key={`${f.label}-${i}`}>
              <td style={{ ...conjCell, color: 'var(--kw-muted)' }}>{f.label}</td>
              <td style={{ ...conjCell, color: 'var(--kw-strong)', fontWeight: 600 }}>{f.form}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {note && <div style={{ fontSize: 12, color: 'var(--kw-muted)' }}>{note}</div>}
    </div>
  )
}

export type PipelineWidgetKind =
  | 'matrix_mul'
  | 'attention'
  | 'softmax'
  | 'function_plot'
  | 'notebook'
  | 'spreadsheet'
  | 'flashcard'
  | 'conjugation'

export type BuiltinWidgetKind = PipelineWidgetKind | 'composite'

export interface WidgetComponentProps {
  params?: WidgetParams
  onState?: (state: Record<string, unknown>) => void
}

export type WidgetComponent = ComponentType<WidgetComponentProps>

export interface WidgetDefinition {
  component: WidgetComponent
  color: string
  icon: string
  pipelineExposed: boolean
}

const defineWidget = <P extends WidgetParams>(
  component: ComponentType<{ params: P; onState?: OnState }>,
  meta: Omit<WidgetDefinition, 'component'>,
): WidgetDefinition => ({
  component: component as unknown as WidgetComponent,
  ...meta,
})

export const WIDGETS: Record<BuiltinWidgetKind, WidgetDefinition> = {
  matrix_mul: defineWidget(MatrixMul, { color: '#79c0ff', icon: '✕', pipelineExposed: true }),
  attention: defineWidget(Attention, { color: '#ffab70', icon: '◧', pipelineExposed: true }),
  softmax: defineWidget(Softmax, { color: '#ff9bce', icon: '▮', pipelineExposed: true }),
  function_plot: defineWidget(FunctionPlot, { color: '#56d364', icon: '∿', pipelineExposed: true }),
  composite: defineWidget(Composite, { color: '#79c0ff', icon: '⧉', pipelineExposed: false }),
  notebook: defineWidget(Notebook, { color: '#b48eff', icon: '🐍', pipelineExposed: true }),
  spreadsheet: defineWidget(Spreadsheet, { color: '#ffd479', icon: '▦', pipelineExposed: true }),
  flashcard: defineWidget(Flashcard, { color: '#a371f7', icon: '🃏', pipelineExposed: true }),
  conjugation: defineWidget(Conjugation, { color: '#f0883e', icon: '🔤', pipelineExposed: true }),
}

export const widgetFor = (kind: string | null | undefined): WidgetDefinition | undefined => {
  if (!kind || !Object.hasOwn(WIDGETS, kind)) return undefined
  return WIDGETS[kind as BuiltinWidgetKind]
}

export const widgetColor = (kind: string | null | undefined): string | undefined => widgetFor(kind)?.color

export const widgetIcon = (kind: string | null | undefined): string | undefined => widgetFor(kind)?.icon

export const WIDGET_COLORS: Record<string, string> = Object.fromEntries(
  Object.entries(WIDGETS).map(([kind, widget]) => [kind, widget.color]))

export const WIDGET_ICONS: Record<string, string> = Object.fromEntries(
  Object.entries(WIDGETS).map(([kind, widget]) => [kind, widget.icon]))
