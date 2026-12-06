// @ts-check
// The one sign-in dialog, shared by every surface.
//
// It used to live inside the sidebar's Account button, which meant the only way to offer a
// sign-in was to tell the learner where that button is — and the sidebar is hidden entirely on
// a narrow screen, so that sentence could point at nothing. Anything that needs an account now
// opens this directly.
import React, { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { SignIn } from './SignIn.jsx'
import { ProviderPicker } from './Byok.jsx'
import { go } from './surface.jsx'
import { LOCAL_APP, isLocalOrigin, startChatGPTSignIn } from './siwc.js'

/** @typedef {import('./api-types').Identity} Identity */
/** @typedef {import('./surface.jsx').Theme} Theme */

// A sign-in can start anywhere now, so the surfaces that cache who you are need to hear about
// it. Cheaper than threading a callback through every page that might open the dialog.
export const IDENTITY_EVENT = 'kedu:identity'
/** @param {Identity|null|undefined} identity */
export const announceIdentity = (identity) =>
  dispatchEvent(new CustomEvent(IDENTITY_EVENT, { detail: identity || null }))

// Spending a ChatGPT plan is only open to a server on the learner's own machine: its sign-in
// must return to 127.0.0.1, and that server keeps the tokens. On a local page this really runs;
// on the hosted site it can only point at the two places where it does.
/** @param {{ T: Theme, onClose: () => void }} props */
function ChatGPT({ T, onClose }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const local = isLocalOrigin()

  if (local) {
    return (
      <>
        <button onClick={async () => {
          setBusy(true); setNote('')
          try {
            const result = await startChatGPTSignIn()
            if ('error' in result) setNote(result.error)
          } finally { setBusy(false) }
        }} disabled={busy} style={outline(T, busy)}>
          {busy ? 'opening ChatGPT…' : 'Continue with ChatGPT'}
        </button>
        <div style={{ marginTop: 8, fontSize: 12, color: T.faint, lineHeight: 1.55 }}>
          Signs you in and connects your own ChatGPT plan in one step, then brings you back here.
          Needs the local 8kEdu server running.
        </div>
        {note && <div style={{ marginTop: 8, fontSize: 12, color: '#f85149', lineHeight: 1.5 }}>{note}</div>}
      </>
    )
  }
  return <Elsewhere T={T} onClose={onClose} />
}

// Deliberately does not probe localhost from here: an https page fetching a loopback address
// makes Chrome ask the learner for local-network permission, which is a worse first impression
// than simply naming the two places this works.
/** @param {{ T: Theme, onClose: () => void }} props */
function Elsewhere({ T, onClose }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(o => !o)} aria-expanded={open} style={outline(T, false)}>
        Continue with ChatGPT
      </button>
      {open && (
        <div style={{ marginTop: 10, fontSize: 12.5, color: T.sub, lineHeight: 1.65,
          background: T.panel, border: `1px solid ${T.line}`, borderRadius: 10, padding: 12 }}>
          ChatGPT sign-in spends <b>your own ChatGPT plan</b>, and OpenAI only allows that from a
          server running on your computer — its sign-in has to come back to an address only your
          machine can answer. Two places it works:
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 10 }}>
            <a href={LOCAL_APP} style={{ color: T.acc }}>Open 8kEdu on this machine →</a>
            <a href="?view=about" onClick={(e) => { e.preventDefault(); onClose(); go('view=about') }}
              style={{ color: T.acc }}>Get the Chrome extension →</a>
          </div>
          <div style={{ marginTop: 10, color: T.faint }}>
            On this site, sign in above (answers use 8kEdu credits), or add an OpenAI key below to
            bill your own OpenAI account.
          </div>
        </div>
      )}
    </>
  )
}

/**
 * @param {Theme} T
 * @param {boolean} busy
 */
const outline = (T, busy) => ({
  width: '100%', background: 'transparent', color: T.text, border: `1px solid ${T.line}`,
  borderRadius: 8, padding: '10px 12px', fontSize: 13.5, fontWeight: 650,
  cursor: busy ? 'wait' : 'pointer', opacity: busy ? .6 : 1,
})

// A centred dialog rather than a popover: the sidebar is too narrow to hold the form, and a
// popover anchored in it was clipped by the page beside it.
/**
 * @param {{
 *   T: Theme,
 *   onClose: () => void,
 *   onIdentity?: (identity: Identity|null) => void,
 *   reason?: string,
 * }} props
 */
export function SignInDialog({ T, onClose, onIdentity, reason }) {
  useEffect(() => {
    /** @param {KeyboardEvent} e */
    const esc = (e) => { if (e.key === 'Escape') onClose() }
    addEventListener('keydown', esc)
    return () => removeEventListener('keydown', esc)
  }, [onClose])
  /** @param {Identity|null} next */
  const settle = (next) => { announceIdentity(next); onIdentity?.(next) }
  return createPortal(
    <div onClick={onClose} role="presentation" style={{ position: 'fixed', inset: 0, zIndex: 1000,
      background: 'rgba(0,0,0,.55)', display: 'grid', placeItems: 'center', padding: 16 }}>
      <div onClick={e => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Sign in to 8kEdu"
        style={{ width: 'min(400px, 100%)', maxHeight: 'calc(100vh - 32px)', overflowY: 'auto', background: T.bg, border: `1px solid ${T.line}`, borderRadius: 16,
          padding: 22, boxShadow: '0 24px 60px rgba(0,0,0,.5)', color: T.text }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
          <span style={{ fontSize: 19, fontWeight: 800, letterSpacing: '-.02em' }}>Sign in to 8kEdu</span>
          <button onClick={onClose} aria-label="close" style={{ background: 'none', border: 'none',
            color: T.muted, fontSize: 20, cursor: 'pointer', lineHeight: 1 }}>×</button>
        </div>
        <div style={{ fontSize: 13, color: T.muted, lineHeight: 1.6, marginBottom: 16 }}>
          {/* Why the dialog opened, when something asked for it, so it does not read as an
              interruption the learner has to decode. */}
          {reason || 'Ask any lecture, save moments, and analyze your own videos.'}
          {' '}New accounts start with 20 free answers.
        </div>
        <SignIn T={T} onIdentity={settle} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, margin: '16px 0 12px', color: T.faint, fontSize: 11.5 }}>
          <span style={{ flex: 1, height: 1, background: T.line }} />or use your own plan<span style={{ flex: 1, height: 1, background: T.line }} />
        </div>
        <ChatGPT T={T} onClose={onClose} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, margin: '16px 0 8px', color: T.faint, fontSize: 11.5 }}>
          <span style={{ flex: 1, height: 1, background: T.line }} />or your own provider key<span style={{ flex: 1, height: 1, background: T.line }} />
        </div>
        <div style={{ fontSize: 11.5, color: T.faint, lineHeight: 1.5, marginBottom: 8 }}>
          OpenAI, Anthropic and others, billed to your own provider account.
        </div>
        <ProviderPicker T={T} />
      </div>
    </div>,
    document.body,
  )
}
