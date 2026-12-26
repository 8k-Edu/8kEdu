import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import net from 'node:net'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

const ROOT = fileURLToPath(new URL('../..', import.meta.url))
const LINUX_BASELINES = fileURLToPath(new URL('./__screenshots__/linux', import.meta.url))
const TITLE = "Let's build GPT: from scratch, in code, spelled out."
const WIDTHS = [320, 380]

// macOS and Linux render different fonts, so their baselines cannot be shared. Until the linux
// set is committed there is nothing on CI to compare against; skip with the fix rather than pass
// having compared nothing. The one-time recipe lives in .github/workflows/visual.yml.
// KEDU_VISUAL_UPDATE is how that workflow lifts the guard so --update-snapshots can write the
// first linux set.
const canCompare = process.platform === 'darwin' || existsSync(LINUX_BASELINES) || process.env.KEDU_VISUAL_UPDATE === '1'
test.skip(!canCompare, `no linux baselines in ${LINUX_BASELINES} — see .github/workflows/visual.yml`)
if (!canCompare) {
  console.log(`visual snapshots: nothing to compare against in ${LINUX_BASELINES}; ` +
    'run the Visual workflow with update=true to generate them')
}

let server
let origin

async function freePort() {
  const probe = net.createServer()
  await new Promise((resolve, reject) => probe.listen(0, '127.0.0.1', resolve).on('error', reject))
  const { port } = probe.address()
  await new Promise((resolve) => probe.close(resolve))
  return port
}

async function waitForServer(url) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (server.exitCode !== null) throw new Error(`panel server exited with ${server.exitCode}`)
    try {
      if ((await fetch(url)).ok) return
    } catch { /* not listening yet */ }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw new Error(`panel server did not answer on ${url}`)
}

test.beforeAll(async () => {
  if (!canCompare) return
  origin = `http://127.0.0.1:${await freePort()}`
  server = spawn(process.execPath, ['devtools/panel/server.mjs'], {
    cwd: ROOT,
    env: { ...process.env, PANEL_PORT: new URL(origin).port },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let stderr = ''
  server.stderr.on('data', (chunk) => { stderr += chunk })
  try {
    await waitForServer(`${origin}/`)
  } catch (error) {
    throw new Error(`${error.message}\n${stderr}`)
  }
})

test.afterAll(() => {
  server?.kill('SIGTERM')
})

async function openPanel(page, width) {
  await page.goto(`${origin}/?w=${width}`)
  // The size switcher is preview chrome floating over the panel, not part of its layout.
  await page.addStyleTag({ content: '.sizes { display: none !important }' })
  const panel = page.frameLocator('iframe')
  await expect(panel.locator('#title')).toHaveText(TITLE)
  await expect(panel.locator('#engineChip')).not.toHaveText('—')
  await expect.poll(() => panel.locator('#thumb').evaluate((img) => img.naturalWidth)).toBeGreaterThan(0)
  await panel.locator('body').evaluate(() => document.fonts.ready.then(() => true))
  return panel
}

const shot = (page, name) => expect(page.locator('.screen')).toHaveScreenshot(name)

for (const width of WIDTHS) {
  test.describe(`panel at ${width}px`, () => {
    test.beforeEach(async ({ page }) => {
      // Fixture mode is offline by construction; blocking anything not served locally keeps a
      // stray request from making a screenshot depend on the network.
      await page.route('**/*', (route) =>
        new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort())
    })

    test('lecture', async ({ page }) => {
      await openPanel(page, width)
      await shot(page, `lecture-${width}.png`)
    })

    test('assistant', async ({ page }) => {
      const panel = await openPanel(page, width)
      await panel.getByRole('button', { name: 'Assistant' }).click()
      await expect(panel.locator('#ctxState')).toContainText('transcript ready')
      await shot(page, `assistant-${width}.png`)
    })

    test('moments', async ({ page }) => {
      const panel = await openPanel(page, width)
      await panel.getByRole('button', { name: /^Moments/ }).click()
      await expect(panel.locator('#moments .moment').first()).toBeVisible()
      await shot(page, `moments-${width}.png`)
    })

    test('settings', async ({ page }) => {
      const panel = await openPanel(page, width)
      await panel.getByRole('button', { name: 'Settings' }).click()
      await expect(panel.locator('#status')).not.toHaveText('checking…')
      await expect(panel.locator('#engine')).not.toHaveValue('')
      await expect(panel.locator('#model')).not.toHaveValue('')
      await expect(panel.locator('#panelState')).toContainText('panel:')
      await shot(page, `settings-${width}.png`)
    })
  })
}
