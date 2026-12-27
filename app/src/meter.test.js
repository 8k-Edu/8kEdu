import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  METER_LEVELS, SCALE_ROWS, WEIGHTS, colorForScore, levelForScore, meterInfo, meterLevel,
} from './meter.js'

test('meterLevel accepts 1K..8K strings and numbers, and rejects everything else', () => {
  assert.equal(meterLevel('8K'), 8)
  assert.equal(meterLevel(' 7k '), 7)
  assert.equal(meterLevel('1K'), 1)
  assert.equal(meterLevel(6), 6)
  assert.equal(meterLevel(null), null)
  assert.equal(meterLevel(undefined), null)
  assert.equal(meterLevel(''), null)
  assert.equal(meterLevel('0K'), null)
  assert.equal(meterLevel('9K'), null)
  assert.equal(meterLevel('8K+'), null)
  assert.equal(meterLevel(8.5), null)
})

test('meterInfo carries label and color for a valid grade', () => {
  const info = meterInfo('8K')
  assert.deepEqual(info, { level: 8, label: '8K', color: METER_LEVELS[8].color })
  assert.equal(meterInfo('unrated'), null)
  assert.equal('tier' in METER_LEVELS[8], false)
})

test('score bands map 80+ to 8K and descend in tens to 1K', () => {
  assert.equal(levelForScore(100), 8)
  assert.equal(levelForScore(80), 8)
  assert.equal(levelForScore(79), 7)
  assert.equal(levelForScore(70), 7)
  assert.equal(levelForScore(69), 6)
  assert.equal(levelForScore(60), 6)
  assert.equal(levelForScore(59), 5)
  assert.equal(levelForScore(50), 5)
  assert.equal(levelForScore(49), 4)
  assert.equal(levelForScore(40), 4)
  assert.equal(levelForScore(39), 3)
  assert.equal(levelForScore(30), 3)
  assert.equal(levelForScore(29), 2)
  assert.equal(levelForScore(20), 2)
  assert.equal(levelForScore(19), 1)
  assert.equal(levelForScore(Number.NaN), 1)
})

test('subscore colors match the meter scale', () => {
  assert.equal(colorForScore(85), METER_LEVELS[8].color)
  assert.equal(colorForScore(75), METER_LEVELS[7].color)
  assert.equal(colorForScore(20), METER_LEVELS[2].color)
  assert.equal(colorForScore(0), METER_LEVELS[1].color)
})

test('the published scale covers every level and the weights sum to 100', () => {
  assert.deepEqual(SCALE_ROWS.map(r => r.label), ['8K', '7K', '6K', '5K', '4K', '3K', '2K', '1K'])
  assert.equal(SCALE_ROWS.every(row => !('tier' in row)), true)
  assert.equal(WEIGHTS.reduce((sum, w) => sum + w.weight, 0), 100)
  assert.deepEqual(WEIGHTS.map(w => [w.label, w.weight]), [
    ['Correctness', 40], ['Usefulness', 25], ['Interactivity', 20], ['Coverage', 15],
  ])
})
