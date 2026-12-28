import type { KeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'
import { useState } from 'react'
import type { Theme } from './surface'

interface ColumnResizerProps {
  T: Theme
  left: number
  width: number
  min: number
  max: number
  onResize: (width: number) => void
  onReset: () => void
}

export function ColumnResizer({ T, left, width, min, max, onResize, onReset }: ColumnResizerProps) {
  const [hot, setHot] = useState(false)
  const down = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    const handle = e.currentTarget
    handle.setPointerCapture(e.pointerId)
    const startX = e.clientX
    const startWidth = width
    setHot(true)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    const move = (ev: PointerEvent) => onResize(startWidth + (startX - ev.clientX))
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
  const keyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowLeft') { e.preventDefault(); onResize(width + 24) }
    else if (e.key === 'ArrowRight') { e.preventDefault(); onResize(width - 24) }
    else if (e.key === 'Home') { e.preventDefault(); onResize(min) }
    else if (e.key === 'End') { e.preventDefault(); onResize(max) }
  }
  return (
    <div role="separator" aria-orientation="vertical" aria-label="Resize video and widget columns"
      aria-valuenow={Math.round(width)} aria-valuemin={min} aria-valuemax={max}
      tabIndex={0} title="drag to resize · double-click to reset"
      onPointerDown={down} onDoubleClick={onReset} onKeyDown={keyDown}
      onPointerEnter={() => setHot(true)} onPointerLeave={(e) => { if (!e.buttons) setHot(false) }}
      style={{
        position: 'absolute', top: 0, bottom: 0, left, width: 18, cursor: 'col-resize', zIndex: 6,
        display: 'flex', alignItems: 'center', justifyContent: 'center', touchAction: 'none',
      }}>
      <span aria-hidden="true" style={{
        width: 3, height: 28, borderRadius: 99, background: hot ? T.acc : T.line,
        opacity: hot ? 1 : 0.85, transition: 'background .12s, opacity .12s',
      }} />
    </div>
  )
}
