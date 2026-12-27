// @ts-check
import test from 'node:test'
import assert from 'node:assert/strict'
import { reconcileCloudEngine } from './engines.js'

test('a saved provider key selects its byok engine with that engine model', () => {
  const catalogue = [
    { id: 'default', model: 'local-model' },
    { id: 'byok:openai', model: 'gpt-5', models: ['gpt-5', 'gpt-5-mini'] },
  ]
  assert.deepEqual(
    reconcileCloudEngine('cloud', catalogue, '', 'openai'),
    { source: 'cloud', engine: 'byok:openai', model: 'gpt-5' })
})

test('an already held cloud engine is kept when no new provider was saved', () => {
  const catalogue = [{ id: 'byok:openai', model: 'gpt-5' }]
  assert.equal(reconcileCloudEngine('cloud', catalogue, 'byok:openai'), null)
})

test('a stale cloud engine is replaced by the first available one', () => {
  const catalogue = [
    { id: 'byok:anthropic', model: 'claude-sonnet', available: false },
    { id: 'byok:openai', model: 'gpt-5' },
  ]
  assert.deepEqual(
    reconcileCloudEngine('cloud', catalogue, 'byok:gemini'),
    { source: 'cloud', engine: 'byok:openai', model: 'gpt-5' })
})

test('clearing the last key leaves cloud unconnected instead of selecting anything', () => {
  assert.equal(reconcileCloudEngine('cloud', [{ id: 'default', model: 'local-model' }], 'byok:openai', 'openai'), null)
})

test('other sources are left alone', () => {
  const catalogue = [{ id: 'byok:openai', model: 'gpt-5' }]
  assert.equal(reconcileCloudEngine('local', catalogue, '', 'openai'), null)
  assert.equal(reconcileCloudEngine('kedu', catalogue, '', 'openai'), null)
})
