// @ts-check
import React, { useState } from 'react'
import { signInEmail, signInGoogle, signInMagicLink } from './supa.js'

/** @typedef {import('./api-types').Identity} Identity */
/** @typedef {import('./surface.jsx').Theme} Theme */

/**
 * @param {Theme} T
 * @param {boolean} primary
 */
const btn = (T, primary) => ({
  background: primary ? T.acc : 'transparent', color: primary ? T.accText : T.acc,
  border: primary ? 'none' : `1px solid ${T.line}`, borderRadius: 8, padding: '9px 12px',
  fontSize: 13, fontWeight: primary ? 700 : 600, cursor: 'pointer',
})
/** @param {Theme} T */
const field = (T) => ({
  background: T.panel, color: T.text, border: `1px solid ${T.line}`, borderRadius: 8,
  padding: '9px 11px', fontSize: 13, minWidth: 0,
})

// Google or an emailed link (which also signs a new learner up), with a password fallback for
// accounts that have one. Google and the link both leave the page and come back to it, so the
// caller learns about those sign-ins from restore() on return, not from onIdentity.
/**
 * @param {{
 *   T: Theme,
 *   onIdentity?: (identity: Identity) => void,
 *   compact?: boolean,
 * }} props
 */
export function SignIn({ T, onIdentity, compact = false }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [withPassword, setWithPassword] = useState(false)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState(/** @type {{ error?: string, ok?: string }|null} */ (null))
  /** @param {() => Promise<void>} fn */
  const run = async (fn) => {
    setBusy(true); setNote(null)
    try { await fn() } finally { setBusy(false) }
  }
  const google = () => run(async () => {
    const r = await signInGoogle()
    if (r.error) setNote({ error: r.error })
  })
  const link = () => run(async () => {
    const r = await signInMagicLink(email.trim())
    setNote(r.error ? { error: r.error } : { ok: `Check ${email.trim()} for a sign-in link.` })
  })
  const byPassword = () => run(async () => {
    const r = await signInEmail(email.trim(), password)
    if ('identity' in r) {
      setPassword('')
      onIdentity?.(r.identity)
    } else {
      setNote({ error: r.error })
    }
  })
  const validEmail = /.+@.+\..+/.test(email.trim())
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxWidth: compact ? 340 : 420 }}>
      <button onClick={google} disabled={busy} style={{ ...btn(T, true), opacity: busy ? .5 : 1 }}>
        Continue with Google
      </button>
      <div style={{ display: 'flex', gap: 6 }}>
        <input value={email} onChange={e => setEmail(e.target.value)} type="email" placeholder="you@example.com"
          aria-label="email" onKeyDown={e => e.key === 'Enter' && validEmail && !withPassword && link()}
          style={{ ...field(T), flex: 1 }} />
        {!withPassword && (
          <button onClick={link} disabled={busy || !validEmail}
            style={{ ...btn(T, false), opacity: busy || !validEmail ? .5 : 1, whiteSpace: 'nowrap' }}>
            Email me a link
          </button>
        )}
      </div>
      {withPassword && (
        <div style={{ display: 'flex', gap: 6 }}>
          <input value={password} onChange={e => setPassword(e.target.value)} type="password" placeholder="password"
            aria-label="password" onKeyDown={e => e.key === 'Enter' && byPassword()} style={{ ...field(T), flex: 1 }} />
          <button onClick={byPassword} disabled={busy || !validEmail || !password}
            style={{ ...btn(T, false), opacity: busy || !validEmail || !password ? .5 : 1 }}>sign in</button>
        </div>
      )}
      <button onClick={() => setWithPassword(w => !w)}
        style={{ background: 'none', border: 'none', color: T.muted, fontSize: 11.5, cursor: 'pointer', textDecoration: 'underline', alignSelf: 'flex-start', padding: 0 }}>
        {withPassword ? 'email me a link instead' : 'I have a password'}
      </button>
      {note?.error && <div role="alert" style={{ fontSize: 12, color: '#f85149', lineHeight: 1.4 }}>{note.error}</div>}
      {note?.ok && <div role="status" style={{ fontSize: 12, color: T.acc, lineHeight: 1.4 }}>{note.ok}</div>}
    </div>
  )
}
