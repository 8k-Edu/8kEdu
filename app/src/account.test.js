// @ts-check
import { describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { MENU_WIDTH, MIN_PASSWORD, checkPassword, menuAnchor } from './account.js'

test('a password shorter than Supabase allows is refused before any request', () => {
  assert.equal(MIN_PASSWORD, 6)
  assert.equal(checkPassword('12345', '12345'), 'use at least 6 characters')
  assert.equal(checkPassword('', ''), 'use at least 6 characters')
  assert.equal(checkPassword('123456', '123456'), null)
})

test('the confirm field has to match exactly', () => {
  assert.equal(checkPassword('longenough', 'longenoug'), 'the two passwords do not match')
  assert.equal(checkPassword('longenough', 'longenough '), 'the two passwords do not match')
  assert.equal(checkPassword('longenough', 'longenough'), null)
})

describe('the menu hangs above its button, on screen', () => {
  // The expanded rail: the button starts 16px in, so the menu lines up under it.
  test('a sidebar button near the bottom opens upward from its top edge', () => {
    assert.deepEqual(menuAnchor({ left: 16, top: 700 }, { width: 1440, height: 900 }),
      { left: 16, bottom: 208 })
  })

  // The collapsed rail puts the button in a 56px column; the menu cannot fit there, so it
  // starts at the 8px margin rather than 0.
  test('a button too close to the left edge is pushed to the margin', () => {
    assert.equal(menuAnchor({ left: 4, top: 700 }, { width: 1440, height: 900 }).left, 8)
  })

  test('a button too close to the right edge is pulled back so the menu stays whole', () => {
    const anchor = menuAnchor({ left: 1300, top: 700 }, { width: 1440, height: 900 })
    assert.equal(anchor.left, 1440 - MENU_WIDTH - 8)
    assert.ok(anchor.left + MENU_WIDTH <= 1432)
  })
})
