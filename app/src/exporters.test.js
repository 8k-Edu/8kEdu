// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ankiUrl, buildDeckHtml, buildMarkdown, buildNotebook, isLanguageVideo } from './exporters.js'

test('anki links carry every chosen moment', () => {
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [58.2]), '/api/anki?video=kCc8FmEb1nY&t=58.2')
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [58.2, 3431]), '/api/anki?video=kCc8FmEb1nY&t=58.2&t=3431')
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [NaN, undefined]), '/api/anki?video=kCc8FmEb1nY')
})

test('only language-subject videos show the anki button', () => {
  assert.equal(isLanguageVideo({ subject: 'language_lesson' }), true)
  assert.equal(isLanguageVideo({ subject: 'language_immersion' }), true)
  assert.equal(isLanguageVideo({ subject: 'other' }), false)
  assert.equal(isLanguageVideo({}), false)
  assert.equal(isLanguageVideo(null), false)
})

test('markdown and deck exports never point at private frame files', () => {
  const concepts = [{
    time: 58, title: 'Softmax', explanation: 'e', widget: 'none', frame: 'f_000058.jpg', params: {},
  }]
  const md = buildMarkdown(concepts, 'kCc8FmEb1nY', 'Notes', 'https://8kedu.com')
  const deck = buildDeckHtml(concepts, 'kCc8FmEb1nY', 'Notes')
  assert.doesNotMatch(md, /frames\//)
  assert.doesNotMatch(deck, /frames\//)
})

test('exported notebooks define dark_mode before notebook cells', () => {
  const concepts = [{
    time: 58, title: 'Plot', explanation: 'e', widget: 'notebook', frame: 'f_000058.jpg',
    params: { cells: ["color = '#e6edf3' if dark_mode else '#1f2328'\nprint(color)"] },
  }]
  const notebook = JSON.parse(buildNotebook(concepts, 'kCc8FmEb1nY', 'Notes'))
  /** @type {{ cell_type: string, source: string }[]} */
  const cells = notebook.cells
  const setup = cells.findIndex(c => c.cell_type === 'code' && /^dark_mode = False\b/.test(c.source))
  const uses = cells.findIndex(c => c.source.includes('if dark_mode'))
  assert.ok(setup >= 0)
  assert.ok(uses > setup)
})
