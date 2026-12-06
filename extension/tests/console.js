// @ts-check
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from '@playwright/test'

/**
 * @typedef {{ match: string, reason: string }} AllowRule
 * @typedef {'console.error' | 'pageerror' | 'requestfailed'} EntryKind
 * @typedef {{
 *   kind: EntryKind,
 *   text: string,
 *   stack: string | null,
 *   url: string,
 *   timestamp: string,
 * }} ConsoleEntry
 * @typedef {{ entries: ConsoleEntry[] }} Collector
 * @typedef {ConsoleEntry & { count: number }} CountedEntry
 * @typedef {{
 *   test: string,
 *   file: string,
 *   url: string,
 *   kind: EntryKind,
 *   text: string,
 *   stack: string | null,
 *   timestamp: string,
 *   count: number,
 * }} ArtifactEntry
 */

const DIR = path.dirname(fileURLToPath(import.meta.url))
const ARTIFACT = path.resolve(DIR, '../test-results/console-errors.json')
const ALLOWLIST_FILE = path.resolve(DIR, 'console-allowlist.json')

const BROAD = new Set(['', '.*', '.+', '^.*$', '^.+$', '^', '$', '^$'])

/** @returns {AllowRule[]} */
function loadAllowlist() {
  const entries = /** @type {AllowRule[]} */ (JSON.parse(fs.readFileSync(ALLOWLIST_FILE, 'utf8')))
  for (const entry of entries) {
    if (!entry.reason?.trim()) throw new Error(`allowlist entry has no reason: ${entry.match}`)
    const match = entry.match?.trim()
    if (!match || BROAD.has(match) || match.length < 8) {
      throw new Error(`allowlist match is too broad: ${JSON.stringify(entry.match)}`)
    }
  }
  return entries
}

const ALLOWLIST = loadAllowlist()

/** @type {Map<string, Collector[]>} */
const watchers = new Map()

/** @param {import('@playwright/test').TestInfo} testInfo */
const keyFor = (testInfo) => `${testInfo.file}::${testInfo.titlePath.join(' › ')}`

/** @param {string} value @param {number} max */
const trim = (value, max) =>
  (value.length > max ? `${value.slice(0, max)}…` : value)

/**
 * @param {import('@playwright/test').Page} page
 * @returns {Collector}
 */
export function watchConsole(page) {
  /** @type {import('@playwright/test').TestInfo | null} */
  const testInfo = (() => {
    try { return test.info() } catch { return null }
  })()
  /** @type {Collector} */
  const collector = { entries: [] }
  const key = testInfo ? keyFor(testInfo) : `unscoped::${Date.now()}`
  const bucket = watchers.get(key) ?? []
  bucket.push(collector)
  watchers.set(key, bucket)

  page.on('console', (message) => {
    if (message.type() !== 'error') return
    const location = message.location()
    collector.entries.push({
      kind: 'console.error',
      text: message.text(),
      stack: location.url
        ? `${location.url}:${location.lineNumber + 1}:${location.columnNumber + 1}`
        : null,
      url: page.url(),
      timestamp: new Date().toISOString(),
    })
  })
  page.on('pageerror', (error) => {
    collector.entries.push({
      kind: 'pageerror',
      text: error.message || String(error),
      stack: error.stack || null,
      url: page.url(),
      timestamp: new Date().toISOString(),
    })
  })
  page.on('requestfailed', (request) => {
    const failure = request.failure()
    collector.entries.push({
      kind: 'requestfailed',
      text: `${request.method()} ${request.url()} — ${failure?.errorText || 'failed'}`,
      stack: null,
      url: page.url(),
      timestamp: new Date().toISOString(),
    })
  })

  return collector
}

/** @param {ConsoleEntry} entry @param {AllowRule} rule */
const matches = (entry, rule) => {
  if (entry.text.includes(rule.match)) return true
  try { return new RegExp(rule.match).test(entry.text) } catch { return false }
}

/**
 * @param {ConsoleEntry[]} entries
 * @returns {CountedEntry[]}
 */
function distinct(entries) {
  /** @type {Map<string, CountedEntry>} */
  const seen = new Map()
  for (const entry of entries) {
    const id = `${entry.kind}\u0000${entry.text}`
    const existing = seen.get(id)
    if (existing) existing.count += 1
    else seen.set(id, { ...entry, count: 1 })
  }
  return [...seen.values()]
}

// Playwright may run each file in its own worker, so keep what earlier files already recorded.
/** @param {ArtifactEntry[]} entries */
function writeArtifact(entries) {
  /** @type {ArtifactEntry[]} */
  let previous = []
  try {
    previous = /** @type {ArtifactEntry[]} */ (JSON.parse(fs.readFileSync(ARTIFACT, 'utf8')))
  } catch { /* first failure */ }
  const seen = new Set(previous.map((entry) => `${entry.file}\u0000${entry.test}\u0000${entry.kind}\u0000${entry.text}`))
  const merged = previous.concat(
    entries.filter((entry) => !seen.has(`${entry.file}\u0000${entry.test}\u0000${entry.kind}\u0000${entry.text}`)),
  )
  fs.mkdirSync(path.dirname(ARTIFACT), { recursive: true })
  fs.writeFileSync(ARTIFACT, `${JSON.stringify(merged, null, 2)}\n`)
}

/** @param {import('@playwright/test').TestInfo} testInfo */
export function assertCleanConsole(testInfo) {
  const key = keyFor(testInfo)
  const collectors = watchers.get(key) || []
  const entries = collectors.flatMap((collector) => collector.entries)
  if (!entries.length) return

  /** @type {ConsoleEntry[]} */
  const failures = []
  for (const entry of entries) {
    const rule = ALLOWLIST.find((candidate) => matches(entry, candidate))
    if (rule) {
      console.log(`[console] allowlisted (${rule.reason}): ${entry.kind} ${trim(entry.text, 160)}`)
    } else {
      failures.push(entry)
    }
  }
  if (!failures.length) return

  const distinctFailures = distinct(failures)
  const fresh = distinctFailures.map((entry) => ({
    test: testInfo.titlePath.join(' › '),
    file: testInfo.file,
    url: entry.url,
    kind: entry.kind,
    text: entry.text,
    stack: entry.stack,
    timestamp: entry.timestamp,
    count: entry.count,
  }))
  writeArtifact(fresh)

  const lines = distinctFailures.map((entry) => {
    const where = entry.stack ? `\n      ${trim(entry.stack.split('\n')[0], 240)}` : ''
    return `  • [${entry.kind}] ${trim(entry.text, 400)}${entry.count > 1 ? ` (×${entry.count})` : ''}${where}`
  })
  throw new Error(
    `${distinctFailures.length} console error(s) in "${testInfo.title}":\n${lines.join('\n')}\n` +
    `  artifact: ${ARTIFACT}\n  triage: devtools/qa/TRIAGE.md`,
  )
}
