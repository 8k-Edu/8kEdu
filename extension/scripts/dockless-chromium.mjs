import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'

const KEY = 'LSBackgroundOnly'

// Chromium registers its .app with LaunchServices on every launch, so the Dock adds and removes
// a tile each time. LSBackgroundOnly keeps the bundle out of the Dock's tile list. LSUIElement
// looks equivalent but breaks Chromium, which then cannot find icudtl.dat and dies at startup.
export const hideChromiumFromDock = (executable) => {
  const appPath = executable?.split('/Contents/MacOS/')[0]
  if (!appPath?.endsWith('.app')) return false
  const plistPath = path.join(appPath, 'Contents', 'Info.plist')
  if (!existsSync(plistPath)) return false

  const read = () => {
    try {
      return execFileSync('plutil', ['-extract', KEY, 'raw', plistPath], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim()
    } catch {
      return null
    }
  }
  if (read() === 'true') return false
  try {
    const action = read() === null ? '-insert' : '-replace'
    execFileSync('plutil', [action, KEY, '-bool', 'YES', plistPath])
  } catch {
    // A read-only or concurrently patched cache must not fail the test run.
    return false
  }
  return true
}
