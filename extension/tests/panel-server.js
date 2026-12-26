import { spawn } from 'node:child_process'
import net from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const SERVER = path.join(ROOT, 'devtools', 'panel', 'server.mjs')

async function freePort() {
  const server = net.createServer()
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
  const { port } = server.address()
  await new Promise((resolve) => server.close(resolve))
  return port
}

function stop(child) {
  return new Promise((resolve) => {
    if (child.exitCode !== null || child.killed) return resolve()
    const timer = setTimeout(() => {
      child.kill('SIGKILL')
      resolve()
    }, 2000)
    child.once('exit', () => {
      clearTimeout(timer)
      resolve()
    })
    child.kill('SIGTERM')
  })
}

// The fixture server prints where it listened, but a port is only useful once it answers: the
// print races the first request on a loaded machine.
export async function startPanelServer() {
  const port = await freePort()
  const child = spawn(process.execPath, [SERVER], {
    cwd: ROOT,
    env: { ...process.env, PANEL_PORT: String(port), PANEL_VIDEO: 'kCc8FmEb1nY' },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let output = ''
  child.stdout.on('data', (chunk) => { output += chunk })
  child.stderr.on('data', (chunk) => { output += chunk })

  const origin = `http://127.0.0.1:${port}`
  const deadline = Date.now() + 5000
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`panel server exited before it was ready:\n${output}`)
    try {
      const reply = await fetch(`${origin}/api/info`)
      if (reply.ok) return { origin, stop: () => stop(child) }
    } catch { /* not listening yet */ }
    await new Promise((resolve) => setTimeout(resolve, 25))
  }

  await stop(child)
  throw new Error(`panel server did not start on ${origin}:\n${output}`)
}
