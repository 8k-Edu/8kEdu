// @ts-check
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import react from '@vitejs/plugin-react'
import { createServer } from 'vite'

// The E2E smoke (tests/test_e2e_smoke.py) points this at the concepts.json its offline
// ingest → analyze run just wrote; on its own it renders the committed sample.
const conceptsPath = process.env.KEDU_CONCEPTS
  ?? fileURLToPath(new URL('../../data/kCc8FmEb1nY/concepts.json', import.meta.url))

describe('every widget spec renders', () => {
  /** @type {import('vite').ViteDevServer | undefined} */
  let vite
  /** @type {Record<string, { component: import('react').ComponentType<{ params: import('./refinement.js').WidgetParams, onState?: (state: import('./refinement.js').WidgetParams) => void }>, color: string, icon: string, pipelineExposed: boolean }>} */
  let WIDGETS
  /** @type {import('./refinement.js').WidgetSpec[]} */
  let specs

  before(async () => {
    // The matrix heatmaps read the page theme during render.
    globalThis.document ??= /** @type {Document} */ (/** @type {unknown} */ ({ documentElement: { dataset: {} } }))
    specs = JSON.parse(await readFile(conceptsPath, 'utf8'))
    vite = await createServer({
      root: fileURLToPath(new URL('..', import.meta.url)),
      configFile: false,
      plugins: [react()],
      server: { middlewareMode: true },
      appType: 'custom',
      logLevel: 'silent',
    })
    ;({ WIDGETS } = await vite.ssrLoadModule('/src/widgets'))
  })

  after(async () => {
    await vite?.close()
  })

  test('the run produced widgets', () => {
    assert.ok(specs.length > 0, `${conceptsPath} holds no specs`)
  })

  test('each spec has a kit and renders non-empty markup', () => {
    const failures = []
    for (const [i, spec] of specs.entries()) {
      const Kit = WIDGETS[spec.widget]?.component
      if (!Kit) {
        failures.push(`#${i} ${spec.widget}: no widget kit`)
        continue
      }
      try {
        const markup = renderToStaticMarkup(React.createElement(Kit, { params: spec.params ?? {}, onState: () => {} }))
        if (markup.length < 20) failures.push(`#${i} ${spec.widget}: empty markup`)
      } catch (err) {
        failures.push(`#${i} ${spec.widget}: ${err instanceof Error ? err.message : String(err)}`)
      }
    }
    assert.deepEqual(failures, [])
    console.log(`# rendered ${specs.length} widgets from ${conceptsPath}`)
  })

  test('notebook cell code starts hidden behind an accessible toggle', () => {
    const markup = renderToStaticMarkup(React.createElement(WIDGETS.notebook.component, {
      params: { cells: ['print(1)'] }, onState: () => {},
    }))
    assert.match(markup, /aria-expanded="false"/)
    assert.match(markup, /&lt;\/&gt; code/)
    assert.doesNotMatch(markup, /<textarea/)
  })

  test('flashcard starts hidden and conjugation renders its table', () => {
    const flash = renderToStaticMarkup(React.createElement(WIDGETS.flashcard.component, {
      params: { front: 'What is attention?', back: 'A weighted mix of values' }, onState: () => {},
    }))
    assert.match(flash, /aria-expanded="false"/)
    assert.match(flash, /What is attention\?/)
    assert.doesNotMatch(flash, /weighted mix/)
    const cloze = renderToStaticMarkup(React.createElement(WIDGETS.flashcard.component, {
      params: {
        front: 'Attention is a weighted mix', back: 'weighted mix', cloze: 'weighted mix',
      },
      onState: () => {},
    }))
    assert.match(cloze, /aria-label="Fill in the blank"/)
    assert.doesNotMatch(cloze, /weighted mix/)
    assert.doesNotMatch(cloze, /\d+ch/)
    const fallback = renderToStaticMarkup(React.createElement(WIDGETS.flashcard.component, {
      params: { front: 'Front text', back: 'Back text', cloze: 'absent' }, onState: () => {},
    }))
    assert.match(fallback, /aria-expanded="false"/)
    assert.match(fallback, /Front text/)
    assert.doesNotMatch(fallback, /Fill in the blank/)
    const conjugation = renderToStaticMarkup(React.createElement(WIDGETS.conjugation.component, {
      params: {
        lemma: 'hablar', language: 'Spanish', headword: 'hablar (presente)',
        forms: [{ label: 'yo', form: 'hablo' }],
      },
      onState: () => {},
    }))
    assert.match(conjugation, /hablar \(presente\)/)
    assert.match(conjugation, /hablo/)
    assert.match(conjugation, /<table/)
  })

  test('pipeline widgets match the built-in kinds in the concept schema', async () => {
    const schema = JSON.parse(await readFile(
      new URL('../../docs/plugin-api/concept.schema.json', import.meta.url), 'utf8'))
    const schemaKinds = [...schema.$defs.builtinKind.enum].sort()
    const pipelineKinds = Object.entries(WIDGETS)
      .filter(([, widget]) => widget.pipelineExposed)
      .map(([kind]) => kind)
      .sort()
    assert.deepEqual(pipelineKinds, schemaKinds)
  })

  test('every built-in widget carries complete metadata', () => {
    for (const [kind, widget] of Object.entries(WIDGETS)) {
      assert.equal(typeof widget.component, 'function', `${kind}: missing component`)
      assert.match(widget.color, /^#[0-9a-f]{6}$/i, `${kind}: invalid color`)
      assert.ok(widget.icon.length > 0, `${kind}: missing icon`)
      assert.equal(typeof widget.pipelineExposed, 'boolean', `${kind}: missing pipelineExposed`)
    }
    assert.equal(WIDGETS.composite.pipelineExposed, false)
  })

  test('the manifest schema forbids shadowing any built-in widget kind', async () => {
    const manifest = JSON.parse(await readFile(
      new URL('../../docs/plugin-api/manifest.schema.json', import.meta.url), 'utf8'))
    const shadowed = [...manifest.properties.widgets.items.properties.kind.not.enum].sort()
    assert.deepEqual(shadowed, Object.keys(WIDGETS).sort())
  })
})
