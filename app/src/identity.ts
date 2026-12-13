// One answer to "who is signed in", shared by every surface that asks. A sign-in can start in
// the sidebar, in a page's own form, or in the local ChatGPT plan session — and it can finish
// after a component mounted — so the answer has to move when it changes instead of being read
// once. Reading it once is how the homepage kept showing a sign-in form to a signed-in learner.
import { useEffect, useState } from 'react'
import { isLocalOrigin } from './origin.js'
import { adoptChatGPTSession } from './siwc.js'
import { restore } from './supa.js'

type Identity = import('./api-types').Identity
// A ChatGPT plan session is cloud-shaped but has no Supabase user behind it.
type PlanIdentity = { token: string, handle: string, mode: 'cloud', client: null, email?: string, anonymous?: boolean }
export type Who = Identity | PlanIdentity

export const IDENTITY_EVENT = 'kedu:identity'

export const announceIdentity = (identity: Who | null | undefined) =>
  dispatchEvent(new CustomEvent(IDENTITY_EVENT, { detail: identity || null }))

async function currentIdentity(): Promise<Who | null> {
  const plan = isLocalOrigin() ? await adoptChatGPTSession().catch(() => null) : null
  return plan || await restore().catch(() => null)
}

/**
 * The signed-in identity, `undefined` while it is still being read.
 * `adopt` is for a form that just produced one: it updates every other surface too.
 */
export function useIdentity(): [Who | null | undefined, (next: Who | null) => void] {
  const [identity, setIdentity] = useState<Who | null | undefined>(undefined)
  useEffect(() => {
    let alive = true
    const read = () => {
      void currentIdentity().then(next => { if (alive) setIdentity(next) })
    }
    read()
    addEventListener(IDENTITY_EVENT, read)
    return () => { alive = false; removeEventListener(IDENTITY_EVENT, read) }
  }, [])
  const adopt = (next: Who | null) => { setIdentity(next); announceIdentity(next) }
  return [identity, adopt]
}
