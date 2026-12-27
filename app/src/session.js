// @ts-check
const AUTH_TOKEN = /^sb-.*-auth-token$/

/**
 * @param {Pick<Storage, 'length' | 'key'> | null | undefined} [storage]
 * @returns {boolean}
 */
export function hasStoredSupabaseSession(storage = globalThis.localStorage) {
  try {
    if (!storage) return false
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i)
      if (key && AUTH_TOKEN.test(key)) return true
    }
  } catch {}
  return false
}
