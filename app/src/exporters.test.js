// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ankiUrl } from './exporters.js'

test('anki links carry every chosen moment under the deploy prefix', () => {
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [58.2]), '/api/anki?video=kCc8FmEb1nY&t=58.2')
  assert.equal(ankiUrl('/8kedu', 'kCc8FmEb1nY', [58.2, 3431]), '/8kedu/api/anki?video=kCc8FmEb1nY&t=58.2&t=3431')
  assert.equal(ankiUrl('', 'kCc8FmEb1nY', [NaN, undefined]), '/api/anki?video=kCc8FmEb1nY')
})
