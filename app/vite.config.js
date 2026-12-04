import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { execSync } from 'node:child_process'
import { existsSync, readdirSync, rmSync } from 'node:fs'
import path from 'node:path'

// Branch-aware host: dev branch → http://dev.localhost:5174 , everything else → http://localhost:5173
// (*.localhost resolves to loopback in modern browsers — no /etc/hosts edit needed)
const branch = (() => {
  try { return execSync('git rev-parse --abbrev-ref HEAD').toString().trim() } catch { return 'main' }
})()
const isDev = branch === 'dev'
const HOST = isDev ? 'dev.localhost' : 'localhost'
const PORT = isDev ? 5174 : 5173

// print the branded URL once the server is listening
const banner = () => ({
  name: 'branch-host-banner',
  configureServer(server) {
    const orig = server.printUrls.bind(server)
    server.printUrls = () => {
      console.log(`\n  8kedu [${branch}]  ➜  http://${HOST}:${PORT}/\n`)
      orig()
    }
  },
})

// publicDir is data/, where serve.py caches frames fetched from a private bucket — serving
// that tree wholesale would republish them and bake them into dist/. Anchored to
// `<videoId>/(frames|crops)/…` so a future top-level route named /frames/… would not
// silently 404.
const PRIVATE_DATA = /^\/[^/]+\/(frames|crops)\//
// Server-owned runtime state that also lives under data/: the widget store, the feature
// flags and the X post log. Reached through /api/* or /agent/*, never as a static file —
// baking a snapshot into dist/ would publish stale widgets and quarantined content. See
// agent/widget_store.py, agent/xpost.py.
const RUNTIME_STATE = /^\/(flags\.json|xposts\.jsonl|[^/]+\/user_concepts)/
const RUNTIME_FILES = /^(user_concepts|flags|xposts)\./
// Operator state that data/ also holds: dotfiles (.cloud_endpoint.json carries the DGX key)
// and the catalog's logs and locks. Never part of the site.
const SECRET_FILES = /^\.|\.(log|lock)$/
const SECRET_URL = /(^|\/)\.|\.(log|lock)$/
// These guards are about data/ — publicDir — but the middleware below sees every request, and
// Vite serves its own plumbing from paths a dotfile rule matches: the optimized dependencies
// live at /node_modules/.vite/deps/*.js. Blocking those 404s React itself, so the page boots
// to an empty <div id="root"> with nothing in the console but three bare 404s. It only looked
// fine while a browser still held the old modules; any cold dep cache — a fresh clone, a new
// dependency, a cleared .vite — served a blank page.
const VITE_INTERNAL = /^\/(@|node_modules\/)/
// Learners' own uploads are private, reachable only through serve.py's /api/upload/<id>/.
const UPLOAD_DIR = /^up-[0-9a-f]{12}$/
const UPLOAD_URL = /^\/up-[0-9a-f]{12}\//
const hideCachedFrames = () => {
  let outDir
  return {
    name: 'hide-cached-frames',
    configResolved(c) { outDir = path.resolve(c.root, c.build.outDir) },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = (req.url || '').split('?')[0]
        if (VITE_INTERNAL.test(url)) { next(); return }
        if (PRIVATE_DATA.test(url) || RUNTIME_STATE.test(url) || SECRET_URL.test(url) || UPLOAD_URL.test(url)) {
          res.statusCode = 404
          res.end()
          return
        }
        next()
      })
    },
    // publicDir is copied at the very end of the build, so buildEnd is too early.
    closeBundle() {
      if (!outDir || !existsSync(outDir)) return
      for (const entry of readdirSync(outDir, { withFileTypes: true })) {
        if (SECRET_FILES.test(entry.name) || UPLOAD_DIR.test(entry.name)) {
          rmSync(path.join(outDir, entry.name), { recursive: true, force: true })
          continue
        }
        if (!entry.isDirectory()) {
          if (RUNTIME_FILES.test(entry.name)) rmSync(path.join(outDir, entry.name), { force: true })
          continue
        }
        for (const dir of ['frames', 'crops']) {
          rmSync(path.join(outDir, entry.name, dir), { recursive: true, force: true })
        }
        for (const file of readdirSync(path.join(outDir, entry.name))) {
          if (RUNTIME_FILES.test(file) || SECRET_FILES.test(file)) rmSync(path.join(outDir, entry.name, file), { force: true })
        }
      }
    },
  }
}

export default defineConfig(({ command }) => ({
  base: command === 'build' ? '/8kedu/' : '/', // prod: served under dev.perspectivity.co/8kedu
  plugins: [react(), banner(), hideCachedFrames()],
  publicDir: '../data', // serves concepts.json + the vendored pyodide straight from the pipeline
  server: {
    host: true,                                    // bind loopback; browser reaches via *.localhost
    port: PORT,
    strictPort: true,
    allowedHosts: ['localhost', 'dev.localhost', '.localhost'],
    proxy: {
      '/api': 'http://127.0.0.1:8756',             // ask endpoint (serve.py)
      '/agent': 'http://127.0.0.1:8787',           // agent dashboard API (agent/api.py)
      '/pub': 'http://127.0.0.1:8787',             // community remix feed (agent/api.py)
    },
  },
}))
