import { expect, test } from '@playwright/test'
import { startPanelServer } from './panel-server.js'

const MAX_CLICKS = 40
const SETTLE_MS = 100
const CLICK_MS = 2000
const PANEL_IFRAME = 'iframe[title="8kEdu panel"]'
const CONTROLS = 'button:visible:not([disabled]), input:visible, select:visible, summary:visible'

const ANSWER = { title: 'A crawled answer', answer: 'No widget, just text.' }

// Fixture mode would still reach YouTube for the make-a-widget frame, and the source buttons
// point at the local stack or the hosted site. These stubs keep the crawl on localhost.
const json = (route, body) =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

const stubService = (route) => {
  const { pathname } = new URL(route.request().url())
  if (pathname.endsWith('/api/info')) return json(route, { backend: 'crawler', model: 'crawler/model' })
  if (pathname.endsWith('/api/engines')) {
    return json(route, {
      engines: [
        { id: 'default', label: 'Server default', model: 'crawler/model', models: ['crawler/model'], available: true },
        { id: 'openrouter', label: 'OpenRouter', model: 'crawler/model', models: ['crawler/model'], metered: true, available: true },
      ],
    })
  }
  if (pathname.endsWith('/api/keys')) return json(route, { providers: [{ id: 'openai', label: 'OpenAI' }], held: [] })
  if (pathname.endsWith('.json')) return json(route, [])
  return json(route, {})
}

// A fresh load tears down the event stream and any in-flight local call; Chrome reports that
// as ERR_ABORTED. That is the crawl moving on, not a handler failing.
const ENVIRONMENTAL = [/net::ERR_ABORTED/]
const environmental = (text) => ENVIRONMENTAL.some((pattern) => pattern.test(text))

const collect = (frame) => frame.locator(CONTROLS).evaluateAll((elements) => {
  const cssPath = (el) => {
    if (el.id) return `#${CSS.escape(el.id)}`
    const parts = []
    for (let node = el; node && node !== document.body; node = node.parentElement) {
      const tag = node.tagName.toLowerCase()
      const siblings = node.parentElement
        ? Array.from(node.parentElement.children).filter((child) => child.tagName === node.tagName)
        : []
      const nth = siblings.length > 1 ? `:nth-of-type(${siblings.indexOf(node) + 1})` : ''
      parts.unshift(tag + nth)
    }
    return `body > ${parts.join(' > ')}`
  }
  return elements.map((el) => {
    const tag = el.tagName.toLowerCase()
    const text = (tag === 'input' ? el.value || el.type : el.textContent || '')
      .trim().replace(/\s+/g, ' ').slice(0, 48)
    const key = el.dataset.tab ? `tab:${el.dataset.tab}`
      : el.dataset.act ? `act:${el.dataset.act}`
        : el.dataset.open ? `open:${el.dataset.open}`
          : el.dataset.link ? `link:${text}`
            : el.dataset.source ? `source:${el.dataset.source}`
              : el.id ? `#${el.id}`
                : tag
    const kind = tag === 'select' ? 'select'
      : tag === 'input' && el.type === 'checkbox' ? 'checkbox'
        : tag === 'input' && el.type === 'url' ? 'url'
          : tag === 'input' ? 'text'
            : 'click'
    return {
      path: cssPath(el),
      label: `${key} “${text}”`,
      kind,
      moment: el.classList.contains('moment'),
    }
  })
})

async function loadPanel(page, origin) {
  await page.goto(`${origin}/`, { waitUntil: 'domcontentloaded', timeout: 5000 })
  await page.frameLocator(PANEL_IFRAME).locator('#tabs').waitFor({ timeout: 5000 })
  const frame = page.frames().find((candidate) => candidate.url().includes('/src/panel.html'))
  if (!frame) throw new Error('the panel iframe did not load')
  await frame.waitForFunction(() => {
    const status = document.querySelector('#status')
    const coverage = document.querySelector('#coverage')
    return status && !/checking/.test(status.textContent) && coverage && coverage.textContent !== '—'
  }, null, { timeout: 5000 })
  return frame
}

const showPane = (frame, name) => frame.evaluate((id) => {
  for (const pane of document.querySelectorAll('.pane')) pane.hidden = pane.id !== id
}, `pane-${name}`)

function watch(page) {
  const problems = []
  const onError = (error) => {
    const where = error.stack?.split('\n').find((line) => /https?:\/\//.test(line))
    problems.push({ kind: 'pageerror', text: `${error.message}${where ? ` (${where.trim()})` : ''}` })
  }
  const onConsole = (message) => {
    if (message.type() !== 'error' || environmental(message.text())) return
    const from = message.location().url
    problems.push({ kind: 'console', text: `${message.text()}${from ? ` (${from})` : ''}` })
  }
  const onFailed = (request) => {
    const text = `${request.failure()?.errorText || 'failed'} ${request.url()}`
    if (!environmental(text)) problems.push({ kind: 'request', text })
  }
  page.on('pageerror', onError)
  page.on('console', onConsole)
  page.on('requestfailed', onFailed)
  return {
    problems,
    stop() {
      page.off('pageerror', onError)
      page.off('console', onConsole)
      page.off('requestfailed', onFailed)
    },
  }
}

test.describe('panel crawler', () => {
  let panel

  test.beforeAll(async () => {
    panel = await startPanelServer()
  })

  test.afterAll(async () => {
    await panel?.stop()
  })

  test('every panel control responds without an error', async ({ page, context }) => {
    const started = Date.now()
    await page.addInitScript(() => {
      // Every click must start from the same defaults; the chrome stub keeps all prefs here.
      try { localStorage.clear() } catch { /* opaque about:blank */ }
    })
    await context.route('https://dev.perspectivity.co/**', stubService)
    await context.route('https://8kedu.com/**', stubService)
    await context.route('http://localhost:8756/**', stubService)
    await context.route('http://localhost:5173/**', stubService)
    await page.route('**/__frame*', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=', 'base64'),
      }))
    await page.route('**/api/frame-widget', (route) => json(route, ANSWER))

    let clicks = 0
    const skipped = []
    const seen = new Set()
    const targets = []

    const take = async (frame, state, { firstMoment = false } = {}) => {
      let found = await collect(frame)
      if (firstMoment) {
        const first = found.find((control) => control.moment)
        const repeated = found.filter((control) => control.moment && control !== first).length
        if (repeated) skipped.push(`${repeated} repeated moment rows (one representative clicked)`)
        found = found.filter((control) => !control.moment || control === first)
      }
      for (const control of found) {
        if (seen.has(control.path)) continue
        seen.add(control.path)
        targets.push({ ...control, state })
      }
    }

    let frame = await loadPanel(page, panel.origin)
    const anchors = await frame.locator('a[href]:visible').evaluateAll((links) =>
      links
        .filter((link) => link.target === '_blank' || /^https?:/i.test(link.href))
        .map((link) => ({ href: link.getAttribute('href'), text: (link.textContent || '').trim() || link.href })))
    for (const anchor of anchors) {
      expect(anchor.href, `external link ${anchor.text} must keep a real href`).toBeTruthy()
      skipped.push(`external link “${anchor.text}” (${anchor.href})`)
    }

    await take(frame, 'base')
    await showPane(frame, 'settings')
    await take(frame, 'settings')
    await frame.locator('#byoRow').evaluate((el) => { el.hidden = false })
    await take(frame, 'cloud')
    await frame.locator('#keyForm').evaluate((el) => { el.hidden = false })
    await take(frame, 'keyform')
    await frame.locator('#adv').evaluate((el) => { el.open = true })
    await take(frame, 'advanced')
    await frame.locator('#useLocal').evaluate((el) => { el.hidden = false })
    await take(frame, 'useLocal')
    await showPane(frame, 'moments')
    await take(frame, 'moments', { firstMoment: true })
    await showPane(frame, 'assistant')
    await take(frame, 'assistant')
    await showPane(frame, 'lecture')
    await frame.evaluate((spec) => chrome.storage.local.set({ spec }), ANSWER)
    await frame.locator('#rOpen').waitFor({ state: 'visible', timeout: 2000 })
    await take(frame, 'result')

    if (targets.length > MAX_CLICKS) {
      skipped.push(...targets.slice(MAX_CLICKS).map((control) => `${control.label} (over the ${MAX_CLICKS}-click cap)`))
    }
    const queue = targets.slice(0, MAX_CLICKS)

    const reveal = async (target) => {
      if (target.state === 'base') return
      if (target.state === 'moments') return showPane(frame, 'moments')
      if (target.state === 'assistant') return showPane(frame, 'assistant')
      if (target.state === 'result') {
        await showPane(frame, 'lecture')
        await frame.evaluate((spec) => chrome.storage.local.set({ spec }), ANSWER)
        await frame.locator('#rOpen').waitFor({ state: 'visible', timeout: 2000 })
        return
      }
      await showPane(frame, 'settings')
      if (target.state === 'cloud') {
        await frame.locator('#byoRow').evaluate((el) => { el.hidden = false })
      } else if (target.state === 'keyform') {
        // The key picker only fills once a source that owns it is chosen.
        clicks += 1
        await frame.locator('#sources button[data-source="cloud"]').click({ timeout: CLICK_MS })
        await frame.locator('#keyBtn').waitFor({ state: 'visible', timeout: 2000 })
        await frame.locator('#keyProvider option').first().waitFor({ state: 'attached', timeout: 2000 })
        await frame.locator('#keyForm').evaluate((el) => { el.hidden = false })
      } else if (target.state === 'advanced') {
        await frame.locator('#adv').evaluate((el) => { el.open = true })
      } else if (target.state === 'useLocal') {
        await frame.locator('#useLocal').evaluate((el) => { el.hidden = false })
      }
    }

    const interact = async (target) => {
      const control = frame.locator(target.path)
      if (target.kind === 'select') {
        const options = await control.locator('option').count()
        if (options > 1) {
          const selected = await control.evaluate((el) => el.selectedIndex)
          await control.selectOption({ index: selected === 0 ? 1 : 0 }, { timeout: CLICK_MS })
        } else {
          await control.click({ timeout: CLICK_MS })
        }
        return
      }
      if (target.kind === 'url') {
        // A change event only fires when the value moves; a trailing slash is trimmed by the app.
        const value = await control.inputValue()
        await control.fill(`${value}/`)
        await control.press('Tab')
        return
      }
      await control.click({ timeout: CLICK_MS })
    }

    const failures = []
    context.on('page', (opened) => {
      if (opened !== page) opened.close().catch(() => {})
    })

    for (const target of queue) {
      frame = await loadPanel(page, panel.origin)
      try {
        await reveal(target)
      } catch (error) {
        failures.push(`${target.label} → setup failed: ${error.message.split('\n')[0]}`)
        continue
      }
      const watcher = watch(page)
      clicks += 1
      try {
        await interact(target)
        await page.waitForTimeout(SETTLE_MS)
      } catch (error) {
        failures.push(`${target.label} → click failed: ${error.message.split('\n')[0]}`)
      } finally {
        watcher.stop()
      }
      for (const problem of watcher.problems) {
        failures.push(`${target.label} → ${problem.kind}: ${problem.text}`)
      }
    }

    test.info().annotations.push({
      type: 'crawl',
      description: `${queue.length} controls, ${clicks} clicks, ${Date.now() - started}ms`,
    })
    if (skipped.length) {
      test.info().annotations.push({ type: 'skipped', description: skipped.join(' | ') })
    }

    expect(clicks, 'the crawl must stay inside its click budget').toBeLessThanOrEqual(MAX_CLICKS)
    expect(failures, `panel crawl failures:\n${failures.join('\n')}`).toEqual([])
  })
})
