// The signed-in account menu. Signing out used to be the whole click on your own name; a menu
// keeps it reachable without making it the only thing that click can do. Portalled to the body
// and fixed-positioned: the sidebar scrolls (`overflowY: auto`) and is its own stacking context,
// so a panel anchored inside it was clipped and sat under the page.
import type { CSSProperties, FormEvent, RefObject } from 'react'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { MIN_PASSWORD, checkPassword } from './account.js'
import { updatePassword } from './supa.js'

type Theme = import('./surface').Theme

interface AccountMenuProps {
  T: Theme
  name: string
  left: number
  bottom: number
  canSetPassword: boolean
  onClose: () => void
  onSignOut: () => void
  returnFocus?: RefObject<HTMLButtonElement | null>
}

const row = (T: Theme): CSSProperties => ({ display: 'block', width: '100%', boxSizing: 'border-box', textAlign: 'left',
  background: 'transparent', border: 'none', color: T.sub, borderRadius: 8, padding: '7px 8px', fontSize: 12.5,
  cursor: 'pointer', whiteSpace: 'nowrap' })

const field = (T: Theme): CSSProperties => ({ width: '100%', boxSizing: 'border-box', background: T.quote,
  border: `1px solid ${T.line}`, borderRadius: 8, padding: '7px 9px', fontSize: 12.5, color: T.text, outline: 'none' })

export function AccountMenu({ T, name, left, bottom, canSetPassword, onClose, onSignOut, returnFocus }: AccountMenuProps) {
  const [editing, setEditing] = useState(false)
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [saving, setSaving] = useState(false)
  const [note, setNote] = useState<{ ok: boolean, text: string } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const firstInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [onClose])

  useEffect(() => {
    const previous = returnFocus?.current
    return () => { if (previous?.isConnected) previous.focus() }
  }, [returnFocus])

  useEffect(() => { box.current?.querySelector('button')?.focus() }, [])
  useEffect(() => {
    if (editing) firstInput.current?.focus()
    else box.current?.querySelector<HTMLButtonElement>('button')?.focus()
  }, [editing])

  const save = async (e: FormEvent) => {
    e.preventDefault()
    const problem = checkPassword(password, confirm)
    if (problem) { setNote({ ok: false, text: problem }); return }
    setSaving(true)
    setNote(null)
    try {
      const result = await updatePassword(password)
      if (result.error) { setNote({ ok: false, text: result.error }); return }
      setPassword('')
      setConfirm('')
      setEditing(false)
      setNote({ ok: true, text: 'password set — you can sign in with email and password' })
    } finally { setSaving(false) }
  }

  return createPortal(
    <>
      <div onClick={onClose} role="presentation" style={{ position: 'fixed', inset: 0, zIndex: 1000 }} />
      <div ref={box} role="menu" aria-label="account" onClick={e => e.stopPropagation()}
        style={{ position: 'fixed', left, bottom, zIndex: 1001, width: 240, background: T.panel,
          border: `1px solid ${T.line}`, borderRadius: 12, padding: 10, display: 'flex', flexDirection: 'column',
          gap: 6, boxShadow: '0 12px 34px #000a', color: T.text }}>
        <div title={name} style={{ fontSize: 12, color: T.muted, padding: '2px 8px', overflow: 'hidden',
          textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</div>
        {canSetPassword && (editing
          ? (
            <form onSubmit={save} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <input ref={firstInput} type="password" autoComplete="new-password" placeholder="new password" aria-label="new password"
                value={password} disabled={saving} onChange={e => setPassword(e.target.value)} style={field(T)} />
              <input type="password" autoComplete="new-password" placeholder="repeat password" aria-label="repeat password"
                value={confirm} disabled={saving} onChange={e => setConfirm(e.target.value)} style={field(T)} />
              <div style={{ fontSize: 11, color: T.faint, padding: '0 8px' }}>{MIN_PASSWORD}+ characters</div>
              <div style={{ display: 'flex', gap: 6 }}>
                <button type="submit" disabled={saving} style={{ ...row(T), flex: 1, color: T.acc, fontWeight: 700 }}>
                  {saving ? 'saving…' : 'save password'}
                </button>
                <button type="button" disabled={saving} onClick={() => { setEditing(false); setNote(null) }}
                  style={row(T)}>cancel</button>
              </div>
            </form>
          )
          : <button role="menuitem" onClick={() => setEditing(true)} style={row(T)}>Set or change password</button>)}
        {note && <div style={{ fontSize: 11.5, lineHeight: 1.5, padding: '0 8px', color: note.ok ? T.acc : '#f85149' }}>
          {note.text}
        </div>}
        <button role="menuitem" onClick={onSignOut}
          style={{ ...row(T), borderTop: `1px solid ${T.line}`, borderRadius: 0, paddingTop: 9, marginTop: 2 }}>
          Sign out
        </button>
      </div>
    </>,
    document.body,
  )
}
