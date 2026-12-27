// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { backLabel, backTarget, backText, entryFor, sameSearch } from './history.js'

test('Explore to a Library watch page remembers Explore as the origin', () => {
  const state = entryFor('?view=explore')
  assert.equal(backTarget(state, '?view=library&watch=kCc8FmEb1nY'), '?view=explore')
  assert.equal(backLabel('?view=explore'), 'Explore')
  assert.equal(backText('?view=explore'), '← back to Explore')
})

test('a direct link has no in-app origin and falls back', () => {
  assert.equal(backTarget(null, '?view=library&watch=kCc8FmEb1nY'), null)
  assert.equal(backTarget({}, '?view=library&watch=kCc8FmEb1nY'), null)
  assert.equal(backTarget({ from: 42 }, '?view=library&watch=kCc8FmEb1nY'), null)
})

test('an origin equal to the current page is not a back target', () => {
  assert.equal(backTarget(entryFor('?view=explore'), '?view=explore'), null)
  assert.equal(backTarget(entryFor('?view=explore&tab=trending'), '?tab=trending&view=explore'), null)
})

test('sameSearch ignores parameter order and a leading question mark', () => {
  assert.equal(sameSearch('?view=library&watch=abc', 'view=library&watch=abc'), true)
  assert.equal(sameSearch('?view=explore&tab=trending', '?tab=trending&view=explore'), true)
  assert.equal(sameSearch('', '?'), true)
  assert.equal(sameSearch('?view=explore&feeds=1', '?view=explore'), false)
})

test('labels name the page the back control returns to', () => {
  assert.equal(backLabel('?view=explore'), 'Explore')
  assert.equal(backLabel('?view=study&v=kCc8FmEb1nY'), 'study guide')
  assert.equal(backLabel(''), 'Home')
  assert.equal(backLabel('?'), 'Home')
  assert.equal(backLabel('?view=library&src=hackertube'), 'the list')
  assert.equal(backLabel('?view=library&watch=kCc8FmEb1nY'), 'the video')
  assert.equal(backLabel('?view=nowhere'), 'back')
  assert.equal(backText('?view=nowhere'), '← back')
})
