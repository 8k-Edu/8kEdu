import React, { useEffect, useState } from 'react'
import markUrl from './assets/mark.png'
import {
  MORE_ITEMS, NARROW_PX, NAV_ITEMS, RAIL_WIDTH, activeItem, labQuery, readCollapsed, writeCollapsed,
} from './nav.js'
import { go, useNarrow } from './surface.jsx'
import { SignIn } from './SignIn.jsx'
import { restore, signOut } from './supa.js'

const REPO = 'https://github.com/8k-Edu/8kEdu'

const navigate = (item, search) => {
  const query = item.id === 'lab' ? labQuery(search) : item.query
  if (query) go(query)
  else {
    history.pushState({}, '', location.pathname)
    dispatchEvent(new PopStateEvent('popstate'))
  }
}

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
function Account({ T, collapsed, small }) {
  const [who, setWho] = useState(null)
  const [open, setOpen] = useState(false)
  useEffect(() => { restore().then(setWho).catch(() => setWho(null)) }, [])
  const signedIn = who?.mode === 'cloud' && !who.anonymous && who.email
  if (signedIn) {
    return (
      <button onClick={async () => { await signOut(); setWho(null) }} title={`${who.email} — sign out`} style={small}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>●</span>
        {!collapsed && <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{who.email}</span>}
      </button>
    )
  }
  return (
    <div style={{ position: 'relative' }}>
      <button onClick={() => setOpen(o => !o)} title="sign in" aria-expanded={open}
        style={{ ...small, color: T.acc, fontWeight: 700 }}>
        <span aria-hidden style={{ width: 22, textAlign: 'center' }}>→</span>
        {!collapsed && 'Sign in'}
      </button>
      {open && (
        <div style={{ position: 'absolute', bottom: '100%', left: 0, zIndex: 50, width: 300, marginBottom: 6,
          background: T.panel, border: `1px solid ${T.line}`, borderRadius: 12, padding: 14,
          boxShadow: '0 12px 32px rgba(0,0,0,.35)' }}>
          <SignIn T={T} compact onIdentity={(next) => { setWho(next); setOpen(false) }} />
        </div>
      )}
    </div>
  )
}

function Footer({ T, theme, setTheme, collapsed, onToggle }) {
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
        <button onClick={onToggle} title={collapsed ? 'expand the sidebar' : 'collapse the sidebar'}
          aria-label={collapsed ? 'expand the sidebar' : 'collapse the sidebar'} style={small}>
          <span aria-hidden style={{ width: 22, textAlign: 'center' }}>{collapsed ? '»' : '«'}</span>
          {!collapsed && 'Collapse'}
        </button>
      )}
    </div>
  )
}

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

// Prop-driven so it renders without a window (see sidebar.test.js); AppShell owns the state.
export function Sidebar({ T, theme, setTheme, active, collapsed, onToggle, narrow, open, onOpen, onPick }) {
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
    <aside style={{ position: 'sticky', top: 0, height: '100vh', flex: `0 0 ${collapsed ? RAIL_WIDTH.collapsed : RAIL_WIDTH.open}px`,
      boxSizing: 'border-box', display: 'flex', flexDirection: 'column', gap: 14, padding: collapsed ? '16px 8px' : '16px 12px',
      borderRight: `1px solid ${T.line}`, background: T.solid, overflowY: 'auto', zIndex: 6 }}>
      <button onClick={() => onPick(NAV_ITEMS[0])} title="8kEdu home"
        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: collapsed ? 0 : '0 6px',
          display: 'flex', justifyContent: collapsed ? 'center' : 'flex-start' }}>
        <Brand T={T} collapsed={collapsed} />
      </button>
      <div style={{ flex: 1 }}><Items T={T} active={active} collapsed={collapsed} onPick={onPick} /></div>
      <Footer T={T} theme={theme} setTheme={setTheme} collapsed={collapsed} onToggle={onToggle} />
    </aside>
  )
}

// The page keeps its own useTheme and passes it in: useTheme is per-component state, so a rail
// with its own copy would toggle a theme the page never sees.
export default function AppShell({ T, theme, setTheme, children }) {
  const narrow = useNarrow(NARROW_PX)
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState(() => location.search)
  useEffect(() => {
    const sync = () => { setSearch(location.search); setOpen(false) }
    addEventListener('popstate', sync)
    return () => removeEventListener('popstate', sync)
  }, [])
  // The lab's docked assistant is position:fixed and re-measures its slot on resize.
  useEffect(() => { dispatchEvent(new Event('resize')) }, [collapsed, narrow])
  const toggle = () => setCollapsed(c => { writeCollapsed(!c); return !c })
  return (
    <div style={{ display: narrow ? 'block' : 'flex', minHeight: '100vh', background: T.bg, color: T.text }}>
      <Sidebar T={T} theme={theme} setTheme={setTheme} active={activeItem(search)} collapsed={collapsed}
        onToggle={toggle} narrow={narrow} open={open} onOpen={setOpen} onPick={item => navigate(item, search)} />
      <main style={{ flex: 1, minWidth: 0 }}>{children}</main>
    </div>
  )
}
