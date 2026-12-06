// @ts-check
// What this guards: "Continue with ChatGPT" starts a sign-in that hands a server the tokens
// for the learner's own ChatGPT plan, and serve.py only accepts that from a loopback origin.
// Getting this test wrong in the permissive direction shows a button that cannot work; getting
// it wrong in the other direction is worse — it would be the frontend half of asking a remote
// page to drive those credentials.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { isLocalOrigin } from './origin.js'

test('the machine this page is served from counts as local', () => {
  for (const host of ['localhost', '127.0.0.1', '[::1]', '::1']) {
    assert.equal(isLocalOrigin(host), true, host)
  }
})

test('anything else does not, however local it feels', () => {
  for (const host of [
    '8kedu.com', 'www.8kedu.com', 'dev.perspectivity.co',
    '192.168.1.182',          // the dev server's own LAN address — another machine's browser
    '100.101.65.128',         // a tailnet address, same story
    'localhost.evil.example', // a suffix attack on the plain-substring check this replaced
    'notlocalhost', '',
  ]) {
    assert.equal(isLocalOrigin(host), false, host)
  }
})
