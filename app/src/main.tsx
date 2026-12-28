import { createRoot } from 'react-dom/client'
import App from './App'
import { appRoot, legacyWatchQuery } from './route.js'

if (import.meta.env.VITE_KEDU_PLUGINS) {
  void import('./PluginWidget').then(m => m.bootPlugins())
}
const legacy = legacyWatchQuery(location.search)
if (legacy) history.replaceState(history.state, '', `${appRoot(location.pathname)}?${legacy}`)
const root = document.getElementById('root')
if (!root) throw new Error('missing #root')
createRoot(root).render(<App />)
