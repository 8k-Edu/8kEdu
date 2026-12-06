// @ts-check
import React, { useCallback, useEffect, useState } from 'react'
import { P } from './surface'
import { fallbackProviders, keyState, modelsFor } from './byok.js'

/** @typedef {import('./byok.js').Provider} Provider */
/** @typedef {import('./surface').Theme} Theme */

/**
 * @param {string|null|undefined} token
 * @returns {Record<string, string>}
 */
const authHeaders = (token) => (token ? { Authorization: `Bearer ${token}` } : {})

/**
 * @param {string|null|undefined} token
 * @returns {Promise<{ providers: Provider[], held: string[] }>}
 */
async function readKeys(token) {
  const r = await fetch(P + '/api/keys', { headers: authHeaders(token) })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return keyState(await r.json())
}

/**
 * @param {{
 *   T: Theme,
 *   token?: string|null,
 *   onChange?: (providerId: string) => void,
 * }} props
 */
export function ProviderPicker({ T, token, onChange }) {
  const [providers, setProviders] = useState(fallbackProviders)
  const [held, setHeld] = useState(/** @type {string[]} */ ([]))
  const [offline, setOffline] = useState(false)
  const [editing, setEditing] = useState('')
  const [keyValue, setKeyValue] = useState('')
  const [modelValue, setModelValue] = useState('')
  const [saving, setSaving] = useState(false)
  const [note, setNote] = useState('')
  const [modelsByProvider, setModelsByProvider] = useState(/** @type {Record<string, string[]>} */ ({}))

  const load = useCallback(async () => {
    try {
      const next = await readKeys(token)
      setProviders(next.providers)
      setHeld(next.held)
      setOffline(false)
    } catch {
      setProviders(fallbackProviders())
      setHeld([])
      setOffline(true)
    }
  }, [token])

  useEffect(() => { void load() }, [load])

  /**
   * @param {Provider} p
   * @returns {Promise<string[]|null>}
   */
  const loadModels = async (p) => {
    try {
      const r = await fetch(P + '/api/keys/models?provider=' + encodeURIComponent(p.id),
        { headers: authHeaders(token) })
      const out = /** @type {unknown} */ (await r.json())
      const listed = out && typeof out === 'object' && 'models' in out ? out.models : null
      const list = Array.isArray(listed) ? /** @type {string[]} */ (listed) : []
      if (list.length) setModelsByProvider(prev => ({ ...prev, [p.id]: list }))
      return list.length ? list : null
    } catch {
      return null
    }
  }

  /** @param {Provider} p */
  const edit = (p) => {
    setEditing(p.id)
    setKeyValue('')
    setModelValue(p.models.length ? modelsFor(p)[0] || '' : '')
    setNote('')
    void loadModels(p).then(list => {
      if (list?.length) setModelValue(value => value || list[0])
    })
  }

  const cancel = () => {
    setEditing('')
    setKeyValue('')
    setModelValue('')
  }

  /**
   * @param {Provider} p
   * @param {string} key
   * @param {string} model
   */
  const submit = async (p, key, model) => {
    setSaving(true)
    setNote('')
    try {
      const r = await fetch(P + '/api/keys', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders(token) },
        body: JSON.stringify({ provider: p.id, key, ...(model ? { model } : {}) }),
      })
      const out = /** @type {unknown} */ (await r.json().catch(() => ({})))
      const saved = out && typeof out === 'object' && 'ok' in out ? out.ok : false
      if (!saved) {
        const message = out && typeof out === 'object' && 'error' in out && typeof out.error === 'string'
          ? out.error
          : 'could not save that key'
        setNote(message)
        return
      }
      setNote(key ? `${p.label} saved for this session` : `${p.label} key cleared`)
      cancel()
      await load()
      onChange?.(p.id)
    } catch (error) {
      setNote(`could not save — ${error instanceof Error ? error.message : String(error)}`)
    } finally {
      setSaving(false)
    }
  }

  /** @type {import('react').CSSProperties} */
  const input = {
    background: T.quote, border: `1px solid ${T.line}`, borderRadius: 6, color: T.text,
    padding: '6px 8px', fontSize: 12.5, outline: 'none', width: '100%', boxSizing: 'border-box',
  }
  /** @type {import('react').CSSProperties} */
  const small = {
    border: `1px solid ${T.line}`, background: 'transparent', color: T.text, borderRadius: 6,
    padding: '3px 7px', fontSize: 11, fontWeight: 600, cursor: 'pointer',
  }
  /** @type {import('react').CSSProperties} */
  const tag = {
    fontSize: 9.5, letterSpacing: '.05em', textTransform: 'uppercase', color: T.faint,
    border: `1px solid ${T.line}`, borderRadius: 999, padding: '1px 5px', lineHeight: 1.4,
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {providers.map(p => {
        const isHeld = held.includes(p.id)
        const models = modelsByProvider[p.id] || modelsFor(p)
        return (
          <div key={p.id} data-provider={p.id} style={{
            border: `1px solid ${isHeld ? T.acc : T.line}`, borderRadius: 8, padding: '7px 8px',
            background: isHeld ? `${T.acc}12` : 'transparent',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12.5, fontWeight: 650, color: T.text }}>{p.label}</span>
              {p.vision && <span style={tag}>vision</span>}
              {isHeld && <span style={{ ...tag, color: T.acc, borderColor: T.acc }}>added</span>}
              {p.docs && (
                <a href={p.docs} target="_blank" rel="noopener noreferrer"
                  style={{ fontSize: 10.5, color: T.acc, textDecoration: 'none' }}>docs ↗</a>
              )}
              <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                <button type="button" onClick={() => edit(p)} data-key-add={p.id} style={small}>
                  {isHeld ? 'change' : 'add'}
                </button>
                {isHeld && (
                  <button type="button" onClick={() => submit(p, '', '')} disabled={saving}
                    data-key-clear={p.id} style={{ ...small, color: T.muted }}>clear</button>
                )}
              </span>
            </div>
            {editing === p.id && (
              <div style={{ marginTop: 7, display: 'flex', flexDirection: 'column', gap: 6 }}>
                {models.length ? (
                  <select value={modelValue} onChange={e => setModelValue(e.target.value)}
                    aria-label={`${p.label} model`} style={input}>
                    {models.map(m => <option key={m} value={m}>{m}</option>)}
                  </select>
                ) : (
                  <input value={modelValue} onChange={e => setModelValue(e.target.value)}
                    aria-label={`${p.label} model`} spellCheck={false}
                    placeholder={p.defaultModel ? `${p.defaultModel} (default)` : 'model (optional)'}
                    style={input} />
                )}
                <input value={keyValue} onChange={e => setKeyValue(e.target.value)}
                  type="password" autoComplete="off" spellCheck={false}
                  aria-label={`${p.label} key`}
                  placeholder={p.prefix ? `paste your key (${p.prefix}…)` : 'paste your key'}
                  style={input} />
                <div style={{ display: 'flex', gap: 6 }}>
                  <button type="button" disabled={saving || !keyValue.trim()}
                    onClick={() => {
                      const key = keyValue.trim()
                      setKeyValue('')
                      void submit(p, key, modelValue)
                    }}
                    style={{ ...small, flex: 1, background: T.acc, borderColor: T.acc, color: T.accText }}>
                    {saving ? 'saving…' : 'save'}
                  </button>
                  <button type="button" onClick={cancel} style={{ ...small, flex: 1 }}>cancel</button>
                </div>
              </div>
            )}
          </div>
        )
      })}
      {(note || offline) && (
        <div style={{ fontSize: 10.5, lineHeight: 1.45, color: note ? T.muted : '#d29922' }}>
          {note || 'Could not reach the key store — check that the 8kEdu server is running.'}
        </div>
      )}
    </div>
  )
}
