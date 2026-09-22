const STOPWORDS = new Set([
  'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'to', 'for', 'with', 'via', 'as', 'at', 'by',
  'from', 'into', 'its', 'it', 'is', 'are', 'was', 'be', 'this', 'that', 'these', 'those', 'how',
  'what', 'why', 'when', 'using', 'used', 'use', 'live', 'you', 'your', 'can', 'we', 'i',
])

const WORD = /[a-z0-9]+/g

export function tokenize(text) {
  return String(text || '').toLowerCase().match(WORD) || []
}

export function significantTokens(text) {
  return tokenize(text).filter(w => w.length > 2 && !STOPWORDS.has(w))
}

export function slugify(name) {
  return String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
}

export function isLiveConcept(c) {
  return Boolean(c) && c.has_concept !== false && Boolean(c.widget) && c.widget !== 'none'
}

export function liveConcepts(concepts) {
  return (concepts || []).filter(isLiveConcept)
    .map(c => ({ ...c, time: Number(c.time) || 0 }))
    .sort((a, b) => a.time - b.time)
}

const titleKey = (c) => significantTokens(c.title).join(' ') || String(c.title || '').toLowerCase()

export function dedupeByTitle(concepts) {
  const featured = []
  const seen = new Map()
  for (const c of concepts) {
    const key = titleKey(c)
    const first = seen.get(key)
    if (first) { first.repeats.push(c); continue }
    const entry = { concept: c, repeats: [] }
    seen.set(key, entry)
    featured.push(entry)
  }
  return featured
}

function cleanText(raw, limit) {
  const text = String(raw || '').replace(/\s+/g, ' ').trim()
  if (text.length <= limit) return text
  const cut = text.slice(0, limit)
  const stop = cut.lastIndexOf(' ')
  return `${(stop > limit * 0.6 ? cut.slice(0, stop) : cut).trim()}…`
}

export function passageAround(cues, time, before = 16, after = 24, limit = 300) {
  const hits = (cues || []).filter(q => q.start >= time - before && q.start <= time + after)
  return cleanText(hits.map(q => q.text).join(' '), limit)
}

export function leadPassage(cues, start, end, limit = 360) {
  const hits = []
  for (const q of cues || []) {
    if (q.start < start) continue
    if (q.start >= end) break
    hits.push(q.text)
    if (hits.join(' ').length > limit * 1.4) break
  }
  return cleanText(hits.join(' '), limit)
}

function chapterBounds(chapters, concepts) {
  const usable = (chapters || [])
    .filter(ch => Number.isFinite(Number(ch.start)))
    .map(ch => ({ title: String(ch.title || 'Untitled'), start: Number(ch.start), end: Number(ch.end) }))
    .sort((a, b) => a.start - b.start)
  if (usable.length < 2) return null
  const last = concepts.length ? concepts[concepts.length - 1].time : 0
  return usable.map((ch, i) => ({
    title: ch.title,
    start: ch.start,
    end: i === usable.length - 1
      ? Math.max(Number.isFinite(ch.end) ? ch.end : 0, last + 1)
      : usable[i + 1].start,
  }))
}

// No chapters: cut the lecture where the gap between consecutive teachable moments is
// widest, so a section break lands on a topic change rather than on a fixed clock interval.
function clusteredBounds(concepts, perSection = 4) {
  if (!concepts.length) return []
  const groups = []
  let current = [concepts[0]]
  for (const c of concepts.slice(1)) {
    const gap = c.time - current[current.length - 1].time
    if (current.length >= perSection && gap > 30) { groups.push(current); current = [] }
    current.push(c)
  }
  groups.push(current)
  return groups.map((g, i) => ({
    title: g[0].title,
    start: i === 0 ? 0 : g[0].time - 5,
    end: i === groups.length - 1 ? g[g.length - 1].time + 60 : groups[i + 1][0].time - 5,
  }))
}

export function buildSections(chapters, concepts, cues) {
  const live = liveConcepts(concepts)
  const bounds = chapterBounds(chapters, live) || clusteredBounds(live)
  return bounds.map((b, i) => {
    const inside = live.filter(c => c.time >= b.start && c.time < b.end)
    return {
      id: `s${i + 1}`,
      index: i + 1,
      title: b.title,
      start: b.start,
      end: b.end,
      lead: leadPassage(cues, b.start, b.end),
      entries: dedupeByTitle(inside).map(e => ({
        concept: e.concept,
        repeats: e.repeats,
        passage: passageAround(cues, e.concept.time),
      })),
      widgetCount: inside.length,
    }
  })
}

export function guideSummary(sections, concepts) {
  const live = liveConcepts(concepts)
  const kinds = {}
  for (const c of live) kinds[c.widget] = (kinds[c.widget] || 0) + 1
  return {
    sections: sections.length,
    moments: live.length,
    distinct: sections.reduce((n, s) => n + s.entries.length, 0),
    kinds: Object.entries(kinds).sort((a, b) => b[1] - a[1]),
    span: live.length ? live[live.length - 1].time : 0,
    highlights: live.filter(c => c.explanation).slice(0, 3),
  }
}

// Auto-caption cues are 2-3s fragments, so a single cue rarely holds a whole question's
// vocabulary — score a window of them instead.
export function searchTranscript(cues, query, limit = 6, window = 8) {
  const wanted = new Set(significantTokens(query))
  if (!wanted.size) return []
  const list = cues || []
  const scored = []
  for (let i = 0; i < list.length; i++) {
    const hits = new Set()
    let first = -1
    for (let j = i; j < Math.min(list.length, i + window); j++) {
      for (const w of tokenize(list[j].text)) {
        if (!wanted.has(w)) continue
        hits.add(w)
        if (first < 0) first = j
      }
    }
    if (hits.size) scored.push({ i: first, score: hits.size, time: list[first].start })
  }
  scored.sort((a, b) => b.score - a.score || a.time - b.time)
  const picked = []
  for (const s of scored) {
    if (picked.some(p => Math.abs(p.time - s.time) < 60)) continue
    picked.push(s)
    if (picked.length >= limit) break
  }
  return picked.sort((a, b) => a.time - b.time).map(s => ({
    time: list[s.i].start,
    score: s.score,
    text: cleanText(list.slice(Math.max(0, s.i - 2), s.i + window).map(q => q.text).join(' '), 320),
  }))
}

function candidateKeys(title) {
  const words = significantTokens(title)
  const keys = new Set(words)
  for (let i = 0; i + 1 < words.length; i++) keys.add(`${words[i]} ${words[i + 1]}`)
  return [...keys]
}

// Cross-video grouping mirrors agent/kg.py: the shared vocabulary IS the concept. A title's
// cluster is its most widely-shared phrase, so "Self-Attention Query-Key Affinity" (Karpathy)
// and "Self-Attention Mechanism in Transformers" (VisualAI) land on the same node.
export function buildConceptIndex(videos) {
  const exemplars = []
  for (const v of videos || []) {
    for (const c of liveConcepts(v.concepts)) {
      exemplars.push({
        videoId: v.id,
        videoTitle: v.title || v.id,
        channel: v.channel || '',
        time: c.time,
        widget: c.widget,
        title: c.title,
        explanation: c.explanation || '',
        spec: c,
        keys: candidateKeys(c.title),
      })
    }
  }
  const df = new Map()
  for (const e of exemplars) for (const k of e.keys) df.set(k, (df.get(k) || 0) + 1)

  const score = (k) => {
    const n = df.get(k) || 0
    return [n, k.includes(' ') ? 1 : 0, k.length]
  }
  const nodes = new Map()
  for (const e of exemplars) {
    let best = null
    for (const k of e.keys) {
      if (!best) { best = k; continue }
      const [a, b] = [score(k), score(best)]
      if (a[0] > b[0] || (a[0] === b[0] && (a[1] > b[1] || (a[1] === b[1] && a[2] > b[2])))) best = k
    }
    if (!best) continue
    const slug = slugify(best)
    if (!nodes.has(slug)) nodes.set(slug, { slug, name: best, exemplars: [] })
    nodes.get(slug).exemplars.push(e)
  }
  return [...nodes.values()].map(n => {
    const videoIds = [...new Set(n.exemplars.map(e => e.videoId))]
    return {
      ...n,
      exemplars: n.exemplars.sort((a, b) => a.videoId.localeCompare(b.videoId) || a.time - b.time),
      videoIds,
      teachers: [...new Set(n.exemplars.map(e => e.channel).filter(Boolean))],
      widgets: [...new Set(n.exemplars.map(e => e.widget))],
      crossVideo: videoIds.length > 1,
    }
  }).sort((a, b) => b.videoIds.length - a.videoIds.length
    || b.exemplars.length - a.exemplars.length
    || a.name.localeCompare(b.name))
}
