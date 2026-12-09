#!/usr/bin/env node
// Axe accessibility gate for the built app. Fails only on serious/critical WCAG 2.0/2.1 A/AA
// violations so the weekly run catches real blockers without failing on stylistic rules.
//
//   cd extension && node ../scripts/quality/axe.mjs [base-url]
//
// Reuses the Playwright install in extension/node_modules, like browser-smoke.mjs.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../extension/package.json', import.meta.url))
const { chromium } = require('@playwright/test')

const routes = JSON.parse(readFileSync(new URL('./routes.json', import.meta.url), 'utf8'))
const axePath = require.resolve('axe-core/axe.min.js')
const OUT = new URL('../../.quality-results/axe.json', import.meta.url)
const base = (process.argv[2] || process.env.QUALITY_BASE_URL || 'http://127.0.0.1:5180').replace(/\/$/, '')
const BLOCKING = new Set(['serious', 'critical'])

const browser = await chromium.launch()
const page = await browser.newPage()
const report = []

try {
  for (const route of routes) {
    const url = base + route.path
    await page.goto(url, { waitUntil: 'domcontentloaded' })
    await page.waitForFunction(
      (needle) => document.body.innerText.toLowerCase().includes(needle.toLowerCase()),
      route.ready,
      { timeout: 30_000 },
    )
    // Framer's entrance springs fade elements in; axe folds opacity into contrast, so let them settle.
    await page.waitForTimeout(1000)
    await page.addScriptTag({ path: axePath })
    const found = await page.evaluate(async () => {
      // The artifact river fades cards with CSS opacity; auditing it measures the animation
      // frame, not a readable state. It is decorative art added by gallery.tsx.
      const results = await window.axe.run(
        { exclude: [['[data-axe-skip]']] },
        {
          runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
          resultTypes: ['violations'],
        },
      )
      return results.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.length,
        targets: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
      }))
    })
    report.push({ page: route.name, url, violations: found })
  }
} finally {
  await browser.close()
}

mkdirSync(new URL('../../.quality-results/', import.meta.url), { recursive: true })
const blocking = report.flatMap(({ page, url, violations }) =>
  violations.filter((v) => BLOCKING.has(v.impact)).map((v) => ({ page, url, ...v })))
writeFileSync(OUT, JSON.stringify({ base, blocking, pages: report }, null, 2))

for (const { page, violations } of report) {
  const bad = violations.filter((v) => BLOCKING.has(v.impact))
  console.log(`axe: ${page} — ${violations.length} violation(s), ${bad.length} serious/critical`)
  for (const v of violations) {
    console.log(`  ${BLOCKING.has(v.impact) ? 'FAIL' : 'note'} [${v.impact}] ${v.id}: ${v.help} (${v.nodes} node(s))`)
    for (const target of v.targets) console.log(`        ${target}`)
  }
}

if (blocking.length) {
  console.error(`axe: FAIL — ${blocking.length} serious/critical violation(s), see .quality-results/axe.json`)
  process.exit(1)
}
console.log('axe: PASS — no serious/critical WCAG 2.0/2.1 A/AA violations')
