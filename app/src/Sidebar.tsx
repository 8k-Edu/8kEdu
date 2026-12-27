import type { CSSProperties, PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { useEffect, useRef, useState } from 'react'
import markUrl from './assets/mark.png'
import { AccountMenu } from './AccountMenu'
import { menuAnchor } from './account.js'
import {
  COLLAPSE_BELOW, MORE_ITEMS, NARROW_PX, NAV_ITEMS, RAIL_WIDTH, activeItem, clampWidth, labQuery, readCollapsed,
  readHidden, readWidth, writeCollapsed, writeHidden, writeWidth,
} from './nav.js'
import { focusableWithin, lockBodyScroll, unlockBodyScroll } from './Modal'
import { appRoot } from './route.js'
import { go, useNarrow } from './surface'
import { SignInDialog } from './SignInDialog'
import { useIdentity } from './identity'
import { isLocalOrigin, signOutChatGPT } from './siwc.js'
import { signOut } from './supa.js'

type Theme = import('./surface').Theme
type ThemeName = import('./surface').ThemeName
type NavItem = import('./nav.js').NavItem

const REPO = 'https://github.com/8k-Edu/8kEdu'

const navigate = (item: NavItem, search: string, pathname: string) => {
  const query = item.id === 'lab' ? labQuery(search, undefined, pathname) : item.query
  if (query) go(query)
  else {
    history.pushState({}, '', appRoot(pathname))
    dispatchEvent(new PopStateEvent('popstate'))
  }
}

interface ItemProps {
  T: Theme
  item: NavItem
  on: boolean
  collapsed: boolean
  onPick: (item: NavItem) => void
}

function Item({ T, item, on, collapsed, onPick }: ItemProps) {
  return (
    <button onClick={() => onPick(item)} title={collapsed ? item.label : undefined}
      aria-current={on ? 'page' : undefined} data-nav={item.id}
      style={{ display: 'flex', alignItems: 'center', gap: 12, width: '100%', boxSizing: 'border-box', border: 'none', cursor: 'pointer',
        borderRadius: 10, padding: collapsed ? '10px 0' : '9px 12px', justifyContent: collapsed ? 'center' : 'flex-start',
        background: on ? `${T.acc}24` : 'transparent', color: on ? T.acc : T.sub,
        fontSize: 14, fontWeight: on ? 750 : 600, textAlign: 'left', whiteSpace: 'nowrap' }}>
      <span aria-hidden style={{ width: 22, textAlign: 'center', fontSize: 16, lineHeight: 1 }}>{item.icon}</span>
      {!collapsed && <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{item.label}</span>}
    </button>
  )
}

interface BrandProps {
  T: Theme
  collapsed?: boolean
}

function Brand({ T, collapsed }: BrandProps) {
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
interface AccountProps {
  T: Theme
  collapsed: boolean
  small: CSSProperties
}

function Account({ T, collapsed, small }: AccountProps) {
  const [who, setWho] = useIdentity()
  const [open, setOpen] = useState(false)
  const [menuAt, setMenuAt] = useState<{ left: number, bottom: number } | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const name = who?.email || (who?.token ? who.handle : '')
  const signedIn = who?.mode === 'cloud' && !who.anonymous && name
  const toggleMenu = () => {
    if (menuAt) { setMenuAt(null); return }
    const rect = button.current?.getBoundingClientRect()
    if (rect) setMenuAt(menuAnchor(rect, { width: innerWidth, height: innerHeight }))
  }
  if (signedIn) {
    const signOutNow = async () => {
      setMenuAt(null)
      // Sign out of both, or the plan stays connected in the local server with nothing on
      // screen saying so.
      if (isLocalOrigin()) await signOutChatGPT()
      await signOut()
      setWho(null)
    }
    return (
      <>
        <button ref={button} onClick={toggleMenu} aria-haspopup="menu" aria-expanded={!!menuAt}
          title={`${name} — account`} style={small}>
          <span aria-hidden style={{ width: 22, textAlign: 'center' }}>●</span>
          {!collapsed && <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{name}</span>}
        </button>
        {menuAt && <AccountMenu T={T} name={name} left={menuAt.left} bottom={menuAt.bottom}
          canSetPassword={!!who?.client} onClose={() => setMenuAt(null)} onSignOut={() => { void signOutNow() }}
          returnFocus={button} />}
      </>
    )
  }
  return (
    <>
      <button onClick={() => setOpen(true)} title="sign in" style={{ ...small, color: T.acc, fontWeight: 700 }}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>→</span>
        {!collapsed && 'Sign in'}
      </button>
      {open && <SignInDialog T={T} onClose={() => setOpen(false)}
        onIdentity={(next) => { setWho(next); setOpen(false) }} />}
    </>
  )
}

interface FooterProps {
  T: Theme
  theme: ThemeName
  setTheme: (theme: ThemeName) => void
  collapsed: boolean
  onToggle?: (want?: boolean) => void
  onHide?: () => void
}

function Footer({ T, theme, setTheme, collapsed, onToggle, onHide }: FooterProps) {
  const small: CSSProperties = { display: 'flex', alignItems: 'center', gap: 12, width: '100%', boxSizing: 'border-box', border: 'none', background: 'transparent',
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
        <button onClick={onHide} title={'hide the sidebar (Ctrl+\\)'} aria-label="Hide sidebar" style={small}>
          <span aria-hidden style={{ width: 22, textAlign: 'center' }}>⇤</span>
          {!collapsed && 'Hide sidebar'}
        </button>
      )}
    </div>
  )
}

interface ItemsProps {
  T: Theme
  active: string | null
  collapsed: boolean
  onPick: (item: NavItem) => void
}

function Items({ T, active, collapsed, onPick }: ItemsProps) {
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

interface SidebarProps {
  T: Theme
  theme: ThemeName
  setTheme: (theme: ThemeName) => void
  active: string | null
  collapsed: boolean
  onToggle?: (want?: boolean) => void
  narrow: boolean
  open?: boolean
  onOpen?: (open: boolean) => void
  onPick: (item: NavItem) => void
  width?: number
  onResize?: (w: number) => void
  onHide?: () => void
}

// Prop-driven so it renders without a window (see sidebar.test.js); AppShell owns the state.
export function Sidebar({ T, theme, setTheme, active, collapsed, onToggle, narrow, open, onOpen, onPick,
  width = RAIL_WIDTH.open, onResize, onHide }: SidebarProps) {
  const drawer = useRef<HTMLElement>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!narrow || !open) return
    const panel = drawer.current
    if (!panel) return
    lockBodyScroll()
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    ;(focusableWithin(panel)[0] ?? panel).focus()
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onOpen?.(false); return }
      if (e.key !== 'Tab') return
      const items = focusableWithin(panel)
      if (!items.length) { e.preventDefault(); panel.focus(); return }
      const first = items[0], last = items[items.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    addEventListener('keydown', key)
    return () => {
      removeEventListener('keydown', key)
      unlockBodyScroll()
      if (previous?.isConnected) previous.focus({ preventScroll: true })
      else menuButton.current?.focus()
    }
  }, [narrow, open, onOpen])
  if (narrow) {
    return (
      <>
        <header style={{ position: 'sticky', top: 0, zIndex: 20, display: 'flex', alignItems: 'center', gap: 10,
          padding: '10px 16px', background: T.solid, borderBottom: `1px solid ${T.line}` }}>
          <button ref={menuButton} onClick={() => onOpen?.(!open)} aria-label="menu" aria-expanded={!!open}
            style={{ background: 'transparent', border: `1px solid ${T.line}`, color: T.text, borderRadius: 10,
              width: 38, height: 38, fontSize: 18, cursor: 'pointer' }}>☰</button>
          <button onClick={() => onPick(NAV_ITEMS[0])} style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer' }}>
            <Brand T={T} />
          </button>
        </header>
        {open && (
          <div onClick={() => onOpen?.(false)} style={{ position: 'fixed', inset: 0, zIndex: 30, background: '#0007' }}>
            <aside ref={drawer} onClick={e => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Navigation" tabIndex={-1}
              style={{ position: 'absolute', top: 0, bottom: 0, left: 0, outline: 'none',
                boxSizing: 'border-box', width: 'min(280px, 82vw)', background: T.panel, borderRight: `1px solid ${T.line}`, padding: '16px 12px',
                display: 'flex', flexDirection: 'column', gap: 10, overflowY: 'auto' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <Brand T={T} />
                <button onClick={() => onOpen?.(false)} aria-label="close menu"
                  style={{ background: 'none', border: 'none', color: T.muted, fontSize: 22, cursor: 'pointer', padding: '0 6px' }}>×</button>
              </div>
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
interface ResizeHandleProps {
  T: Theme
  collapsed: boolean
  width: number
  onResize: (w: number) => void
  onToggle?: (want?: boolean) => void
}

function ResizeHandle({ T, collapsed, width, onResize, onToggle }: ResizeHandleProps) {
  const [hot, setHot] = useState(false)
  const down = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    const handle = e.currentTarget
    handle.setPointerCapture(e.pointerId)
    const parent = handle.parentElement
    if (!parent) return
    const left = parent.getBoundingClientRect().left
    setHot(true)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    const move = (ev: PointerEvent) => {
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
      style={{ position: 'absolute', top: 0, right: 0, width: 7, height: '100%', cursor: 'col-resize', zIndex: 7,
        background: hot ? `${T.acc}55` : 'transparent', transition: 'background .12s', touchAction: 'none' }} />
  )
}

// Hidden: only this small tab is left, pinned top-left, to bring the sidebar back.
interface ShowTabProps {
  T: Theme
  onShow: () => void
}

function ShowTab({ T, onShow }: ShowTabProps) {
  return (
    <div style={{ flex: '0 0 52px', borderRight: `1px solid ${T.line}`, display: 'flex', justifyContent: 'center', paddingTop: 12 }}>
      <button onClick={onShow} title={'show the sidebar (Ctrl+\\)'} aria-label="show the sidebar"
        style={{ width: 36, height: 36, borderRadius: 10,
          border: `1px solid ${T.line}`, background: T.panel, color: T.text, fontSize: 17, cursor: 'pointer',
          boxShadow: '0 4px 14px rgba(0,0,0,.25)' }}>☰</button>
    </div>
  )
}

interface AppShellProps {
  T: Theme
  theme: ThemeName
  setTheme: (theme: ThemeName) => void
  children: ReactNode
}

export default function AppShell({ T, theme, setTheme, children }: AppShellProps) {
  const narrow = useNarrow(NARROW_PX)
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [width, setWidth] = useState(readWidth)
  const [hidden, setHidden] = useState(readHidden)
  const [open, setOpen] = useState(false)
  const [route, setRoute] = useState(() => ({ search: location.search, pathname: location.pathname }))
  useEffect(() => {
    const sync = () => { setRoute({ search: location.search, pathname: location.pathname }); setOpen(false) }
    addEventListener('popstate', sync)
    return () => removeEventListener('popstate', sync)
  }, [])
  // The lab's docked assistant is position:fixed and re-measures its slot on resize.
  useEffect(() => { dispatchEvent(new Event('resize')) }, [collapsed, narrow, width, hidden])
  // toggle(true|false) sets it; toggle() flips it — the resize handle needs both.
  const toggle = (want?: boolean) => setCollapsed(c => {
    const next = typeof want === 'boolean' ? want : !c
    writeCollapsed(next)
    return next
  })
  const resize = (w: number) => { setWidth(w); writeWidth(w) }
  const hide = (value: boolean) => { setHidden(value); writeHidden(value) }
  // Ctrl+\ (Cmd+\ on a Mac) hides and shows it from anywhere, as in editors with a side bar.
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === '\\') { e.preventDefault(); setHidden(h => { writeHidden(!h); return !h }) }
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [])
  return (
    <div style={{ display: narrow ? 'block' : 'flex', minHeight: '100vh', background: T.bg, color: T.text }}>
      {!narrow && hidden
        ? <ShowTab T={T} onShow={() => hide(false)} />
        : <Sidebar T={T} theme={theme} setTheme={setTheme} active={activeItem(route.search, route.pathname)} collapsed={collapsed}
            onToggle={toggle} narrow={narrow} open={open} onOpen={setOpen} onPick={item => navigate(item, route.search, route.pathname)}
            width={width} onResize={resize} onHide={narrow ? undefined : () => hide(true)} />}
      <main style={{ flex: 1, minWidth: 0 }}>{children}</main>
    </div>
  )
}
