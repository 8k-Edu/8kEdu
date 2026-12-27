// @ts-check
import { after, before, describe, test } from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import react from '@vitejs/plugin-react'
import { createServer } from 'vite'
import {
  DEFAULT_LECTURE, MORE_ITEMS, NAV_ITEMS, RAIL_DOCK_PX, RAIL_WIDTH, activeItem, clampWidth, labQuery,
  railMode, readCollapsed, readHidden, readWidth, writeCollapsed, writeHidden, writeWidth,
} from './nav.js'

/** @returns {import('./nav.js').WebStorage} */
const memory = () => {
  /** @type {Map<string, string>} */
  const m = new Map()
  return { getItem: k => m.get(k) ?? null, setItem: (k, v) => { m.set(k, String(v)) } }
}
/** @type {import('./nav.js').WebStorage} */
const broken = { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') } }

test('every deep link resolves to the sidebar item that owns it', () => {
  /** @type {Array<[string, string | null]>} */
  const cases = [
    ['', 'home'],
    ['?v=kCc8FmEb1nY', 'lab'],
    ['?v=kCc8FmEb1nY&role=student', 'lab'],
    ['?view=explore', 'explore'],
    ['?view=explore&tab=trending&q=attention', 'explore'],
    ['?view=explore&feed=feed-id', 'explore'],
    ['?view=explore&feeds=1', 'feeds'],
    ['?view=explore&feeds=1&tab=trending', 'feeds'],
    ['?view=library', 'library'],
    ['?view=library&src=tristantube&watch=abc', 'library'],
    ['?view=guides', 'guides'],
    ['?view=study&v=kCc8FmEb1nY', 'guides'],
    ['?view=concept&c=softmax', 'guides'],
    ['?view=about', 'about'],
    ['?view=agent', 'agent'],
    ['?view=embed', null],
  ]
  for (const [search, id] of cases) assert.equal(activeItem(search), id, search)
  assert.equal(activeItem('', '/v/kCc8FmEb1nY'), 'lab')
})

test('every item id is unique and every query is a view the app routes', () => {
  const items = [...NAV_ITEMS, ...MORE_ITEMS]
  assert.equal(new Set(items.map(i => i.id)).size, items.length)
  for (const item of items) {
    if (item.id === 'home') continue
    assert.equal(activeItem(`?${item.query}`), item.id, item.query)
  }
})

test('the lab item reopens the last lecture and falls back to the sample', () => {
  const store = memory()
  assert.equal(labQuery('?view=explore', store), `v=${DEFAULT_LECTURE}`)
  assert.equal(labQuery('?v=aircAruvnKk', store), 'v=aircAruvnKk')
  assert.equal(labQuery('?view=library', store), 'v=aircAruvnKk')
  assert.equal(labQuery('?v=not-an-id', store), 'v=aircAruvnKk')
  assert.equal(labQuery('?view=library', broken), `v=${DEFAULT_LECTURE}`)
  assert.equal(labQuery('', store, '/v/kCc8FmEb1nY'), 'v=kCc8FmEb1nY')
})

test('collapse state round-trips and survives a storage that throws', () => {
  const store = memory()
  assert.equal(readCollapsed(store), false)
  writeCollapsed(true, store)
  assert.equal(readCollapsed(store), true)
  writeCollapsed(false, store)
  assert.equal(readCollapsed(store), false)
  assert.doesNotThrow(() => writeCollapsed(true, broken))
  assert.equal(readCollapsed(broken), false)
})

test('the dragged width is clamped, remembered, and survives a storage that throws', () => {
  const store = memory()
  assert.equal(readWidth(store), RAIL_WIDTH.open)
  writeWidth(300, store)
  assert.equal(readWidth(store), 300)
  writeWidth(5000, store)
  assert.equal(readWidth(store), RAIL_WIDTH.max)
  writeWidth(10, store)
  assert.equal(readWidth(store), RAIL_WIDTH.min)
  assert.equal(clampWidth('garbage'), RAIL_WIDTH.open)
  assert.doesNotThrow(() => writeWidth(250, broken))
  assert.equal(readWidth(broken), RAIL_WIDTH.open)
})

test('hiding the sidebar round-trips and survives a storage that throws', () => {
  const store = memory()
  assert.equal(readHidden(store), false)
  writeHidden(true, store)
  assert.equal(readHidden(store), true)
  writeHidden(false, store)
  assert.equal(readHidden(store), false)
  assert.doesNotThrow(() => writeHidden(true, broken))
  assert.equal(readHidden(broken), false)
})

describe('Sidebar rendering', () => {
  /** @type {import('vite').ViteDevServer | undefined} */
  let vite
  /** @type {typeof import('./Sidebar').Sidebar} */
  let Sidebar
  /** @type {typeof import('./surface').THEMES} */
  let THEMES

  before(async () => {
    vite = await createServer({
      root: fileURLToPath(new URL('..', import.meta.url)),
      configFile: false,
      plugins: [react()],
      server: { middlewareMode: true },
      appType: 'custom',
      logLevel: 'silent',
    })
    ;({ Sidebar } = await vite.ssrLoadModule('/src/Sidebar'))
    ;({ THEMES } = await vite.ssrLoadModule('/src/surface'))
  })
  after(async () => { await vite?.close() })

  /**
   * @param {{ active: string | null, collapsed?: boolean, narrow: boolean, open?: boolean, onResize?: (w: number) => void }} props
   * @returns {string}
   */
  const render = (props) => renderToStaticMarkup(React.createElement(Sidebar, {
    T: THEMES.dark, theme: 'dark', setTheme() {}, onPick() {}, onToggle() {}, collapsed: false, ...props,
  }))

  test('the expanded rail labels every item and marks only the active one', () => {
    const html = render({ active: 'library', collapsed: false, narrow: false })
    for (const item of [...NAV_ITEMS, ...MORE_ITEMS]) assert.ok(html.includes(item.label), item.label)
    assert.equal(html.match(/aria-current="page"/g)?.length, 1)
    assert.match(html, /aria-current="page" data-nav="library"/)
    assert.match(html, /collapse the sidebar/)
  })

  test('the collapsed rail keeps icons and moves labels into tooltips', () => {
    const html = render({ active: 'explore', collapsed: true, narrow: false })
    assert.match(html, /title="Explore"/)
    assert.doesNotMatch(html, />Explore</)
    assert.match(html, /expand the sidebar/)
  })

  test('nothing in the rail extends past the aside to force a horizontal scrollbar', () => {
    for (const collapsed of [false, true]) {
      const html = render({ active: 'home', collapsed, narrow: false, onResize() {} })
      assert.doesNotMatch(html, /right:\s*-/, 'resize handle stays within the aside')
      const fullWidth = html.match(/<(?:button|a)\b[^>]*width:100%[^>]*>/g) ?? []
      assert.ok(fullWidth.length > 0)
      for (const tag of fullWidth) assert.match(tag, /box-sizing:border-box/, tag)
      const aside = html.match(/<aside\b[^>]*>/)?.[0] ?? ''
      assert.match(aside, /box-sizing:border-box/)
    }
  })

  test('a narrow screen gets a top bar whose drawer opens on demand', () => {
    const shut = render({ active: 'home', narrow: true, open: false })
    assert.match(shut, /aria-label="menu"/)
    assert.doesNotMatch(shut, /data-nav="library"/)
    const open = render({ active: 'home', narrow: true, open: true })
    assert.match(open, /data-nav="library"/)
  })
})

test('the assistant floats on a portrait monitor and docks only when there is room', () => {
  assert.equal(railMode(390), 'sheet')
  assert.equal(railMode(759), 'sheet')
  assert.equal(railMode(760), 'float')
  assert.equal(railMode(1080), 'float')
  assert.equal(railMode(RAIL_DOCK_PX - 1), 'float')
  assert.equal(railMode(RAIL_DOCK_PX), 'dock')
  assert.equal(railMode(1920), 'dock')
})
