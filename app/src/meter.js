export const TOP_GRADE = 8

export const METER_LEVELS = {
  1: { label: '1K', color: '#9aa3a8' },
  2: { label: '2K', color: '#b07a72' },
  3: { label: '3K', color: '#d0685a' },
  4: { label: '4K', color: '#e39a3b' },
  5: { label: '5K', color: '#eccb45' },
  6: { label: '6K', color: '#8fd14f' },
  7: { label: '7K', color: '#3fd6c8' },
  8: { label: '8K', color: '#ffd166' },
}

export const SCALE_ROWS = [
  { label: '8K', range: '80–100', level: 8, blurb: 'Exceptional — accurate, engaging, and covers the lecture’s key moments.' },
  { label: '7K', range: '70–79', level: 7, blurb: 'Excellent — strong throughout, with only small gaps.' },
  { label: '6K', range: '60–69', level: 6, blurb: 'Good — genuinely useful, with noticeable gaps.' },
  { label: '5K', range: '50–59', level: 5, blurb: 'Fair — works, but shallow or uneven.' },
  { label: '4K', range: '40–49', level: 4, blurb: 'Weak — limited value or flawed explanations.' },
  { label: '3K', range: '30–39', level: 3, blurb: 'Poor — thin, flawed, or mostly filler.' },
  { label: '2K', range: '20–29', level: 2, blurb: 'Very weak — barely usable widgets.' },
  { label: '1K', range: 'below 20', level: 1, blurb: 'Failing — broken, empty, or misses the point.' },
]

export const WEIGHTS = [
  { key: 'correctness', label: 'Correctness', weight: 40, blurb: 'Are the widgets mathematically and conceptually right, and consistent with the lecture?' },
  { key: 'usefulness', label: 'Usefulness', weight: 25, blurb: 'Would a learner actually learn from them — clear, relevant, worth touching?' },
  { key: 'interactivity', label: 'Interactivity', weight: 20, blurb: 'Do they respond meaningfully to input instead of being a static picture?' },
  { key: 'coverage', label: 'Coverage', weight: 15, blurb: 'Do the widgets cover the lecture’s important moments, not just easy ones?' },
]

export function meterLevel(value) {
  if (typeof value === 'number') return Number.isInteger(value) && value >= 1 && value <= 8 ? value : null
  if (typeof value !== 'string') return null
  const m = value.trim().match(/^([1-8])\s*k?$/i)
  return m ? Number(m[1]) : null
}

export function meterInfo(value) {
  const level = meterLevel(value)
  if (level === null) return null
  const row = METER_LEVELS[level]
  return { level, label: row.label, color: row.color }
}

export function levelForScore(score) {
  const n = typeof score === 'number' && Number.isFinite(score) ? score : 0
  if (n >= 80) return 8
  if (n >= 70) return 7
  if (n >= 60) return 6
  if (n >= 50) return 5
  if (n >= 40) return 4
  if (n >= 30) return 3
  if (n >= 20) return 2
  return 1
}

export function colorForLevel(level) {
  const n = meterLevel(level) ?? 1
  return METER_LEVELS[n].color
}

export function colorForScore(score) {
  return colorForLevel(levelForScore(score))
}
