// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { SAVED_KEY, readSaved, saveVideo, toggleSaved, unsaveVideo, writeSaved } from './saved.js'

/**
 * @param {Record<string, string>} entries
 * @returns {import('./saved.js').SavedStorage}
 */
const memoryStorage = (entries) => {
  const map = new Map(Object.entries(entries))
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, String(v)) },
  }
}

test('readSaved returns an empty list for missing, invalid or non-array storage', () => {
  assert.deepEqual(readSaved(memoryStorage({})), [])
  assert.deepEqual(readSaved(memoryStorage({ [SAVED_KEY]: '{not json' })), [])
  assert.deepEqual(readSaved(memoryStorage({ [SAVED_KEY]: '{"a":1}' })), [])
  assert.deepEqual(readSaved(memoryStorage({ [SAVED_KEY]: '"abc"' })), [])
})

test('readSaved keeps valid ids in order and drops bad ones and duplicates', () => {
  const raw = JSON.stringify(['b', '', '  ', 42, null, 'a', 'b', ' c '])
  assert.deepEqual(readSaved(memoryStorage({ [SAVED_KEY]: raw })), ['b', 'a', 'c'])
})

test('saveVideo appends new ids in order and ignores duplicates and invalid ids', () => {
  const start = ['a', 'b']
  assert.deepEqual(saveVideo(start, 'c'), ['a', 'b', 'c'])
  assert.deepEqual(saveVideo(start, 'a'), start)
  assert.deepEqual(saveVideo(start, '   '), start)
  assert.deepEqual(saveVideo(start, 7), start)
  assert.deepEqual(start, ['a', 'b'])
})

test('toggleSaved adds at the end and removes from the list', () => {
  const saved = toggleSaved(['a'], 'b')
  assert.deepEqual(saved, ['a', 'b'])
  assert.deepEqual(toggleSaved(saved, 'a'), ['b'])
  assert.deepEqual(unsaveVideo(saved, 'missing'), saved)
  assert.deepEqual(toggleSaved(['b'], 'a'), ['b', 'a'])
  assert.deepEqual(toggleSaved(saved, ''), saved)
})

test('writeSaved round-trips through storage and filters invalid ids', () => {
  const storage = memoryStorage({})
  writeSaved(['b', '', 'a', 'b', 'c'], storage)
  assert.equal(storage.getItem(SAVED_KEY), JSON.stringify(['b', 'a', 'c']))
  assert.deepEqual(readSaved(storage), ['b', 'a', 'c'])
})

test('storage failures never throw', () => {
  /** @type {import('./saved.js').SavedStorage} */
  const hostile = {
    getItem: () => { throw new Error('blocked') },
    setItem: () => { throw new Error('blocked') },
  }
  assert.deepEqual(readSaved(hostile), [])
  writeSaved(['a'], hostile)
})
