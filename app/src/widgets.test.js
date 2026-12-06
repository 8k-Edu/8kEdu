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
  /** @type {Record<string, import('react').ComponentType<{ params: import('./refinement.js').WidgetParams, onState?: (state: import('./refinement.js').WidgetParams) => void }>>} */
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
    ;({ WIDGETS } = await vite.ssrLoadModule('/src/widgets.jsx'))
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
      const Kit = WIDGETS[spec.widget]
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
})
