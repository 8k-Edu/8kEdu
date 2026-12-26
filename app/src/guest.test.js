// @ts-check
// What this guards: the guest id is the whole identity of a visitor whose browser has no
// Supabase session, and /pub/vote trusts it. A predictable id would let one visitor vote as
// another, which is why the generator must not fall back to Math.random.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { newGuestId } from './guest.js'

test('a guest id keeps the guest- prefix and six characters', () => {
  assert.match(newGuestId(), /^guest-[a-z0-9]{6}$/)
})

test('every draw is its own id', () => {
  const ids = new Set(Array.from({ length: 500 }, newGuestId))
  assert.equal(ids.size, 500)
})

test('ids do not come from Math.random', () => {
  const random = Math.random
  Math.random = () => { throw new Error('a guest id must come from crypto.getRandomValues') }
  try {
    assert.match(newGuestId(), /^guest-[a-z0-9]{6}$/)
  } finally {
    Math.random = random
  }
})
