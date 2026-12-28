// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  clampWidgetWidth, clearWidgetWidth, defaultWidgetWidth, readWidgetWidth,
  widgetBounds, writeWidgetWidth,
} from './split.js'

test('widget bounds keep both columns usable across page widths', () => {
  assert.deepEqual(widgetBounds(1016), { min: 320, max: 618 })
  assert.deepEqual(widgetBounds(1650), { min: 320, max: 1061 })
  assert.equal(clampWidgetWidth(100, 1650), 320)
  assert.equal(clampWidgetWidth(5000, 1650), 1061)
  assert.equal(clampWidgetWidth(600, 1650), 600)
})

test('default widget width gives way as the page grows', () => {
  assert.equal(defaultWidgetWidth(1016), 496)
  assert.equal(defaultWidgetWidth(1161), 510)
  assert.equal(defaultWidgetWidth(1650), 559)
})

test('a dragged width round-trips and falls back safely', () => {
  const store = new Map()
  /** @type {Storage} */
  const memory = {
    get length() { return store.size },
    clear() { store.clear() },
    getItem: /** @param {string} k */ k => store.get(k) ?? null,
    key: /** @param {number} i */ i => [...store.keys()][i] ?? null,
    setItem: /** @param {string} k @param {string} v */ (k, v) => { store.set(k, String(v)) },
    removeItem: /** @param {string} k */ k => { store.delete(k) },
  }
  assert.equal(readWidgetWidth(memory), null)
  writeWidgetWidth(640, memory)
  assert.equal(readWidgetWidth(memory), 640)
  clearWidgetWidth(memory)
  assert.equal(readWidgetWidth(memory), null)
  /** @type {Storage} */
  const broken = {
    length: 0,
    clear() { throw new Error('denied') },
    getItem() { throw new Error('denied') },
    key() { throw new Error('denied') },
    setItem() { throw new Error('denied') },
    removeItem() { throw new Error('denied') },
  }
  assert.equal(readWidgetWidth(broken), null)
  assert.doesNotThrow(() => writeWidgetWidth(500, broken))
  assert.doesNotThrow(() => clearWidgetWidth(broken))
})
