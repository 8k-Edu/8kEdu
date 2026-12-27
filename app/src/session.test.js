// @ts-check
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

/**
 * @param {Record<string, string>} entries
 * @returns {Storage}
 */
const memoryStorage = (entries) => {
  const map = new Map(Object.entries(entries))
  return {
    get length() { return map.size },
    key: (i) => [...map.keys()][i] ?? null,
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, String(v)) },
    removeItem: (k) => { map.delete(k) },
    clear: () => { map.clear() },
  }
}

describe('restoring identity', () => {
  /** @type {import('vite').ViteDevServer | undefined} */
  let vite
  /** @type {typeof import('./supa.js').restore} */
  let restore

  before(async () => {
    vite = await createServer({
      root: fileURLToPath(new URL('..', import.meta.url)),
      configFile: false,
      server: { middlewareMode: true },
      appType: 'custom',
      logLevel: 'silent',
    })
    ;({ restore } = await vite.ssrLoadModule('/src/supa.js'))
  })
  after(async () => { await vite?.close() })

  test('a visitor with no stored session skips the config request and keeps their local guest', async () => {
    /** @type {string[]} */
    const seen = []
    const originalFetch = globalThis.fetch
    const originalStorage = globalThis.localStorage
    globalThis.fetch = async (input) => {
      seen.push(String(input))
      return new Response('{}')
    }
    globalThis.localStorage = memoryStorage({ '8kedu-guest-id': 'guest-abc123' })
    try {
      const me = await restore()
      assert.deepEqual(seen, [])
      assert.equal(me?.mode, 'local')
      assert.equal(me?.uid, 'guest-abc123')
    } finally {
      globalThis.fetch = originalFetch
      globalThis.localStorage = originalStorage
    }
  })

  test('a stored supabase session still asks for the client config', async () => {
    /** @type {string[]} */
    const seen = []
    const originalFetch = globalThis.fetch
    const originalStorage = globalThis.localStorage
    globalThis.fetch = async (input) => {
      seen.push(String(input))
      return new Response('{}')
    }
    globalThis.localStorage = memoryStorage({ 'sb-test-auth-token': '{"access_token":"t"}' })
    try {
      const me = await restore()
      assert.deepEqual(seen, ['/pub/config'])
      assert.equal(me, null)
    } finally {
      globalThis.fetch = originalFetch
      globalThis.localStorage = originalStorage
    }
  })
})
