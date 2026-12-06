// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { appRoot, videoFromLocation } from './route.js'

test('the query wins, as every in-app link uses it', () => {
  assert.equal(videoFromLocation('/v/kCc8FmEb1nY', '?v=aircAruvnKk'), 'aircAruvnKk')
})

test('a share path opens its video under either build base', () => {
  assert.equal(videoFromLocation('/v/kCc8FmEb1nY', ''), 'kCc8FmEb1nY')
  assert.equal(videoFromLocation('/8kedu/v/-j8PzkZ70Lg/', ''), '-j8PzkZ70Lg')
})

test('anything else opens no video', () => {
  assert.equal(videoFromLocation('/', ''), null)
  assert.equal(videoFromLocation('/8kedu/', '?view=agent'), null)
  assert.equal(videoFromLocation('/v/short', ''), null)
})

test('an upload opens in-app by ?v= but never through a public share path', () => {
  assert.equal(videoFromLocation('/8kedu/', '?v=up-0123456789ab'), 'up-0123456789ab')
  assert.equal(videoFromLocation('/v/up-0123456789ab', ''), null)
})

test('appRoot strips only the share path', () => {
  assert.equal(appRoot('/8kedu/v/kCc8FmEb1nY'), '/8kedu/')
  assert.equal(appRoot('/v/kCc8FmEb1nY'), '/')
  assert.equal(appRoot('/8kedu/'), '/8kedu/')
})
