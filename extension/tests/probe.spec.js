import { test } from '@playwright/test'
import { assertCleanConsole } from './console.js'
import { launch, newPage, stubApi } from './harness.js'

// Deliberately red: exercises the console guard and the Linear filing step end to end.
let api
let context

test.beforeEach(async () => {
  api = await stubApi()
  ;({ context } = await launch(api.origin))
})

test.afterEach(async ({}, testInfo) => {
  assertCleanConsole(testInfo)
  await context?.close()
  api?.close()
})

test('qa probe: a console error reaches Linear', async () => {
  const page = await newPage(context)
  await page.goto('about:blank')
  await page.evaluate(() => console.error('qa-probe-2: deliberate console error for the owner mention'))
  await page.waitForTimeout(200)
})
