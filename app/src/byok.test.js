// @ts-check
import test from 'node:test'
import assert from 'node:assert/strict'
import { FALLBACK_PROVIDERS, keyState, modelsFor } from './byok.js'

test('a server without providers falls back to the fixed list', () => {
  const { providers, held } = keyState({ held: ['openai'] })
  assert.deepEqual(providers.map(p => p.id), FALLBACK_PROVIDERS.map(p => p.id))
  assert.deepEqual(held, ['openai'])
})

test('provider fields the older server omits are optional', () => {
  const { providers } = keyState({ providers: [{ id: 'custom', label: 'Custom', held: true }] })
  assert.deepEqual(providers, [{
    id: 'custom', label: 'Custom', prefix: '', docs: '', vision: false,
    models: [], defaultModel: '', held: true,
  }])
})

test('a known provider keeps its docs and vision hint when the server omits them', () => {
  const { providers } = keyState({ providers: [{ id: 'openai', label: 'OpenAI' }] })
  assert.equal(providers[0].docs, 'https://platform.openai.com/api-keys')
  assert.equal(providers[0].vision, true)
  assert.equal(providers[0].prefix, 'sk-')
})

test('held falls back to the per-provider flag', () => {
  const { held } = keyState({
    providers: [{ id: 'openai', held: true }, { id: 'gemini', held: false }],
  })
  assert.deepEqual(held, ['openai'])
})

test('models keep the default first and drop duplicates', () => {
  assert.deepEqual(
    modelsFor(/** @type {import('./byok.js').ProviderRecord} */ ({ defaultModel: 'a', models: ['b', 'a', 'c'] })),
    ['a', 'b', 'c'])
})

test('a first render before /api/keys resolves still has a model list', () => {
  const { providers } = keyState(undefined)
  assert.doesNotThrow(() => providers.forEach(modelsFor))
  assert.doesNotThrow(() => modelsFor(/** @type {import('./byok.js').ProviderRecord} */ ({})))
  assert.deepEqual(modelsFor(providers.find(p => p.id === 'openai')), ['gpt-5'])
})
