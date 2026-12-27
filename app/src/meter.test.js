import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  METER_LEVELS, SCALE_ROWS, WEIGHTS, colorForScore, levelForScore, meterInfo, meterLevel, normalizeTier, tierForLevel,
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

test('tier mapping runs S for 8K down to F for 3K-1K', () => {
  assert.equal(tierForLevel(8), 'S')
  assert.equal(tierForLevel(7), 'A')
  assert.equal(tierForLevel(6), 'B')
  assert.equal(tierForLevel(5), 'C')
  assert.equal(tierForLevel(4), 'D')
  assert.equal(tierForLevel(3), 'F')
  assert.equal(tierForLevel(2), 'F')
  assert.equal(tierForLevel(1), 'F')
  assert.equal(tierForLevel('7K'), 'A')
  assert.equal(tierForLevel(null), null)
})

test('normalizeTier trusts a known tier and falls back to the meter level', () => {
  assert.equal(normalizeTier('a', 8), 'A')
  assert.equal(normalizeTier(' s ', 4), 'S')
  assert.equal(normalizeTier(null, 8), 'S')
  assert.equal(normalizeTier('Z', 1), 'F')
  assert.equal(normalizeTier(undefined, null), null)
})

test('meterInfo carries label, tier and color for a valid grade', () => {
  const info = meterInfo('8K')
  assert.deepEqual(info, { level: 8, label: '8K', tier: 'S', color: METER_LEVELS[8].color })
  assert.equal(meterInfo('unrated'), null)
})

test('subscore color boundaries match the scale', () => {
  assert.equal(levelForScore(90), 8)
  assert.equal(levelForScore(89), 7)
  assert.equal(levelForScore(80), 7)
  assert.equal(levelForScore(79), 6)
  assert.equal(levelForScore(70), 6)
  assert.equal(levelForScore(60), 5)
  assert.equal(levelForScore(50), 4)
  assert.equal(levelForScore(49), 3)
  assert.equal(levelForScore(Number.NaN), 3)
  assert.equal(colorForScore(95), METER_LEVELS[8].color)
  assert.equal(colorForScore(20), METER_LEVELS[3].color)
})

test('the published scale covers every level and the weights sum to 100', () => {
  assert.deepEqual(SCALE_ROWS.map(r => r.label), ['8K', '7K', '6K', '5K', '4K', '3K–1K'])
  assert.equal(new Set(SCALE_ROWS.map(r => r.tier)).size, 6)
  assert.equal(WEIGHTS.reduce((sum, w) => sum + w.weight, 0), 100)
  assert.deepEqual(WEIGHTS.map(w => [w.label, w.weight]), [
    ['Correctness', 40], ['Usefulness', 25], ['Interactivity', 20], ['Coverage', 15],
  ])
})
