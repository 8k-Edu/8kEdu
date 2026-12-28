// @ts-check
import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import {
  FALLBACK_PLAYBACK_RATES, availableQualityLevels, captionTrackLabel, findActiveCaptionTrack,
  formatPlaybackRate, isCaptionTrackActive, normalizePlaybackRates, parseActiveCaption,
  parseCaptionTracks, playerShortcut, qualityLabel,
} from './player.js'

describe('playback rate labels and options', () => {
  test('rates from the player are sorted, deduped and fall back when empty or broken', () => {
    assert.deepEqual(normalizePlaybackRates([2, 1, 0.5, 2, -1, NaN, '1']), [0.5, 1, 2])
    assert.deepEqual(normalizePlaybackRates([]), FALLBACK_PLAYBACK_RATES)
    assert.deepEqual(normalizePlaybackRates(null), FALLBACK_PLAYBACK_RATES)
  })

  test('rates format without trailing zeros', () => {
    assert.equal(formatPlaybackRate(1), '1x')
    assert.equal(formatPlaybackRate(1.5), '1.5x')
    assert.equal(formatPlaybackRate(0.25), '0.25x')
    assert.equal(formatPlaybackRate(0), '1x')
  })
})

describe('quality stays read-only unless the API really offers it', () => {
  test('missing getter, missing setter or thrown calls yield no selector', () => {
    assert.deepEqual(availableQualityLevels(undefined), [])
    assert.deepEqual(availableQualityLevels({ setPlaybackQualityRange() {} }), [])
    assert.deepEqual(availableQualityLevels({ getAvailableQualityLevels: () => ['hd1080'] }), [])
    assert.deepEqual(availableQualityLevels({ getAvailableQualityLevels: () => { throw new Error('nope') }, setPlaybackQualityRange() {} }), [])
  })

  test('reported levels are filtered and labelled nicely', () => {
    assert.deepEqual(
      availableQualityLevels({
        getAvailableQualityLevels: () => ['auto', 'hd1080', 'hd720', 'hd1080', '', 4],
        setPlaybackQualityRange() {},
      }),
      ['hd1080', 'hd720'],
    )
    assert.equal(qualityLabel('hd1080'), '1080p')
    assert.equal(qualityLabel('large'), '480p')
    assert.equal(qualityLabel('auto'), 'Auto')
    assert.equal(qualityLabel('custom'), 'custom')
  })
})

describe('caption track parsing', () => {
  test('malformed entries and duplicates are dropped', () => {
    const tracks = parseCaptionTracks([
      null,
      { languageCode: 'en', displayName: 'English' },
      { languageCode: 'en', displayName: 'English' },
      { languageCode: 'es', languageName: 'Spanish', kind: 'asr' },
      { displayName: 'no code' },
    ])
    assert.equal(tracks.length, 2)
    assert.equal(captionTrackLabel(tracks[0]), 'English')
    assert.equal(captionTrackLabel(tracks[1]), 'Spanish')
    assert.equal(tracks[1].languageCode, 'es')
  })

  test('an empty track object means captions are off', () => {
    assert.equal(parseActiveCaption({}), null)
    assert.deepEqual(parseActiveCaption({ languageCode: 'fr', kind: 'asr' }), { languageCode: 'fr', kind: 'asr' })
    assert.deepEqual(parseActiveCaption('de'), { languageCode: 'de' })
  })

  test('active matching prefers the exact kind when a language has two tracks', () => {
    const tracks = parseCaptionTracks([
      { languageCode: 'en', displayName: 'English' },
      { languageCode: 'en', displayName: 'English (auto-generated)', kind: 'asr' },
    ])
    const active = { languageCode: 'en', kind: 'asr' }
    assert.equal(findActiveCaptionTrack(tracks, active)?.key, tracks[1].key)
    assert.equal(isCaptionTrackActive(tracks, active, tracks[1]), true)
    assert.equal(isCaptionTrackActive(tracks, active, tracks[0]), false)
  })
})

describe('player keyboard shortcuts', () => {
  test('maps playback, seek, volume, caps and fullscreen keys', () => {
    assert.deepEqual(playerShortcut(' '), { type: 'togglePlay' })
    assert.deepEqual(playerShortcut('K'), { type: 'togglePlay' })
    assert.deepEqual(playerShortcut('j'), { type: 'seekBy', seconds: -10 })
    assert.deepEqual(playerShortcut('L'), { type: 'seekBy', seconds: 10 })
    assert.deepEqual(playerShortcut('ArrowLeft'), { type: 'seekBy', seconds: -5 })
    assert.deepEqual(playerShortcut('ArrowRight'), { type: 'seekBy', seconds: 5 })
    assert.deepEqual(playerShortcut('ArrowUp'), { type: 'volumeBy', delta: 5 })
    assert.deepEqual(playerShortcut('ArrowDown'), { type: 'volumeBy', delta: -5 })
    assert.deepEqual(playerShortcut('m'), { type: 'toggleMute' })
    assert.deepEqual(playerShortcut('f'), { type: 'toggleFullscreen' })
    assert.deepEqual(playerShortcut('c'), { type: 'toggleCaptions' })
    assert.deepEqual(playerShortcut('5'), { type: 'seekPercent', percent: 50 })
    assert.deepEqual(playerShortcut('0'), { type: 'seekPercent', percent: 0 })
  })

  test('modified keys and unknown keys are left to the browser', () => {
    assert.equal(playerShortcut('k', { ctrlKey: true }), null)
    assert.equal(playerShortcut('f', { metaKey: true }), null)
    assert.equal(playerShortcut('c', { altKey: true }), null)
    assert.equal(playerShortcut('x'), null)
    assert.equal(playerShortcut('Enter'), null)
  })
})
