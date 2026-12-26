import type { CSSProperties, ReactNode, RefObject } from 'react'
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'

let scrollLocks = 0
let previousOverflow = ''
let previousPaddingRight = ''

export function lockBodyScroll(): void {
  if (scrollLocks++ > 0) return
  previousOverflow = document.body.style.overflow
  previousPaddingRight = document.body.style.paddingRight
  const gap = window.innerWidth - document.documentElement.clientWidth
  document.body.style.overflow = 'hidden'
  if (gap > 0) document.body.style.paddingRight = `${gap}px`
}

export function unlockBodyScroll(): void {
  if (--scrollLocks > 0) return
  scrollLocks = 0
  document.body.style.overflow = previousOverflow
  document.body.style.paddingRight = previousPaddingRight
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export function focusableWithin(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(el => el.getClientRects().length > 0)
}

interface ModalProps {
  label: string
  onClose: () => void
  children: ReactNode
  panelStyle?: CSSProperties
  overlayStyle?: CSSProperties
  initialFocusRef?: RefObject<HTMLElement | null>
}

export function Modal({ label, onClose, children, panelStyle, overlayStyle, initialFocusRef }: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    lockBodyScroll()
    const panel = panelRef.current
    const initial = initialFocusRef?.current || (panel ? focusableWithin(panel)[0] : null) || panel
    initial?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        closeRef.current()
        return
      }
      if (e.key !== 'Tab' || !panel) return
      const items = focusableWithin(panel)
      if (!items.length) {
        e.preventDefault()
        panel.focus()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (e.shiftKey && (active === first || !panel.contains(active))) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && (active === last || !panel.contains(active))) {
        e.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      unlockBodyScroll()
      if (previous?.isConnected) previous.focus({ preventScroll: true })
    }
  }, [initialFocusRef])

  return createPortal(
    <div role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) closeRef.current() }}
      style={{ position: 'fixed', inset: 0, zIndex: 1000, background: 'rgba(0,0,0,.55)',
        display: 'grid', placeItems: 'center', padding: 16, ...overlayStyle }}>
      <div ref={panelRef} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1}
        style={{ outline: 'none', ...panelStyle }}>
        {children}
      </div>
    </div>,
    document.body,
  )
}
