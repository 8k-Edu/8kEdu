// @ts-check
import { expect, test } from '@playwright/test'
import { assertCleanConsole } from './console.js'
import { launch, newPage, storedSpec, stubApi } from './harness.js'

/** @typedef {import('@playwright/test').BrowserContext} BrowserContext */
/** @typedef {import('@playwright/test').Locator} Locator */
/** @typedef {import('@playwright/test').Page} Page */
/** @typedef {import('@playwright/test').Worker} Worker */
/** @typedef {import('./harness.js').ReceivedCall} ReceivedCall */
/** @typedef {import('./harness.js').StubServer} StubServer */

/** @param {unknown} value @returns {string} */
const text = (value) => {
  if (typeof value !== 'string') throw new Error(`expected text, got ${typeof value}`)
  return value
}

/** @param {unknown} value @returns {number} */
const number = (value) => {
  if (typeof value !== 'number') throw new Error(`expected a number, got ${typeof value}`)
  return value
}

/** @param {ReceivedCall | undefined} call @returns {ReceivedCall} */
const request = (call) => {
  if (!call) throw new Error('expected a request')
  return call
}

/** @param {Locator} locator */
const boxOf = async (locator) => {
  const box = await locator.boundingBox()
  if (!box) throw new Error('element has no box')
  return box
}

const WATCH = 'https://www.youtube.com/watch?v=kCc8FmEb1nY'

/** @type {StubServer} */
let api
/** @type {BrowserContext} */
let context
/** @type {Worker} */
let worker
/** @type {Page} */
let page

test.beforeEach(async () => {
  api = await stubApi({ status: { enabled: false, signed_in: false } })
  ;({ context, worker } = await launch(api.origin))
  page = await newPage(context)
  await page.goto(WATCH)
  await page.waitForFunction(() => (document.querySelector('video')?.videoWidth ?? 0) > 0)
})

test.afterEach(async ({}, testInfo) => {
  assertCleanConsole(testInfo)
  await context?.close()
  api?.close()
})

test('the bar mounts under the player', async () => {
  await expect(page.locator('#kedu-bar')).toBeVisible()
  // In the title's own flow, not inside the absolutely-positioned player container.
  await expect(page.locator('#below > #kedu-bar')).toHaveCount(1)
  await expect(page.locator('#kedu-make')).toHaveText('make a widget')
  await expect(page.locator('#kedu-point')).toBeVisible()
})

test('make a widget sends the captured frame and keeps the spec', async () => {
  const playing = await page.evaluate(() => {
    const video = document.querySelector('video')
    if (!video) throw new Error('no video')
    return video.currentTime
  })
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const call = request(api.received.find((r) => r.path === '/api/frame-widget'))
  expect(call.body?.video).toBe('kCc8FmEb1nY')
  expect(number(call.body?.time)).toBeGreaterThanOrEqual(playing)
  expect(text(call.body?.image).startsWith('data:image/jpeg;base64,')).toBe(true)
  expect(text(call.body?.image).length).toBeGreaterThan(2000)

  const { spec, video } = await storedSpec(worker)
  expect(spec?.widget).toBe('matrix_mul')
  expect(video).toBe('kCc8FmEb1nY')
})

test('the panel is shown the exact frame that was attached', async () => {
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const { stage, capture, captureRegion } =
    await worker.evaluate(() => chrome.storage.local.get(['stage', 'capture', 'captureRegion']))
  expect(stage).toBe('reading')
  expect(text(capture).startsWith('data:image/jpeg;base64,')).toBe(true)
  expect(text(capture).length).toBeGreaterThan(500)
  expect(captureRegion).toBe(false)
})

test('a drawn region is previewed cropped, not as the whole frame', async () => {
  await page.click('#kedu-point')
  const box = await boxOf(page.locator('#kedu-drag'))
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 6 })
  await page.mouse.up()
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  const { capture, captureRegion } =
    await worker.evaluate(() => chrome.storage.local.get(['capture', 'captureRegion']))
  expect(captureRegion).toBe(true)
  const size = await page.evaluate((src) => new Promise((resolve) => {
    const i = new Image()
    i.onload = () => resolve({ w: i.naturalWidth, h: i.naturalHeight })
    i.src = src
  }), text(capture))
  const video = await page.evaluate(() => {
    const v = document.querySelector('video')
    if (!v) throw new Error('no video')
    return { w: v.videoWidth, h: v.videoHeight }
  })
  expect(size.w).toBeLessThan(video.w)
})

test('only the transcript around the captured moment is sent as context', async () => {
  await page.click('#kedu-make')
  await expect(page.locator('#kedu-status')).toContainText('is ready')

  expect(api.received.some((r) => r.path === '/api/transcript' && r.method === 'GET')).toBe(true)
  const call = request(api.received.find((r) => r.path === '/api/frame-widget'))
  expect(call.body?.text).toContain('language model head')
  expect(call.body?.text).not.toContain('far away')
})

test('pointing at the screen sends a normalized region', async () => {
  await page.click('#kedu-point')
  await expect(page.locator('#kedu-drag')).toBeVisible()

  const box = await boxOf(page.locator('#kedu-drag'))
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.7, { steps: 8 })
  await page.mouse.up()

  await expect(page.locator('#kedu-status')).toContainText('is ready')
  const call = request(api.received.find((r) => r.path === '/api/frame-widget'))
  expect(number(call.body?.x)).toBeCloseTo(0.2, 1)
  expect(number(call.body?.y)).toBeCloseTo(0.2, 1)
  expect(number(call.body?.w)).toBeCloseTo(0.4, 1)
  expect(number(call.body?.h)).toBeCloseTo(0.5, 1)
})

test('an ad blocks capture instead of sending the advert as a lecture frame', async () => {
  await page.evaluate(() =>
    /** @type {Window & { __showAd: () => void }} */ (/** @type {unknown} */ (window)).__showAd())
  await page.click('#kedu-make')

  await expect(page.locator('#kedu-status')).toContainText('an ad is playing')
  expect(api.received.some((r) => r.path === '/api/frame-widget')).toBe(false)
})

test('a tiny drag is rejected rather than sent as a region', async () => {
  await page.click('#kedu-point')
  const box = await boxOf(page.locator('#kedu-drag'))
  await page.mouse.move(box.x + 20, box.y + 20)
  await page.mouse.down()
  await page.mouse.move(box.x + 24, box.y + 24, { steps: 2 })
  await page.mouse.up()

  await expect(page.locator('#kedu-status')).toContainText('too small')
  expect(api.received.some((r) => r.path === '/api/frame-widget')).toBe(false)
})

/** @param {BrowserContext} ctx @param {Worker} w */
const openPopup = async (ctx, w) => {
  const popup = await newPage(ctx)
  await popup.goto(`chrome-extension://${w.url().split('/')[2]}/src/popup.html`)
  return popup
}

/** @param {BrowserContext} ctx @param {Worker} w */
const openPanel = async (ctx, w) => {
  const panel = await newPage(ctx)
  await panel.goto(`chrome-extension://${w.url().split('/')[2]}/src/panel.html`)
  await panel.waitForTimeout(600)
  return panel
}

/** @param {Page} popup */
const openProviders = async (popup) => {
  await popup.click('#providerTrigger')
  await expect(popup.locator('#providerPanel')).toBeVisible()
}

/** @param {Page} popup @param {string} id */
const pickProvider = async (popup, id) => {
  await openProviders(popup)
  await popup.click(`#providerList [data-provider="${id}"]`)
}

test('the popup reports the backend it can reach', async () => {
  const popup = await openPopup(context, worker)

  await expect(popup.locator('#status')).toContainText('stub')
  await expect(popup.locator('#sources button.on')).toHaveText('local')
})

// "Open dashboard" linked to whatever address was last stored, which is a dead port the moment
// the dev server stops or the branch changes — and the popup froze it into an href when it
// painted, so even a correct address went stale while the popup sat open. Every surface asks the
// worker at click time now, and when nothing is serving locally the answer is the hosted site.
// Whether this machine happens to be running a dev server is not the suite's business, so the
// expected answer is computed the same way the worker computes it rather than hardcoded.
/** @param {string} url */
const serving = (url) =>
  fetch(url + '/', { method: 'HEAD' }).then((r) => r.ok, () => false)
/** @param {string} stub */
const liveDashboard = async (stub) => {
  for (const port of ['http://localhost:5173', 'http://localhost:5174']) {
    if (await serving(port)) return port
  }
  return stub  // launch() seeds the stub origin as ownApp, and it answers its own root
}

test('the dashboard link follows whichever server is actually serving', async () => {
  expect(await worker.evaluate(() => appAddress('local')))
    .toBe(await liveDashboard(api.origin))

  expect(await worker.evaluate(() => appAddress('kedu'))).toBe('https://8kedu.com')

  await worker.evaluate(() => chrome.storage.local.set(
    { ownApp: 'https://old.example/app' }))
  expect(await worker.evaluate(() => appAddress('local')))
    .toBe(await liveDashboard('https://8kedu.com'))
})

// The popup's footer link is an <a>, so its own navigation has to be cancelled or the popup
// follows the href instead of opening the resolved address in a tab.
test('the footer link opens the dashboard in a tab, not in the popup', async () => {
  const popup = await openPopup(context, worker)
  const opened = context.waitForEvent('page')

  await popup.click('#dash')

  const tab = await opened
  expect(tab.url()).toBe(`${await liveDashboard(api.origin)}/?view=explore`)
})

// One choice with three answers, each owning its own sign-in. The pane that is not chosen must
// be gone, not merely styled away, or its controls read as a second place to sign in.
test('each source shows only its own pane', async () => {
  const popup = await openPopup(context, worker)

  await expect(popup.locator('#pane-local')).toBeVisible()
  await expect(popup.locator('#pane-cloud')).toBeHidden()
  await expect(popup.locator('#pane-kedu')).toBeHidden()

  await popup.click('#sources button[data-source="cloud"]')
  await expect(popup.locator('#pane-cloud')).toBeVisible()
  await expect(popup.locator('#pane-local')).toBeHidden()

  await popup.click('#sources button[data-source="kedu"]')
  await expect(popup.locator('#pane-kedu')).toBeVisible()
  await expect(popup.locator('#pane-cloud')).toBeHidden()
})

test('the engine list is filtered to the chosen source', async () => {
  const popup = await openPopup(context, worker)

  const ids = async () => popup.locator('#engine option')
    .evaluateAll((o) => o.map((x) => (x instanceof HTMLOptionElement ? x.value : '')))
  // Ollama is listed but disabled when it is not running, so the learner can see it exists.
  await expect.poll(ids).toEqual(['default', 'lmstudio', 'ollama'])
  await expect(popup.locator('#engine option[value="ollama"]')).toBeDisabled()

  await popup.click('#sources button[data-source="cloud"]')
  await expect.poll(ids).toEqual(['byok:openai'])

  // The 8kEdu source deliberately points at the real remote, which the stub is not, so what
  // matters here is that none of the local server's engines survive the switch.
  await popup.click('#sources button[data-source="kedu"]')
  await expect.poll(async () => (await ids()).some((id) => id.startsWith('byok:')))
    .toBe(false)
})

// Switching sources must not leave another source's engine in the flat keys background.js reads,
// or a request meant for the 8kEdu server would carry a byok engine, which only the local server has.
test('switching sources never leaves another source engine staged', async () => {
  const popup = await openPopup(context, worker)
  const staged = () => popup.evaluate(() => chrome.storage.local.get(['engine', 'source']))

  await popup.click('#sources button[data-source="cloud"]')
  await expect.poll(async () => (await staged()).engine).toBe('byok:openai')

  await popup.click('#sources button[data-source="kedu"]')
  await expect.poll(async () => (await staged()).engine).not.toBe('byok:openai')
  expect((await staged()).source).toBe('kedu')
})

test('a local source with nothing running says what to start', async () => {
  const bare = await stubApi({ engines: { engines: [] } })
  const { context: ctx, worker: w } = await launch(bare.origin)
  try {
    const popup = await openPopup(ctx, w)

    await expect(popup.locator('#engineNote')).toContainText('LM Studio or Ollama')
  } finally {
    await ctx.close()
    bare.close()
  }
})

test('an older server without providers still offers the fixed list', async () => {
  const old = await stubApi({ keys: { held: [] } })
  const { context: ctx, worker: w } = await launch(old.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await openProviders(popup)

    await expect(popup.locator('#providerList [data-provider="openai"]')).toBeVisible()
    await expect(popup.locator('#providerList [data-provider="openrouter"]')).toBeVisible()
    await expect(popup.locator('#providerList [data-provider="opencode"]'))
      .toContainText('OpenCode Console')
    // The gate explanation may name the plan; the engine list must not offer it.
    await expect(popup.locator('#engine')).not.toContainText('ChatGPT plan')
  } finally {
    await ctx.close()
    old.close()
  }
})

test('the offline fallback can choose OpenCode without the server', async () => {
  const old = await stubApi({ keys: { held: [] } })
  const { context: ctx, worker: w } = await launch(old.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await pickProvider(popup, 'opencode')

    await expect(popup.locator('#providerTriggerLabel')).toHaveText('OpenCode Console')
    await expect(popup.locator('#byoModel')).toHaveValue('deepseek-v4.1-flash')
    await expect(popup.locator('#byoKey')).toBeVisible()
  } finally {
    await ctx.close()
    old.close()
  }
})

test('the selected provider replaces the static model list with discovered models', async () => {
  const live = await stubApi({
    keys: {
      held: [],
      providers: [{
        id: 'opencode', label: 'OpenCode Console', vision: true,
        docs: 'https://opencode.ai/console', default_model: 'deepseek-v4.1-flash',
        models: [], held: false,
      }],
    },
    models: {
      opencode: {
        ok: true, provider: 'opencode', discovered: true,
        models: ['deepseek-v4.1-flash', 'qwen3.8-flash', 'claude-haiku-4-5'],
      },
    },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await pickProvider(popup, 'opencode')

    const models = () => popup.locator('#byoModel option')
      .evaluateAll((options) => options.map((option) => (
        option instanceof HTMLOptionElement ? option.value : '')))
    await expect.poll(models).toEqual([
      'deepseek-v4.1-flash', 'qwen3.8-flash', 'claude-haiku-4-5',
    ])
    await expect(popup.locator('#byoModel')).toHaveValue('deepseek-v4.1-flash')

    const calls = live.received.filter((r) => r.path === '/api/keys/models')
    const last = request(calls.at(-1))
    expect(last.search).toBe('?provider=opencode')
    expect(last.search).not.toContain('key')

    await popup.fill('#byoKey', 'sk-test-not-real')
    await popup.click('#byoSave')
    await expect.poll(
      () => live.received.filter((r) => r.path === '/api/keys/models').length,
      { timeout: 10_000 }).toBeGreaterThan(calls.length)
  } finally {
    await ctx.close()
    live.close()
  }
})

test('the provider picker filters by label and id, case-insensitively', async () => {
  const old = await stubApi({ keys: { held: [] } })
  const { context: ctx, worker: w } = await launch(old.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await openProviders(popup)

    const options = popup.locator('#providerList [data-provider]')
    await expect(options).toHaveCount(5)

    await popup.fill('#providerSearch', 'OPENCODE')
    await expect(options).toHaveCount(1)
    await expect(options.first()).toHaveAttribute('data-provider', 'opencode')

    await popup.fill('#providerSearch', 'zzz')
    await expect(options).toHaveCount(0)
    await expect(popup.locator('#providerEmpty')).toBeVisible()
  } finally {
    await ctx.close()
    old.close()
  }
})

test('the provider picker works from the keyboard', async () => {
  const old = await stubApi({ keys: { held: [] } })
  const { context: ctx, worker: w } = await launch(old.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')

    await openProviders(popup)
    await expect(popup.locator('#providerSearch')).toBeFocused()
    await popup.keyboard.press('ArrowDown')
    await popup.keyboard.press('Enter')

    await expect(popup.locator('#providerTriggerLabel')).toHaveText('Anthropic')
    await expect(popup.locator('#byoKey')).toBeVisible()

    await openProviders(popup)
    await popup.keyboard.press('Escape')
    await expect(popup.locator('#providerPanel')).toBeHidden()
    await expect(popup.locator('#providerTrigger')).toBeFocused()
  } finally {
    await ctx.close()
    old.close()
  }
})

test('clicking outside closes the provider picker', async () => {
  const old = await stubApi({ keys: { held: [] } })
  const { context: ctx, worker: w } = await launch(old.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await openProviders(popup)

    await popup.click('header .brand')
    await expect(popup.locator('#providerPanel')).toBeHidden()
  } finally {
    await ctx.close()
    old.close()
  }
})

test('a held key reads as added, with clear as the action', async () => {
  const live = await stubApi({
    keys: {
      held: ['openai'],
      providers: [{ id: 'openai', label: 'OpenAI', vision: true, docs: 'https://platform.openai.com/api-keys', held: true }],
    },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await openProviders(popup)

    await expect(popup.locator('#providerList [data-provider="openai"] .byoTag.on')).toHaveText('added')
    await popup.click('#providerList [data-provider="openai"]')
    await expect(popup.locator('#providerTriggerLabel')).toHaveText('OpenAI')
    await expect(popup.locator('[data-key-clear="openai"]')).toBeVisible()
    await expect(popup.locator('[data-key-add="openai"]')).toHaveText('change')

    await popup.locator('[data-key-clear="openai"]').click()
    const cleared = () => live.received.find((r) => r.path === '/api/keys' && r.method === 'POST')?.body
    await expect.poll(cleared, { timeout: 10_000 })
      .toEqual({ provider: 'openai', key: '' })
  } finally {
    await ctx.close()
    live.close()
  }
})

test('a saved key is never echoed back into the field', async () => {
  const popup = await openPopup(context, worker)
  await popup.click('#sources button[data-source="cloud"]')
  await pickProvider(popup, 'openai')
  await popup.fill('#byoKey', 'sk-live-should-not-persist')
  await popup.click('#byoSave')

  // The field clears before the POST reaches the stub on a slow runner, so wait for the request.
  const saved = () => api.received.find((r) => r.path === '/api/keys' && r.method === 'POST')?.body
  await expect.poll(() => saved()?.key, { timeout: 10_000 }).toBe('sk-live-should-not-persist')
  await expect(popup.locator('#keyNote')).toHaveText('saved')
  await expect(popup.locator('#byoKey')).toHaveCount(0)
  await expect(popup.locator('body')).not.toContainText('sk-live-should-not-persist')
})

// The dashboard and the extension must tell one story about who you are. app/src/supa.js has two
// identities — a real Supabase session, and a local guest used when anonymous sign-in is off —
// and reading only the first is what makes the popup say "not signed in" next to a signed-in tab.
/** @param {BrowserContext} ctx @param {() => void} seed */
const onDashboard = async (ctx, seed) => {
  await ctx.route('http://localhost:5174/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>8kEdu</title><p>dash' }))
  const page = await newPage(ctx)
  await page.addInitScript(seed)
  await page.goto('http://localhost:5174/?view=explore')
  return page
}

/** @param {Worker} w @returns {Promise<Partial<KeduStorage>>} */
const stored = async (w) => (
  await w.evaluate(() => chrome.storage.local.get(['token', 'handle', 'mode'])))

test('a real dashboard session reaches the extension', async () => {
  await onDashboard(context, () => {
    localStorage.setItem('sb-proj-auth-token', JSON.stringify({
      access_token: 'jwt-from-dashboard', user: { id: 'user-abc' },
    }))
  })

  await expect.poll(async () => (await stored(worker)).token).toBe('jwt-from-dashboard')
  expect((await stored(worker)).handle).toBe('user-abc')
})

test('a dashboard guest reaches the extension too, without pretending to be a credential', async () => {
  await onDashboard(context, () => {
    localStorage.setItem('8kedu-guest-id', 'guest-f41c')
  })

  await expect.poll(async () => (await stored(worker)).handle).toBe('guest-f41c')
  const held = await stored(worker)
  expect(held.token).toBe('')      // a guest id is not a bearer token
  expect(held.mode).toBe('local')
})

test('the popup shows a guest as a guest rather than as nobody', async () => {
  await onDashboard(context, () => {
    localStorage.setItem('8kedu-guest-id', 'guest-f41c')
  })
  await expect.poll(async () => (await stored(worker)).handle).toBe('guest-f41c')

  const popup = await openPopup(context, worker)

  await expect(popup.locator('#who')).toHaveText('guest-f41c')
  await expect(popup.locator('#whoSub')).toContainText('not kept')
})

// The player's ancestors are absolutely positioned, so a bar inserted beside the player is laid
// out inside that box and lands on top of the video title rather than below the player.
test('the bar sits below the player without covering the title', async () => {
  const bar = await boxOf(page.locator('#kedu-bar'))
  const player = await boxOf(page.locator('#movie_player'))
  const title = await boxOf(page.locator('#fixture-title'))

  expect(bar.y).toBeGreaterThanOrEqual(player.y + player.height - 2)
  expect(bar.y + bar.height).toBeLessThanOrEqual(title.y + 2)
})

test('the bar is not trapped inside an absolutely positioned container', async () => {
  const trapped = await page.locator('#kedu-bar').evaluate((el) => {
    for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
      if (getComputedStyle(n).position === 'absolute') return n.id || n.tagName
    }
    return null
  })

  expect(trapped).toBeNull()
})

// The loopback callback page is a dead end: the sign-in is already finished by the time it
// renders, so leaving the learner staring at it is the bug. The background owns the tab because
// opening it closes the surface, taking any surface-side waiting with it.
test('the sign-in tab closes itself and hands back the session', async () => {
  const live = await stubApi({
    start: { ok: true, url: 'http://127.0.0.1:1455/auth/callback?code=ac_x&state=s' },
    status: { enabled: true, signed_in: false },
    statusAfter: { enabled: true, signed_in: true, token: 'kedu-chatgpt-xyz', email: 'me@example.com' },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    await ctx.route('http://127.0.0.1:1455/**', (route) =>
      route.fulfill({ contentType: 'text/html', body: '<h3>8kEdu: signed in.</h3>' }))

    const panel = await openPanel(ctx, w)
    const before = ctx.pages().length
    const opened = ctx.waitForEvent('page')
    const reply = await panel.evaluate(() =>
      chrome.runtime.sendMessage({ kind: 'siwcSignIn' }))
    expect(reply.result.ok).toBe(true)
    const authTab = await opened

    // it is closed for them, rather than left open on a page that says nothing useful
    // Poll instead of waitForEvent: the tab can close between isClosed() and listener
    // registration, which would leave the test waiting for an event that already fired.
    const deadline = Date.now() + 60_000
    while (!authTab.isClosed() && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 250))
    }
    expect(authTab.isClosed()).toBe(true)
    expect(ctx.pages().length).toBe(before)

    const held = await w.evaluate(() => chrome.storage.local.get(['token', 'handle', 'siwcAuthTab']))
    expect(held.token).toBe('kedu-chatgpt-xyz')
    expect(held.handle).toBe('me@example.com')
    expect(held.siwcAuthTab).toBeUndefined()  // the pending flow is cleared, not left behind
  } finally {
    await ctx.close()
    live.close()
  }
})

test('a callback this extension did not start is left alone', async () => {
  await context.route('http://127.0.0.1:1455/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<h3>someone else</h3>' }))
  const stray = await newPage(context)
  await stray.goto('http://127.0.0.1:1455/auth/callback?code=other')
  await stray.waitForTimeout(1200)

  expect(stray.isClosed()).toBe(false)
})

// The popup painted its own boot state back into the shared prefs, so opening it replaced the
// engine chosen on the dashboard or in the panel with this surface's default (local/default).
test('opening the popup does not overwrite the shared choice', async () => {
  const own = await stubApi({
    status: { enabled: true, signed_in: false },
    prefs: { source: 'local', engine: 'default', model: 'stub-model' },
  })
  const { context: ctx, worker: w } = await launch(own.origin)
  try {
    const popup = await openPopup(ctx, w)
    await expect.poll(() => popup.locator('#engine option').count()).toBeGreaterThan(0)
    // Give a boot-time POST a chance to land; the point is that there is none.
    await popup.waitForTimeout(800)

    expect(own.received.filter(r => r.path === '/api/prefs' && r.method === 'POST')).toHaveLength(0)
  } finally {
    await ctx.close()
    own.close()
  }
})

// An older server (or a fresh profile) has an empty shared choice while the extension still
// remembers it. Saying nothing leaves the dashboard on the server default until somebody picks.
test('the panel restores an empty shared choice from its own', async () => {
  const own = await stubApi({ status: { enabled: true, signed_in: false } })
  const { context: ctx, worker: w } = await launch(own.origin)
  try {
    await openPanel(ctx, w)

    await expect.poll(() => own.received.filter(
      r => r.path === '/api/prefs' && r.method === 'POST').length).toBeGreaterThan(0)
    const sent = request(own.received.filter(r => r.path === '/api/prefs' && r.method === 'POST').pop())
    expect(sent.body?.source).toBe('local')
    expect(sent.body?.engine).toBeTruthy()
  } finally {
    await ctx.close()
    own.close()
  }
})

// Where widgets are made is a separate question from where the keys live. API keys and prefs
// live on the local server, so selecting the 8kEdu source must not make the popup ask a remote
// server for them — that is what reported "start your local server" while it was running.
test('keys keep talking to the local server on every source', async () => {
  const own = await stubApi({ status: { enabled: true, signed_in: false } })
  const { context: ctx, worker: w } = await launch(own.origin)
  try {
    // the 8kEdu source points somewhere this stub is not
    await w.evaluate((home) => chrome.storage.local.set({ ownApi: home, source: 'kedu' }), own.origin)
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="kedu"]')
    await popup.waitForTimeout(800)

    // the picker is populated from the local server, not from 8kEdu — it stays in the DOM
    // while its panel is closed, so the 8kEdu pane never has to be left to count it
    await expect(popup.locator('#providerList [data-provider="openai"]')).toHaveCount(1)
    await expect.poll(() => own.received.filter((r) => r.path === '/api/keys').length,
      { timeout: 10_000 }).toBeGreaterThan(0)
  } finally {
    await ctx.close()
    own.close()
  }
})

// The popup reads and writes prefs on the local server too. Without the bearer token a signed-in
// user's popup writes under the local handle while the dashboard reads the account handle.
test('the popup sends the signed-in token with prefs on load and when picking a source', async () => {
  const own = await stubApi({ status: { enabled: true, signed_in: false } })
  const { context: ctx, worker: w } = await launch(own.origin)
  try {
    await w.evaluate(() => chrome.storage.local.set({ token: 'account-token', handle: 'learner' }))
    const popup = await openPopup(ctx, w)
    const bearer = 'Bearer account-token'
    /** @param {string} method */
    const withAuth = (method) => own.received.find(
      r => r.path === '/api/prefs' && r.method === method && r.headers.authorization === bearer)

    await expect.poll(() => withAuth('GET')).toBeTruthy()
    await expect.poll(() => withAuth('POST')).toBeTruthy()

    await popup.click('#sources button[data-source="cloud"]')
    const picked = () => own.received.filter(
      r => r.path === '/api/prefs' && r.method === 'POST' && request(r).body?.source === 'cloud')
    await expect.poll(() => picked().length).toBeGreaterThan(0)
    const sent = request(picked().pop())
    expect(sent.headers.authorization).toBe(bearer)
    expect(sent.body?.source).toBe('cloud')
    expect(sent.body?.engine).toBeTruthy()
    expect(sent.body).toHaveProperty('model')
  } finally {
    await ctx.close()
    own.close()
  }
})

// Keys and prefs are held per account handle, so a signed-in panel that omits the bearer
// token saves the key under the wrong handle and the engine list never offers it.
test('the panel sends the signed-in token with keys, engines and prefs', async () => {
  const own = await stubApi({
    status: { enabled: true, signed_in: false },
    keys: { held: [], providers: [{ id: 'openai', label: 'OpenAI' }] },
  })
  const { context: ctx, worker: w } = await launch(own.origin)
  try {
    await w.evaluate(() => chrome.storage.local.set({ token: 'account-token', handle: 'learner' }))
    const panel = await openPanel(ctx, w)
    /** @param {ReceivedCall} r */
    const auth = (r) => r.headers.authorization
    const bearer = 'Bearer account-token'

    await expect.poll(() => own.received.find(
      r => r.path === '/api/engines' && auth(r) === bearer)).toBeTruthy()

    await panel.click('#gear')
    await panel.click('#sources button[data-source="cloud"]')
    await expect.poll(() => own.received.find(
      r => r.path === '/api/keys' && r.method === 'GET' && auth(r) === bearer)).toBeTruthy()
    await panel.locator('#keyBtn').click()
    await panel.selectOption('#keyProvider', 'openai')
    await panel.fill('#keyValue', 'sk-panel-test')
    await panel.click('#keySave')

    await expect.poll(() => own.received.find(
      r => r.path === '/api/keys' && r.method === 'POST' && auth(r) === bearer)).toBeTruthy()
    await expect(panel.locator('#keyNote')).toHaveText('saved')
    await expect.poll(() => own.received.find(
      r => r.path === '/api/prefs' && r.method === 'POST' && auth(r) === bearer)).toBeTruthy()
  } finally {
    await ctx.close()
    own.close()
  }
})

// Reloading the extension strands every YouTube tab already open: the old content script is
// gone and a new one only arrives on navigation. The panel asked that tab, got silence, and told
// the learner to open YouTube — while they were looking at YouTube.
test('a stranded YouTube tab is told to reload, not told to open YouTube', async () => {
  const panel = await openPanel(context, worker)

  await panel.evaluate(() => setReachable(false, true))

  await expect(panel.locator('#noticeTitle')).toHaveText('This tab needs a reload.')
  await expect(panel.locator('#reloadTab')).toBeVisible()
  await expect(panel.locator('#toYouTube')).toBeHidden()
})

test('a tab that is genuinely not YouTube is still told to open one', async () => {
  const panel = await openPanel(context, worker)

  await panel.evaluate(() => setReachable(false, false))

  await expect(panel.locator('#noticeTitle')).toHaveText('Not on a YouTube tab.')
  await expect(panel.locator('#toYouTube')).toBeVisible()
  await expect(panel.locator('#reloadTab')).toBeHidden()
})

test('a reachable tab shows no notice at all', async () => {
  const panel = await openPanel(context, worker)

  await panel.evaluate(() => setReachable(true))

  await expect(panel.locator('#notice')).toBeHidden()
})

// The worker is what can read a tab's URL and re-inject; the panel cannot do either for itself.
test('the panel can ask the worker whether the front tab is reachable', async () => {
  const panel = await openPanel(context, worker)

  const probe = await panel.evaluate(() => askWorker({ kind: 'reachable' }))

  expect(probe).toHaveProperty('onYouTube')
  expect(probe).toHaveProperty('alive')
})

// The worker replies {ok, result}: `ok` means the handler ran, not that it succeeded. Reading
// the envelope instead of the result turns a refused sign-in into a silent no-op.
test('a refused sign-in surfaces its reason instead of looking like success', async () => {
  const broken = await stubApi({
    status: { enabled: true, signed_in: false },
    start: { ok: false, error: 'port 1455 is busy' },
  })
  const { context: ctx, worker: w } = await launch(broken.origin)
  try {
    const panel = await openPanel(ctx, w)
    const reply = await panel.evaluate(() =>
      chrome.runtime.sendMessage({ kind: 'siwcSignIn' }))

    expect(reply.result).toEqual({ ok: false, error: 'port 1455 is busy' })
  } finally {
    await ctx.close()
    broken.close()
  }
})

// The panel's gear was an <a href> to the dashboard. A side panel cannot navigate itself there,
// so it did nothing, and there was no way to choose an engine without opening the popup.
test('the panel gear opens settings', async () => {
  const panel = await openPanel(context, worker)

  await expect(panel.locator('#pane-settings')).toBeHidden()
  await panel.click('#gear')

  await expect(panel.locator('#pane-settings')).toBeVisible()
})

test('the panel offers the same three sources, filtered the same way', async () => {
  const panel = await openPanel(context, worker)
  await panel.click('#gear')

  const ids = async () => panel.locator('#engine option')
    .evaluateAll(o => o.map(x => (x instanceof HTMLOptionElement ? x.value : '')))
  await expect.poll(ids).toEqual(['default', 'lmstudio', 'ollama'])

  await panel.click('#sources button[data-source="cloud"]')
  await expect.poll(ids).toEqual(['byok:openai'])
})

// Settings chosen here must reach the dashboard, which reads them from the server.
test('a choice made in the panel is written to the shared prefs', async () => {
  const panel = await openPanel(context, worker)
  await panel.click('#gear')
  await expect.poll(
    () => panel.locator('#engine option').count()).toBeGreaterThan(1)

  await panel.selectOption('#engine', 'lmstudio')

  const chosen = () => api.received.filter(
    r => r.path === '/api/prefs' && r.method === 'POST' && request(r).body?.engine === 'lmstudio')
  await expect.poll(() => chosen().length).toBeGreaterThan(0)
  const sent = request(chosen().pop())
  expect(sent.body?.engine).toBe('lmstudio')
  expect(sent.body?.source).toBe('local')
})

test('toggle closes a panel through its own channel', async () => {
  const id = worker.url().split('/')[2]
  const panel = await newPage(context)
  await panel.goto(`chrome-extension://${id}/src/panel.html`)
  await panel.waitForFunction(() => new Promise((r) => setTimeout(r, 300)))
  await expect(panel.locator('header .brand')).toContainText('8kEdu')

  const closed = new Promise((resolve) => panel.on('close', resolve))
  // The toggle can close the page before the evaluate call resolves.
  await panel.evaluate(() => chrome.runtime.sendMessage({ kind: 'panel', toggle: true })).catch(() => {})
  await closed
})

test('the panel carries the toolbar settings', async () => {
  const id = worker.url().split('/')[2]
  const panel = await newPage(context)
  await panel.goto(`chrome-extension://${id}/src/panel.html`)
  await panel.click('#tabs button[data-tab="settings"]')

  await expect(panel.locator('#pane-settings')).toBeVisible()
  await expect(panel.locator('#status')).toContainText('stub')
  await expect(panel.locator('#api')).toHaveValue(api.origin)
  await expect(panel.locator('#sources button.on')).toHaveText('local')
  await expect(panel.locator('#engine option').first()).toHaveText('server default · stub')
  await expect(panel.locator('#engine')).toHaveValue('default')
  await expect(panel.locator('#model option').first()).toHaveText('stub-model')
  await expect(panel.locator('[data-link="/?view=explore"]')).toHaveText('Explore lectures')
  await expect(panel.locator('[data-link="/?view=graph"]')).toHaveText('Concept graph')
  await expect(panel.locator('[data-link="/?view=community"]')).toHaveText('Community remixes')
  await expect(panel.locator('#panelState')).toContainText('panel:')
  await expect(panel.locator('#closePanel')).toBeVisible()
})

// The ChatGPT flag is off by default and used to be silent: the option simply vanished, with no
// way to learn it existed. Both surfaces now explain what would turn it on.
test('a server without the ChatGPT flag explains the gate instead of hiding it', async () => {
  const popup = await openPopup(context, worker)
  await popup.click('#sources button[data-source="cloud"]')
  await expect(popup.locator('#siwcBtn')).toBeHidden()
  await expect(popup.locator('#siwcNote')).toContainText('KEDU_SIWC=1')

  const panel = await openPanel(context, worker)
  await panel.click('#gear')
  await panel.click('#sources button[data-source="cloud"]')
  await expect(panel.locator('#siwcBtn')).toBeHidden()
  await expect(panel.locator('#siwcNote')).toContainText('KEDU_SIWC=1')
})

// The engine list exists to be discovered before it is usable: the server names the engine but
// marks it needs_sign_in, so the picker can offer the sign-in without ever selecting it.
const SIWC_SIGN_IN = {
  id: 'siwc', label: 'ChatGPT plan · BYOS', model: '', models: [],
  metered: false, auth: true, available: false, needs_sign_in: true,
}
const SIWC_LIVE = {
  id: 'siwc', label: 'ChatGPT plan · BYOS', model: 'gpt-5.2', models: ['gpt-5.2'],
  metered: false, auth: false, available: true,
}

test('an enabled server offers the sign-in before a session exists', async () => {
  const live = await stubApi({
    status: { enabled: true, signed_in: false },
    engines: { engines: [SIWC_SIGN_IN] },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')

    await expect(popup.locator('#siwcBtn')).toBeVisible()
    await expect(popup.locator('#siwcBtn')).toHaveText('Sign in with ChatGPT')
    const options = await popup.locator('#engine option').evaluateAll(
      o => o.map(x => (x instanceof HTMLOptionElement ? x.value : '')))
    expect(options).not.toContain('siwc')  // an action, not an engine a request may name
  } finally {
    await ctx.close()
    live.close()
  }
})

test('the popup starts the sign-in through the worker', async () => {
  const live = await stubApi({
    status: { enabled: true, signed_in: false },
    start: { ok: true, url: 'https://auth.openai.com/authorize?client_id=x' },
    engines: { engines: [SIWC_SIGN_IN] },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    await ctx.route('https://auth.openai.com/**', (route) =>
      route.fulfill({ contentType: 'text/html', body: '<h3>consent</h3>' }))
    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')

    await popup.click('#siwcBtn')

    await expect.poll(() => live.received.filter(r => r.path === '/api/siwc/start').length)
      .toBeGreaterThan(0)
  } finally {
    await ctx.close()
    live.close()
  }
})

test('the side panel refreshes its picker when the session arrives', async () => {
  /** @type {import('./harness.js').StubOptions} */
  const cfg = {
    status: { enabled: true, signed_in: false },
    statusAfter: { enabled: true, signed_in: true, token: 'kedu-chatgpt-xyz', email: 'me@example.com' },
    start: { ok: true, url: 'http://127.0.0.1:1455/auth/callback?code=ac_x&state=s' },
    engines: { engines: [SIWC_SIGN_IN] },
  }
  const live = await stubApi(cfg)
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    await ctx.route('http://127.0.0.1:1455/**', (route) =>
      route.fulfill({ contentType: 'text/html', body: 'ok' }))
    await w.evaluate(() => chrome.storage.local.set({ source: 'cloud' }))
    const panel = await openPanel(ctx, w)
    await panel.click('#gear')
    await expect(panel.locator('#siwcBtn')).toBeVisible()

    // The real server only lists it as selectable once it holds the session.
    cfg.engines = { engines: [SIWC_LIVE] }
    const opened = ctx.waitForEvent('page')
    await panel.evaluate(() => chrome.runtime.sendMessage({ kind: 'siwcSignIn' }))
    await opened

    const options = () => panel.locator('#engine option').evaluateAll(
      o => o.map(x => (x instanceof HTMLOptionElement ? x.value : '')))
    await expect.poll(options).toContain('siwc')
    await expect(panel.locator('#siwcBtn')).toContainText('ChatGPT connected')
  } finally {
    await ctx.close()
    live.close()
  }
})

test('both surfaces offer the same things under "your own"', async () => {
  const live = await stubApi({
    status: { enabled: true, signed_in: false },
    keys: { held: [], providers: [{ id: 'openai', label: 'OpenAI' }] },
  })
  const { context: ctx, worker: w } = await launch(live.origin)
  try {
    const panel = await openPanel(ctx, w)
    await panel.click('#gear')
    await panel.click('#sources button[data-source="cloud"]')
    await expect(panel.locator('#keyBtn')).toBeVisible()

    const popup = await openPopup(ctx, w)
    await popup.click('#sources button[data-source="cloud"]')
    await openProviders(popup)
    await expect(popup.locator('#providerList [data-provider="openai"]')).toBeVisible()
    await expect(popup.locator('#siwcBtn')).toBeVisible()
  } finally {
    await ctx.close()
    live.close()
  }
})

test('the key row belongs to "your own" alone', async () => {
  const panel = await openPanel(context, worker)
  await panel.click('#gear')

  await panel.click('#sources button[data-source="local"]')
  await expect(panel.locator('#byoRow')).toBeHidden()

  await panel.click('#sources button[data-source="cloud"]')
  await expect(panel.locator('#byoRow')).toBeVisible()
})

// The popup is one scrolling column, so settings sit below the fold with no way to reach them.
test('the popup gear reaches the settings section', async () => {
  const popup = await openPopup(context, worker)

  await expect(popup.locator('#gear')).toBeVisible()
  await popup.click('#gear')

  await expect(popup.locator('#settings')).toBeInViewport()
})

// data.model is the backend this server runs on; under another source the engine is something
// else, so naming it there reads as if that source were running it.
test('the server line does not name the local model on another source', async () => {
  const panel = await openPanel(context, worker)
  await panel.click('#gear')

  await panel.click('#sources button[data-source="local"]')
  await expect(panel.locator('#status')).toContainText('stub')

  await panel.click('#sources button[data-source="cloud"]')
  await expect(panel.locator('#status')).toHaveText('reachable')
})

// Answers arrive as plain text with "- " items on their own lines. textContent collapses those
// into one run-on paragraph; innerHTML would let a model put markup on the page.
test('a list answer renders as a list', async () => {
  const panel = await openPanel(context, worker)

  const items = await panel.evaluate(() => {
    const slot = turn('keypoints')
    renderAnswer(slot, '- first point\n- second point\n- third point')
    return [...slot.querySelectorAll('li')].map(li => li.textContent)
  })

  expect(items).toEqual(['first point', 'second point', 'third point'])
})

test('prose keeps its line breaks instead of running together', async () => {
  const panel = await openPanel(context, worker)

  const lines = await panel.evaluate(() => {
    const slot = turn('what is this about')
    renderAnswer(slot, 'First sentence.\nSecond sentence.')
    return [...slot.querySelectorAll('p')].map(p => p.textContent)
  })

  expect(lines).toEqual(['First sentence.', 'Second sentence.'])
})

test('a model cannot put markup on the page through an answer', async () => {
  const panel = await openPanel(context, worker)

  const result = await panel.evaluate(() => {
    const slot = turn('q')
    renderAnswer(slot, '<img src=x onerror="window.__xss=1">')
    return { imgs: slot.querySelectorAll('img').length, text: slot.textContent }
  })

  expect(result.imgs).toBe(0)
  expect(result.text).toContain('<img')
})
