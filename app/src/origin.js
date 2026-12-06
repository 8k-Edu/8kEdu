// @ts-check
// Is this page served from the learner's own machine?
//
// It decides whether "Continue with ChatGPT" runs or only explains itself, so it gates a
// credential flow and is worth being exact about. Loopback only: a LAN address like
// 192.168.1.5 or a tunnel host is someone else's machine as far as OpenAI's redirect is
// concerned (siwc.py registers http://127.0.0.1:1455/auth/callback), even though it feels
// local. Kept free of imports so it can be tested without a browser or a bundler.
/** @type {readonly string[]} */
export const LOOPBACK = ['localhost', '127.0.0.1', '[::1]', '::1']

/**
 * @param {string} [hostname]
 * @returns {boolean}
 */
export const isLocalOrigin = (hostname = location.hostname) => LOOPBACK.includes(hostname)
