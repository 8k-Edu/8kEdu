// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ankiUrl, buildDeckHtml, buildMarkdown } from './exporters.js'

test('anki links carry every chosen moment', () => {
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [58.2]), '/api/anki?video=kCc8FmEb1nY&t=58.2')
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [58.2, 3431]), '/api/anki?video=kCc8FmEb1nY&t=58.2&t=3431')
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [NaN, undefined]), '/api/anki?video=kCc8FmEb1nY')
})

test('markdown and deck exports never point at private frame files', () => {
  /** @type {import('./exporters.js').ExportedConcept[]} */
  const concepts = [{
    time: 58, title: 'Softmax', explanation: 'e', widget: 'none', frame: 'f_000058.jpg', params: {},
  }]
  const md = buildMarkdown(concepts, 'kCc8FmEb1nY', 'Notes', 'https://8kedu.com')
  const deck = buildDeckHtml(concepts, 'kCc8FmEb1nY', 'Notes')
  assert.doesNotMatch(md, /frames\//)
  assert.doesNotMatch(deck, /frames\//)
})
