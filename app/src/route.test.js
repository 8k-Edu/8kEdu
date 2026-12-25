// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { appRoot, videoFromLocation } from './route.js'

test('the query wins, as every in-app link uses it', () => {
  assert.equal(videoFromLocation('/v/kCc8FmEb1nY', '?v=aircAruvnKk'), 'aircAruvnKk')
})

test('a share path opens its video', () => {
  assert.equal(videoFromLocation('/v/kCc8FmEb1nY', ''), 'kCc8FmEb1nY')
})

test('anything else opens no video', () => {
  assert.equal(videoFromLocation('/', ''), null)
  assert.equal(videoFromLocation('/', '?view=agent'), null)
  assert.equal(videoFromLocation('/nested/v/kCc8FmEb1nY', ''), null)
  assert.equal(videoFromLocation('/v/short', ''), null)
})

test('an upload opens in-app by ?v= but never through a public share path', () => {
  assert.equal(videoFromLocation('/', '?v=up-0123456789ab'), 'up-0123456789ab')
  assert.equal(videoFromLocation('/v/up-0123456789ab', ''), null)
})

test('appRoot strips only the share path', () => {
  assert.equal(appRoot('/v/kCc8FmEb1nY'), '/')
  assert.equal(appRoot('/nested/v/kCc8FmEb1nY'), '/nested/v/kCc8FmEb1nY')
  assert.equal(appRoot('/other/'), '/other/')
})
