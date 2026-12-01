import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import { bootPlugins } from './PluginWidget.jsx'

bootPlugins()
createRoot(document.getElementById('root')).render(<App />)
