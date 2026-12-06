// @ts-check
// Sign in with ChatGPT, in one place.
//
// It can only run against a server on the learner's own machine: OpenAI issues the client
// against a loopback redirect (siwc.py — http://127.0.0.1:1455/auth/callback), and the server
// that catches that redirect is the one that ends up holding the plan's tokens. A hosted
// 8kedu.com therefore cannot do this itself, and serve.py refuses /api/siwc/* from any remote
// origin on purpose: siwc_status hands back an account bearer token, which no page served to
// the public may ask for.
//
// So every surface asks the same two questions — "is this page local?" and "does the local
// server already hold a session?" — rather than each inventing its own answer.
import { P } from './surface.jsx'
// Re-exported so callers have one import for "can this page do ChatGPT sign-in"; it lives in
// its own module because that question is testable without a browser and this one is not.
export { isLocalOrigin } from './origin.js'

// surface.jsx is still unchecked, so its exported P is typed here rather than inferred.
/** @type {string} */
const base = P

/** @typedef {{ ok: true, url: string } | { ok: false, error: string }} StartResponse */
/** @typedef {{ pending: true }} StartPending */
/** @typedef {{ signed_in?: boolean, token?: string, email?: string }} SignInStatus */
/** @typedef {{ token: string, handle: string, mode: 'cloud', client: null }} ChatGPTAuth */

// Where a learner on the hosted site can run this instead. Both ports because Vite picks its
// own from the branch, and a packaged local server serves the app on 8756.
export const LOCAL_APP = 'http://localhost:5173'

/**
 * @returns {Promise<StartResponse | StartPending>}
 */
export async function startChatGPTSignIn() {
  /** @type {StartResponse} */
  const started = await fetch(base + '/api/siwc/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // The server sends the browser back here when it is done, so the learner lands on the
    // moment they left rather than on a dead callback tab.
    body: JSON.stringify({ return_to: window.location.href }),
  }).then(r => r.json()).catch(() => ({ ok: false, error: 'local 8kEdu server is not running' }))
  if (!started.ok) return started
  window.location.href = started.url
  return { pending: true }
}

// A session the server already holds — after the redirect back, or in another tab.
/**
 * @returns {Promise<ChatGPTAuth | null>}
 */
export async function adoptChatGPTSession() {
  /** @type {SignInStatus | null} */
  const state = await fetch(base + '/api/siwc/status').then(r => r.ok ? r.json() : null).catch(() => null)
  return state?.signed_in && state.token
    ? { token: state.token, handle: state.email || 'chatgpt', mode: 'cloud', client: null }
    : null
}

// The plan session lives in the local server, not in Supabase, so signing out of the account
// alone would leave it connected with nothing on screen saying so.
/**
 * @returns {Promise<void>}
 */
export async function signOutChatGPT() {
  await fetch(base + '/api/siwc/signout', { method: 'POST' }).catch(() => {})
}
