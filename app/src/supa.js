// Community identity for the remix network.
//
// Primary path: Supabase anonymous auth — one tap, no email, gives a real auth.uid()
// so votes are RLS-enforced (one per artifact+voter). Requires "Allow anonymous sign-ins"
// enabled in Supabase → Authentication → Sign In / Providers.
//
// Fallback: if anonymous sign-in is disabled (or config missing), mint a persisted local
// guest id so login + voting still work in the demo; votes go through the open /pub/vote
// endpoint keyed on that stable id. Flipping the toggle upgrades identity to cloud with no
// code change.
import { createClient } from '@supabase/supabase-js'

const P = import.meta.env.BASE_URL.replace(/\/$/, '')
const LS_GUEST = '8kedu-guest-id'
let _client
let _clientPromise

async function client() {
  if (_client !== undefined) return _client
  if (!_clientPromise) {
    _clientPromise = (async () => {
      try {
        const cfg = await fetch(P + '/pub/config').then((r) => r.json())
        _client = cfg?.url && cfg?.anon_key
          ? createClient(cfg.url, cfg.anon_key, { auth: { persistSession: true, autoRefreshToken: true } })
          : null
      } catch {
        _client = null
      }
      return _client
    })()
  }
  return _clientPromise
}

const cloud = (session, c) => ({
  uid: session.user.id,
  handle: 'guest-' + session.user.id.slice(0, 4),
  mode: 'cloud',
  client: c,
  token: session.access_token,
  email: session.user.email || '',
  // The server refuses guest sessions for anything that spends a paid model.
  anonymous: !!session.user.is_anonymous,
})

function localGuest() {
  let id = localStorage.getItem(LS_GUEST)
  if (!id) {
    id = 'guest-' + Math.random().toString(36).slice(2, 8)
    localStorage.setItem(LS_GUEST, id)
  }
  return { uid: id, handle: id, mode: 'local', client: null }
}

// Restore an existing identity WITHOUT logging in — so a fresh visitor sees a "Sign in" button.
export async function restore() {
  const c = await client()
  if (c) {
    const { data: { session } } = await c.auth.getSession()
    if (session?.user) return cloud(session, c)
  }
  const existing = localStorage.getItem(LS_GUEST)
  return existing ? { uid: existing, handle: existing, mode: 'local', client: null } : null
}

// Sign-up is open: Google, or an emailed sign-in link that creates the account on first use.
// An account is what analyzing your own video takes (serve.py refuses guest sessions there);
// what an account may do beyond that comes from the server's allowlists, never from sign-in.
// One sign-in for the whole product. Google because it works both locally and on the hosted
// dashboard — Sign in with ChatGPT cannot, since its redirect must be HTTP loopback, so that
// stays a compute credential under "your own" rather than a second way to have an account.
export async function signInGoogle(redirectTo) {
  const c = await client()
  if (!c) return { error: 'accounts are not configured on this server' }
  const { error } = await c.auth.signInWithOAuth({
    provider: 'google',
    options: { redirectTo: redirectTo || window.location.href },
  })
  // Supabase reports a disabled provider here rather than on the redirect, so say what to do.
  if (error) {
    return /provider/i.test(error.message)
      ? { error: 'Google sign-in is not enabled on this Supabase project (Authentication → Providers → Google)' }
      : { error: error.message }
  }
  return { pending: true }  // the browser is navigating to Google
}

export async function signInEmail(email, password) {
  const c = await client()
  if (!c) return { error: 'accounts are not configured on this server' }
  const { data, error } = await c.auth.signInWithPassword({ email, password })
  if (error) return { error: error.message }
  return { identity: cloud(data.session, c) }
}

// Signs in, or signs up on first use. Supabase emails a link back to `redirectTo`.
export async function signInMagicLink(email, redirectTo) {
  const c = await client()
  if (!c) return { error: 'accounts are not configured on this server' }
  const { error } = await c.auth.signInWithOtp({
    email,
    options: { emailRedirectTo: redirectTo || window.location.href, shouldCreateUser: true },
  })
  return error ? { error: error.message } : { sent: true }
}

export async function signInGuest() {
  const c = await client()
  if (c) {
    const { error } = await c.auth.signInAnonymously()
    if (!error) {
      const { data: { session } } = await c.auth.getSession()
      if (session?.user) return cloud(session, c)
    }
  }
  return localGuest()
}

export async function signOut() {
  const c = await client()
  if (c) { try { await c.auth.signOut() } catch { /* ignore */ } }
  localStorage.removeItem(LS_GUEST)
}
