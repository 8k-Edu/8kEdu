// @ts-check
import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import { bootPlugins } from './PluginWidget.jsx'

bootPlugins()
const root = document.getElementById('root')
if (!root) throw new Error('missing #root')
createRoot(root).render(<App />)
