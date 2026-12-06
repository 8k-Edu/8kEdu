// @ts-check
import React, { useEffect, useState } from 'react'
import markUrl from './assets/mark.png'
import {
  COLLAPSE_BELOW, MORE_ITEMS, NARROW_PX, NAV_ITEMS, RAIL_WIDTH, activeItem, clampWidth, labQuery, readCollapsed,
  readHidden, readWidth, writeCollapsed, writeHidden, writeWidth,
} from './nav.js'
import { go, useNarrow } from './surface'
import { IDENTITY_EVENT, SignInDialog } from './SignInDialog'
import { adoptChatGPTSession, isLocalOrigin, signOutChatGPT } from './siwc.js'
import { restore, signOut } from './supa.js'

/** @typedef {import('./surface').Theme} Theme */
/** @typedef {import('./surface').ThemeName} ThemeName */
/** @typedef {import('./nav.js').NavItem} NavItem */
/** @typedef {import('./api-types').Identity} Identity */
/**
 * The local server's ChatGPT plan session (siwc.js), which is cloud-shaped but not Supabase.
 * @typedef {object} ChatGPTAuth
 * @property {string} token
 * @property {string} handle
 * @property {'cloud'} mode
 * @property {null} client
 * @property {string} [email]
 * @property {boolean} [anonymous]
 */
/** @typedef {Identity | ChatGPTAuth} Who */

/**
 * SignInDialog.jsx is unchecked, so its props are declared here.
 * @typedef {object} SignInDialogProps
 * @property {Theme} T
 * @property {() => void} onClose
 * @property {(identity: Identity | null) => void} [onIdentity]
 * @property {string} [reason]
 */

const REPO = 'https://github.com/8k-Edu/8kEdu'

const SignInDialogChecked = /** @type {React.ComponentType<SignInDialogProps>} */ (
  /** @type {unknown} */ (SignInDialog))

/**
 * @param {NavItem} item
 * @param {string} search
 */
const navigate = (item, search) => {
  const query = item.id === 'lab' ? labQuery(search) : item.query
  if (query) go(query)
  else {
    history.pushState({}, '', location.pathname)
    dispatchEvent(new PopStateEvent('popstate'))
  }
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {NavItem} props.item
 * @param {boolean} props.on
 * @param {boolean} props.collapsed
 * @param {(item: NavItem) => void} props.onPick
 */
function Item({ T, item, on, collapsed, onPick }) {
  return (
    <button onClick={() => onPick(item)} title={collapsed ? item.label : undefined}
      aria-current={on ? 'page' : undefined} data-nav={item.id}
      style={{ display: 'flex', alignItems: 'center', gap: 12, width: '100%', border: 'none', cursor: 'pointer',
        borderRadius: 10, padding: collapsed ? '10px 0' : '9px 12px', justifyContent: collapsed ? 'center' : 'flex-start',
        background: on ? `${T.acc}24` : 'transparent', color: on ? T.acc : T.sub,
        fontSize: 14, fontWeight: on ? 750 : 600, textAlign: 'left', whiteSpace: 'nowrap' }}>
      <span aria-hidden style={{ width: 22, textAlign: 'center', fontSize: 16, lineHeight: 1 }}>{item.icon}</span>
      {!collapsed && <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{item.label}</span>}
    </button>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {boolean} [props.collapsed]
 */
function Brand({ T, collapsed }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      <img src={markUrl} alt="8kEdu" width={30} height={28} style={{ display: 'block', objectFit: 'contain' }} />
      {!collapsed && <span style={{ fontSize: 19, fontWeight: 800, letterSpacing: '-.03em', color: T.text }}>
        <span style={{ color: T.acc }}>8k</span>Edu</span>}
    </span>
  )
}

// The account lives in the sidebar, as on alphaXiv, so every page — not only the lab — can sign
// a visitor in. Google and the emailed link leave the page and return, so restore() on mount is
// what notices them; a password sign-in reports back through onIdentity.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {boolean} props.collapsed
 * @param {React.CSSProperties} props.small
 */
function Account({ T, collapsed, small }) {
  const [who, setWho] = useState(/** @type {Who | null} */ (null))
  const [open, setOpen] = useState(false)
  // Who we are has two sources: the account (Supabase) and, on a local page, a ChatGPT plan
  // session the local server is already holding — a ChatGPT sign-in completes there and
  // redirects back, so restore() alone never notices it and this button kept saying "Sign in".
  const read = () => (isLocalOrigin() ? adoptChatGPTSession().catch(() => null) : Promise.resolve(null))
    .then(found => /** @type {Who | null} */ (found) || restore())
    .then(setWho)
    .catch(() => setWho(null))
  useEffect(() => { void read() }, [])
  // A sign-in can now start anywhere — the rail, a page, this button — so re-read who we are
  // whenever one lands rather than only on mount.
  useEffect(() => {
    const onIdentity = () => { void read() }
    addEventListener(IDENTITY_EVENT, onIdentity)
    return () => removeEventListener(IDENTITY_EVENT, onIdentity)
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  const name = who?.email || (who?.token ? who.handle : '')
  const signedIn = who?.mode === 'cloud' && !who.anonymous && name
  if (signedIn) {
    return (
      <button onClick={async () => {
        // Sign out of both, or the plan stays connected in the local server with nothing on
        // screen saying so.
        if (isLocalOrigin()) await signOutChatGPT()
        await signOut()
        setWho(null)
      }} title={`${name} — sign out`} style={small}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>●</span>
        {!collapsed && <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{name}</span>}
      </button>
    )
  }
  return (
    <>
      <button onClick={() => setOpen(true)} title="sign in" style={{ ...small, color: T.acc, fontWeight: 700 }}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>→</span>
        {!collapsed && 'Sign in'}
      </button>
      {open && <SignInDialogChecked T={T} onClose={() => setOpen(false)}
        onIdentity={(next) => { setWho(next); setOpen(false) }} />}
    </>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {ThemeName} props.theme
 * @param {(theme: ThemeName) => void} props.setTheme
 * @param {boolean} props.collapsed
 * @param {(want?: boolean) => void} [props.onToggle]
 * @param {() => void} [props.onHide]
 */
function Footer({ T, theme, setTheme, collapsed, onToggle, onHide }) {
  const small = { display: 'flex', alignItems: 'center', gap: 12, width: '100%', border: 'none', background: 'transparent',
    color: T.muted, cursor: 'pointer', borderRadius: 10, padding: collapsed ? '9px 0' : '8px 12px', fontSize: 13,
    justifyContent: collapsed ? 'center' : 'flex-start', textDecoration: 'none', whiteSpace: 'nowrap' }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2, borderTop: `1px solid ${T.line}`, paddingTop: 8 }}>
      <Account T={T} collapsed={collapsed} small={small} />
      <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} title="toggle theme" style={small}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>{theme === 'dark' ? '☀' : '☾'}</span>
        {!collapsed && (theme === 'dark' ? 'Light theme' : 'Dark theme')}
      </button>
      <a href={REPO} target="_blank" rel="noopener" title="8kEdu is open source" style={small}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>{'</>'}</span>
        {!collapsed && 'Open source'}
      </a>
      {onToggle && (
        <button onClick={() => onToggle?.()} title={collapsed ? 'expand the sidebar' : 'collapse the sidebar'}
          aria-label={collapsed ? 'expand the sidebar' : 'collapse the sidebar'} style={small}>
          <span aria-hidden style={{ width: 22, textAlign: 'center' }}>{collapsed ? '»' : '«'}</span>
          {!collapsed && 'Collapse'}
        </button>
      )}
      {onHide && (
        <button onClick={onHide} title={'hide the sidebar (Ctrl+\\)'} aria-label="hide the sidebar" style={small}>
          <span aria-hidden style={{ width: 22, textAlign: 'center' }}>⇤</span>
          {!collapsed && 'Hide sidebar'}
        </button>
      )}
    </div>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {string | null} props.active
 * @param {boolean} props.collapsed
 * @param {(item: NavItem) => void} props.onPick
 */
function Items({ T, active, collapsed, onPick }) {
  return (
    <>
      <nav aria-label="main" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {NAV_ITEMS.map(item => <Item key={item.id} T={T} item={item} on={active === item.id} collapsed={collapsed} onPick={onPick} />)}
      </nav>
      <div style={{ margin: '14px 0 4px', padding: collapsed ? 0 : '0 12px', fontSize: 11, letterSpacing: '.12em',
        textTransform: 'uppercase', color: T.faint, textAlign: collapsed ? 'center' : 'left' }}>{collapsed ? '···' : 'More'}</div>
      <nav aria-label="more" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {MORE_ITEMS.map(item => <Item key={item.id} T={T} item={item} on={active === item.id} collapsed={collapsed} onPick={onPick} />)}
      </nav>
    </>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {ThemeName} props.theme
 * @param {(theme: ThemeName) => void} props.setTheme
 * @param {string | null} props.active
 * @param {boolean} props.collapsed
 * @param {(want?: boolean) => void} [props.onToggle]
 * @param {boolean} props.narrow
 * @param {boolean} [props.open]
 * @param {(open: boolean) => void} [props.onOpen]
 * @param {(item: NavItem) => void} props.onPick
 * @param {number} [props.width]
 * @param {(w: number) => void} [props.onResize]
 * @param {() => void} [props.onHide]
 */
// Prop-driven so it renders without a window (see sidebar.test.js); AppShell owns the state.
export function Sidebar({ T, theme, setTheme, active, collapsed, onToggle, narrow, open, onOpen, onPick,
  width = RAIL_WIDTH.open, onResize, onHide }) {
  if (narrow) {
    return (
      <>
        <header style={{ position: 'sticky', top: 0, zIndex: 20, display: 'flex', alignItems: 'center', gap: 10,
          padding: '10px 16px', background: T.solid, borderBottom: `1px solid ${T.line}` }}>
          <button onClick={() => onOpen?.(!open)} aria-label="menu" aria-expanded={!!open}
            style={{ background: 'transparent', border: `1px solid ${T.line}`, color: T.text, borderRadius: 10,
              width: 38, height: 38, fontSize: 18, cursor: 'pointer' }}>☰</button>
          <button onClick={() => onPick(NAV_ITEMS[0])} style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer' }}>
            <Brand T={T} />
          </button>
        </header>
        {open && (
          <div onClick={() => onOpen?.(false)} style={{ position: 'fixed', inset: 0, zIndex: 30, background: '#0007' }}>
            <aside onClick={e => e.stopPropagation()} style={{ position: 'absolute', top: 0, bottom: 0, left: 0,
              width: 'min(280px, 82vw)', background: T.panel, borderRight: `1px solid ${T.line}`, padding: '16px 12px',
              display: 'flex', flexDirection: 'column', gap: 10, overflowY: 'auto' }}>
              <Brand T={T} />
              <div style={{ flex: 1 }}><Items T={T} active={active} collapsed={false} onPick={onPick} /></div>
              <Footer T={T} theme={theme} setTheme={setTheme} collapsed={false} />
            </aside>
          </div>
        )}
      </>
    )
  }
  return (
    <aside style={{ position: 'sticky', top: 0, height: '100vh', flex: `0 0 ${collapsed ? RAIL_WIDTH.collapsed : width}px`,
      boxSizing: 'border-box', display: 'flex', flexDirection: 'column', gap: 14, padding: collapsed ? '16px 8px' : '16px 12px',
      borderRight: `1px solid ${T.line}`, background: T.solid, overflowY: 'auto', zIndex: 6 }}>
      <button onClick={() => onPick(NAV_ITEMS[0])} title="8kEdu home"
        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: collapsed ? 0 : '0 6px',
          display: 'flex', justifyContent: collapsed ? 'center' : 'flex-start' }}>
        <Brand T={T} collapsed={collapsed} />
      </button>
      <div style={{ flex: 1 }}><Items T={T} active={active} collapsed={collapsed} onPick={onPick} /></div>
      <Footer T={T} theme={theme} setTheme={setTheme} collapsed={collapsed} onToggle={onToggle} onHide={onHide} />
      {onResize && <ResizeHandle T={T} collapsed={collapsed} width={width} onResize={onResize} onToggle={onToggle} />}
    </aside>
  )
}

// The page keeps its own useTheme and passes it in: useTheme is per-component state, so a rail
// with its own copy would toggle a theme the page never sees.
// The sidebar's right edge: drag to resize, drag far left to collapse to icons, drag out of the
// icon rail to expand again, double-click to toggle. Pointer capture keeps the drag alive when
// the cursor runs over the page's iframes (the YouTube player would otherwise swallow it).
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {boolean} props.collapsed
 * @param {number} props.width
 * @param {(w: number) => void} props.onResize
 * @param {(want?: boolean) => void} [props.onToggle]
 */
function ResizeHandle({ T, collapsed, width, onResize, onToggle }) {
  const [hot, setHot] = useState(false)
  /** @param {React.PointerEvent<HTMLDivElement>} e */
  const down = (e) => {
    e.preventDefault()
    const handle = e.currentTarget
    handle.setPointerCapture(e.pointerId)
    const parent = /** @type {HTMLElement} */ (handle.parentElement)
    const left = parent.getBoundingClientRect().left
    setHot(true)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    /** @param {PointerEvent} ev */
    const move = (ev) => {
      const w = ev.clientX - left
      if (w < COLLAPSE_BELOW) { if (!collapsed) onToggle?.(true) }
      else { if (collapsed) onToggle?.(false); onResize(clampWidth(w)) }
    }
    const up = () => {
      setHot(false)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', up)
      handle.removeEventListener('pointercancel', up)
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', up)
    handle.addEventListener('pointercancel', up)
  }
  return (
    <div role="separator" aria-orientation="vertical" aria-label="resize the sidebar"
      aria-valuenow={collapsed ? RAIL_WIDTH.collapsed : width} aria-valuemin={RAIL_WIDTH.min} aria-valuemax={RAIL_WIDTH.max}
      tabIndex={0} title="drag to resize · double-click to collapse"
      onPointerDown={down} onDoubleClick={() => onToggle?.()}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft') onResize(clampWidth(width - 16))
        if (e.key === 'ArrowRight') onResize(clampWidth(width + 16))
      }}
      onPointerEnter={() => setHot(true)} onPointerLeave={(e) => { if (!e.buttons) setHot(false) }}
      style={{ position: 'absolute', top: 0, right: -3, width: 7, height: '100%', cursor: 'col-resize', zIndex: 7,
        background: hot ? `${T.acc}55` : 'transparent', transition: 'background .12s', touchAction: 'none' }} />
  )
}

// Hidden: only this small tab is left, pinned top-left, to bring the sidebar back.
/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {() => void} props.onShow
 */
function ShowTab({ T, onShow }) {
  return (
    <button onClick={onShow} title={'show the sidebar (Ctrl+\\)'} aria-label="show the sidebar"
      style={{ position: 'fixed', top: 12, left: 12, zIndex: 40, width: 36, height: 36, borderRadius: 10,
        border: `1px solid ${T.line}`, background: T.panel, color: T.text, fontSize: 17, cursor: 'pointer',
        boxShadow: '0 4px 14px rgba(0,0,0,.25)' }}>☰</button>
  )
}

/**
 * @param {object} props
 * @param {Theme} props.T
 * @param {ThemeName} props.theme
 * @param {(theme: ThemeName) => void} props.setTheme
 * @param {React.ReactNode} props.children
 */
export default function AppShell({ T, theme, setTheme, children }) {
  const narrow = useNarrow(NARROW_PX)
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [width, setWidth] = useState(readWidth)
  const [hidden, setHidden] = useState(readHidden)
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState(() => location.search)
  useEffect(() => {
    const sync = () => { setSearch(location.search); setOpen(false) }
    addEventListener('popstate', sync)
    return () => removeEventListener('popstate', sync)
  }, [])
  // The lab's docked assistant is position:fixed and re-measures its slot on resize.
  useEffect(() => { dispatchEvent(new Event('resize')) }, [collapsed, narrow, width, hidden])
  // toggle(true|false) sets it; toggle() flips it — the resize handle needs both.
  /** @param {boolean} [want] */
  const toggle = (want) => setCollapsed(c => {
    const next = typeof want === 'boolean' ? want : !c
    writeCollapsed(next)
    return next
  })
  /** @param {number} w */
  const resize = (w) => { setWidth(w); writeWidth(w) }
  /** @param {boolean} value */
  const hide = (value) => { setHidden(value); writeHidden(value) }
  // Ctrl+\ (Cmd+\ on a Mac) hides and shows it from anywhere, as in editors with a side bar.
  useEffect(() => {
    /** @param {KeyboardEvent} e */
    const key = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === '\\') { e.preventDefault(); setHidden(h => { writeHidden(!h); return !h }) }
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [])
  return (
    <div style={{ display: narrow ? 'block' : 'flex', minHeight: '100vh', background: T.bg, color: T.text }}>
      {!narrow && hidden
        ? <ShowTab T={T} onShow={() => hide(false)} />
        : <Sidebar T={T} theme={theme} setTheme={setTheme} active={activeItem(search)} collapsed={collapsed}
            onToggle={toggle} narrow={narrow} open={open} onOpen={setOpen} onPick={item => navigate(item, search)}
            width={width} onResize={resize} onHide={narrow ? undefined : () => hide(true)} />}
      <main style={{ flex: 1, minWidth: 0 }}>{children}</main>
    </div>
  )
}
