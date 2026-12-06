// @ts-check
import assert from 'node:assert/strict'
import test from 'node:test'
import { buildConceptIndex, buildSections, liveConcepts, searchTranscript, slugify } from './studyguide.js'

const cues = [
  { start: 0, end: 3, text: 'today we build a transformer' },
  { start: 3, end: 6, text: 'starting with the softmax' },
  { start: 40, end: 43, text: 'now the attention weights' },
  { start: 43, end: 46, text: 'query dot key over sqrt of the head size' },
]
const concepts = [
  { has_concept: true, widget: 'softmax', title: 'Softmax Probability Distribution', explanation: 'a', time: 4 },
  { has_concept: true, widget: 'none', title: 'skipped', time: 5 },
  { has_concept: false, widget: 'softmax', title: 'also skipped', time: 6 },
  { has_concept: true, widget: 'attention', title: 'Self-Attention Query-Key Affinity', explanation: 'b', time: 41 },
  { has_concept: true, widget: 'attention', title: 'Self-Attention Query Key Affinity', explanation: 'c', time: 44 },
]
const chapters = [{ start: 0, end: 30, title: 'intro' }, { start: 30, end: 60, title: 'attention' }]

test('liveConcepts drops empty and none specs, and sorts by time', () => {
  const live = liveConcepts(concepts)
  assert.deepEqual(live.map(c => c.time), [4, 41, 44])
})

test('buildSections bins concepts into chapters and folds repeats', () => {
  const sections = buildSections(chapters, concepts, cues)
  assert.equal(sections.length, 2)
  assert.equal(sections[0].title, 'intro')
  assert.equal(sections[0].entries.length, 1)
  assert.equal(sections[1].widgetCount, 2)
  assert.equal(sections[1].entries.length, 1)
  assert.deepEqual(sections[1].entries[0].repeats.map(r => r.time), [44])
  assert.match(sections[0].lead, /transformer/)
})

test('buildSections falls back to clustering when chapters are missing', () => {
  const sections = buildSections([], concepts, cues)
  assert.ok(sections.length >= 1)
  assert.equal(sections.reduce((n, s) => n + s.widgetCount, 0), 3)
})

test('the last chapter is stretched to cover trailing concepts', () => {
  const sections = buildSections([{ start: 0, end: 10, title: 'a' }, { start: 10, end: 20, title: 'b' }], concepts, cues)
  assert.equal(sections[1].entries.length, 1)
})

test('searchTranscript scores a window of cues and cites a timestamp', () => {
  const hits = searchTranscript(cues, 'why divide by sqrt head size', 3)
  assert.ok(hits.length)
  assert.equal(hits[0].time, 43)
  assert.ok(hits[0].score >= 2)
})

test('searchTranscript returns nothing for a query of stopwords', () => {
  assert.deepEqual(searchTranscript(cues, 'the and of', 3), [])
})

test('buildConceptIndex groups the same idea across videos', () => {
  const index = buildConceptIndex([
    { id: 'v1', title: 'one', channel: 'A', concepts },
    { id: 'v2', title: 'two', channel: 'B', concepts: [
      { has_concept: true, widget: 'attention', title: 'Self-Attention Mechanism in Transformers', explanation: 'd', time: 30 },
    ] },
  ])
  const attention = index.find(n => n.slug.includes('attention'))
  assert.ok(attention)
  assert.equal(attention.videoIds.length, 2)
  assert.equal(attention.crossVideo, true)
  assert.deepEqual(attention.teachers, ['A', 'B'])
  assert.equal(index[0].slug, attention.slug)
})

test('slugify makes a url-safe node id', () => {
  assert.equal(slugify('Self-Attention  Mechanism!'), 'self-attention-mechanism')
})
