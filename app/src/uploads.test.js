// @ts-check
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dataUrl, isUpload, uploadProblem } from './uploads.js'

/**
 * @param {string} name
 * @param {number} size
 * @returns {import('./uploads.js').UploadFile}
 */
const file = (name, size) => ({ name, size })

/**
 * @param {import('./uploads.js').UploadFile | null | undefined} candidate
 * @returns {string}
 */
const problem = (candidate) => {
  const message = uploadProblem(candidate)
  assert.ok(message !== null)
  return message
}

test('only up-<12 hex> ids are uploads, never a YouTube id', () => {
  assert.equal(isUpload('up-0123456789ab'), true)
  assert.equal(isUpload('kCc8FmEb1nY'), false)
  assert.equal(isUpload('up-0123456789'), false)
})

test('uploads read their data through the API, YouTube videos statically', () => {
  assert.equal(dataUrl('/8kedu', 'up-0123456789ab', 'concepts.json'), '/8kedu/api/upload/up-0123456789ab/concepts.json')
  assert.equal(dataUrl('/8kedu', 'kCc8FmEb1nY', 'concepts.json'), '/8kedu/kCc8FmEb1nY/concepts.json')
})

test('a wrong file is caught before it uploads', () => {
  assert.equal(uploadProblem(file('talk.MP4', 10)), null)
  assert.equal(uploadProblem(file('talk.webm', 10)), null)
  assert.match(problem(file('talk.avi', 10)), /mp4/)
  assert.match(problem(file('talk.mov', 0)), /empty/)
  assert.match(problem(file('talk.mov', 600 * 1024 * 1024)), /500 MB/)
  assert.match(problem(null), /pick/)
})
