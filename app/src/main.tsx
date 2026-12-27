import { createRoot } from 'react-dom/client'
import App from './App'

if (import.meta.env.VITE_KEDU_PLUGINS) {
  void import('./PluginWidget').then(m => m.bootPlugins())
}
const root = document.getElementById('root')
if (!root) throw new Error('missing #root')
createRoot(root).render(<App />)
