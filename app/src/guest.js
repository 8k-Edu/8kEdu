// @ts-check
// A local guest id is the fallback identity when Supabase anonymous sign-in is unavailable
// (see app/src/supa.js). It is persisted in localStorage and sent as the voter on /pub/vote, so
// it must be unguessable: Math.random is seeded per page and its sequence can be recovered from
// a handful of outputs, which would let one visitor vote as another.

const GUEST_PREFIX = 'guest-'
const ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'
const LENGTH = 6
// 252 = 7 * 36, the largest cut of a byte that divides evenly, so no digit is favoured.
const UNBIASED_BYTES = 256 - (256 % ALPHABET.length)

/** @returns {string} */
export function newGuestId() {
  let suffix = ''
  while (suffix.length < LENGTH) {
    for (const byte of crypto.getRandomValues(new Uint8Array(LENGTH))) {
      if (byte >= UNBIASED_BYTES) continue
      suffix += ALPHABET[byte % ALPHABET.length]
      if (suffix.length === LENGTH) break
    }
  }
  return GUEST_PREFIX + suffix
}
