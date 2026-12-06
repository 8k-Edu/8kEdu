// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  HEIGHT, createRegistry, loadPlugins, parseAllowlist, readPluginMessage, validateManifest,
} from './plugins.js'

/**
 * @typedef {object} ExampleWidget
 * @property {string} kind
 * @property {string} entry
 * @property {string} [title]
 * @property {number} [height]
 */

/**
 * @typedef {object} ExampleManifest
 * @property {string} name
 * @property {string} version
 * @property {string} [description]
 * @property {ExampleWidget[]} widgets
 */

/** @type {ExampleManifest} */
const example = JSON.parse(readFileSync(new URL('../../docs/plugin-api/example/manifest.json', import.meta.url), 'utf8'))
const app = { appOrigin: 'https://8kedu.example', builtins: ['softmax', 'matrix_mul'] }

test('the documented example manifest loads', () => {
  const [w] = validateManifest(example, 'https://plugins.example/bars/manifest.json', app)
  assert.equal(w.kind, 'example_bars')
  assert.equal(w.entry, 'https://plugins.example/bars/bars.html')
  assert.equal(w.height, 260)
})

test('plain http is accepted only from the app origin or loopback', () => {
  assert.throws(() => validateManifest(example, 'http://plugins.example/manifest.json', app), /https or same-origin/)
  const [w] = validateManifest(example, '/plugins/bars/manifest.json', app)
  assert.equal(w.entry, 'https://8kedu.example/plugins/bars/bars.html')
  const [local] = validateManifest(example, 'http://localhost:8800/manifest.json', app)
  assert.equal(local.entry, 'http://localhost:8800/bars.html')
})

test('a manifest cannot shadow a built-in, smuggle a foreign entry or a bad kind', () => {
  const at = 'https://plugins.example/m.json'
  /** @param {Partial<ExampleWidget>} w */
  const widget = (w) => ({ ...example, widgets: [{ ...example.widgets[0], ...w }] })
  assert.throws(() => validateManifest(widget({ kind: 'softmax' }), at, app), /built in/)
  assert.throws(() => validateManifest(widget({ entry: 'https://evil.example/x.html' }), at, app), /origin/)
  assert.throws(() => validateManifest(widget({ entry: 'javascript:alert(1)' }), at, app), /origin/)
  assert.throws(() => validateManifest(widget({ kind: 'Bad-Kind' }), at, app), /kind/)
  assert.throws(() => validateManifest({ ...example, widgets: [] }, at, app), /widgets/)
  assert.throws(() => validateManifest(null, at, app), /object/)
})

test('heights are clamped and messages are filtered to the protocol', () => {
  const [w] = validateManifest({ ...example, widgets: [{ kind: 'tall', entry: 'x.html', height: 99999 }] },
    'https://p.example/m.json', app)
  assert.equal(w.height, HEIGHT.max)
  assert.deepEqual(readPluginMessage({ type: 'kedu:resize', height: 5 }), { type: 'resize', height: HEIGHT.min })
  assert.deepEqual(readPluginMessage({ type: 'kedu:state', state: { a: 1 } }), { type: 'state', state: { a: 1 } })
  assert.equal(readPluginMessage({ type: 'kedu:state', state: [1] }), null)
  assert.equal(readPluginMessage({ type: 'navigate', url: 'https://evil.example' }), null)
  assert.equal(readPluginMessage('kedu:ready'), null)
})

test('loading skips a broken manifest and keeps the good one', async () => {
  const registry = createRegistry()
  let notified = 0
  registry.subscribe(() => { notified += 1 })
  /** @param {string | URL | Request} url */
  const fetcher = async (url) => (String(url).includes('good')
    ? new Response(JSON.stringify(example))
    : new Response(null, { status: 404 }))
  const skipped = []
  const kinds = await loadPlugins(registry, parseAllowlist('https://p.example/good.json, https://p.example/gone.json'),
    { ...app, fetcher, log: (m) => skipped.push(m) })
  assert.deepEqual(kinds, ['example_bars'])
  const registered = registry.get('example_bars')
  assert.ok(registered)
  assert.equal(registered.plugin, 'example-bars')
  assert.equal(skipped.length, 1)
  assert.equal(notified, 1)
})
