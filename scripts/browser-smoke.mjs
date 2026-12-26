#!/usr/bin/env node
// @ts-check
// Headless smoke for a running 8kEdu: load the app shell, open a share-hash widget, and fail
// on uncaught exceptions or same-origin console errors. Used by deploy.yml (candidate build
// and production) and browser-uptime.yml.
//
//   cd extension && node ../scripts/browser-smoke.mjs http://localhost:5174/
//
// Playwright lives in extension/node_modules; this resolves it from there so the repo keeps
// one copy of the browser tooling.
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../extension/package.json', import.meta.url))
const { chromium } = require('@playwright/test')

const FIXTURE = new URL('./fixtures/browser-smoke-widget.json', import.meta.url)
const VIDEO_ID = 'kCc8FmEb1nY'
const TIMEOUT = 45_000

// YouTube's iframe and ad/blocker traffic are outside this app; a smoke that failed on them
// would be red for reasons nobody can fix here.
const IGNORED = [
  /youtube\.com|youtu\.be|ytimg\.com|googlevideo\.com|google\.com|gstatic\.com|googleapis\.com|doubleclick\.net|googleadservices\.com|googletagmanager\.com/i,
  /ERR_BLOCKED_BY_CLIENT|ERR_BLOCKED_BY_RESPONSE|ERR_ABORTED/i,
]

const targetArg = process.argv[2]
if (!targetArg) {
  console.error('usage: node scripts/browser-smoke.mjs <base-url>')
  process.exit(2)
}

let base
try {
  base = new URL(targetArg)
} catch {
  console.error(`browser-smoke: not a URL: ${targetArg}`)
  process.exit(2)
}
if (!base.pathname.endsWith('/')) base.pathname += '/'
base.search = ''
base.hash = ''

const spec = JSON.parse(readFileSync(FIXTURE, 'utf8'))
const shellUrl = new URL(base.href)
shellUrl.searchParams.set('v', VIDEO_ID)
const shareUrl = new URL(shellUrl.href)
shareUrl.hash = `s=${Buffer.from(JSON.stringify(spec)).toString('base64')}`

/** @param {string} text @param {string} url */
const ignored = (text, url) => {
  if (IGNORED.some((re) => re.test(text))) return true
  if (!url) return false
  try {
    return new URL(url).origin !== base.origin
  } catch {
    return false
  }
}

/** @type {{ kind: string, text: string, url: string }[]} */
const errors = []
let browser
try {
  browser = await chromium.launch()
} catch (error) {
  console.error(`browser-smoke: FAIL — could not launch Chromium: ${error instanceof Error ? error.message : error}`)
  process.exit(1)
}
let failure = null

try {
  const page = await browser.newPage()
  page.setDefaultTimeout(TIMEOUT)
  page.setDefaultNavigationTimeout(TIMEOUT)

  page.on('pageerror', (error) => {
    errors.push({ kind: 'pageerror', text: error.message || String(error), url: page.url() })
  })
  page.on('console', (message) => {
    if (message.type() !== 'error') return
    const text = message.text()
    const url = message.location().url
    if (ignored(text, url)) return
    errors.push({ kind: 'console.error', text, url })
  })

  console.log(`browser-smoke: shell ${shellUrl.href}`)
  const shell = await page.goto(shellUrl.href, { waitUntil: 'domcontentloaded' })
  if (!shell) throw new Error('shell navigation returned no response')
  if (shell.status() >= 400) throw new Error(`shell answered HTTP ${shell.status()}`)
  await page.waitForFunction(() => (document.querySelector('#root')?.textContent ?? '').trim().length > 20)
  await page.getByText('8kEdu', { exact: false }).first().waitFor()

  console.log(`browser-smoke: share hash ${shareUrl.href}`)
  let shared = await page.goto(shareUrl.href, { waitUntil: 'domcontentloaded' })
  if (!shared) {
    // A hash-only change is same-document; reload so the app reads the spec on mount.
    shared = await page.reload({ waitUntil: 'domcontentloaded' })
  }
  if (!shared) throw new Error('share navigation returned no response')
  if (shared.status() >= 400) throw new Error(`share page answered HTTP ${shared.status()}`)
  await page.waitForFunction(() => (document.querySelector('#root')?.textContent ?? '').trim().length > 20)
  await page.getByText(new RegExp(`live widget\\s*·\\s*${spec.widget}`, 'i')).first().waitFor()
  await page.getByText(spec.title, { exact: true }).first().waitFor()
  await page.locator('input[type="number"], input[data-number]').first().waitFor()

  // Let late effects and the YouTube iframe settle so their errors are counted.
  await page.waitForTimeout(1000)
} catch (error) {
  failure = error instanceof Error ? error : new Error(String(error))
} finally {
  await browser.close()
}

const seen = new Set()
const unique = errors.filter(({ kind, text }) => {
  const key = `${kind}\u0000${text}`
  if (seen.has(key)) return false
  seen.add(key)
  return true
})

if (unique.length) {
  console.error(`browser-smoke: ${unique.length} page error(s):`)
  for (const { kind, text, url } of unique) {
    console.error(`  [${kind}] ${text}${url ? ` (${url})` : ''}`)
  }
}

if (failure || unique.length) {
  console.error(`browser-smoke: FAIL — ${failure ? failure.message : 'page reported errors'}`)
  process.exit(1)
}

console.log(`browser-smoke: PASS — shell, share-hash ${spec.widget} widget "${spec.title}", no page errors`)
