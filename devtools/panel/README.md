# devtools/panel — side panel preview

Development-only: runs the side panel as an ordinary web page so it can be edited and driven in a
normal browser tab.

It sits outside `extension/` on purpose: nothing here is imported by the extension, so an
extension package (unpacked load, zip, or store upload) cannot contain it, and deployment never
runs it.

Why it exists: Chrome only renders `extension/src/panel.html` inside its side panel, on an
extension page that agent browser tools refuse to read. Served over http with a stand-in for
`chrome.*`, the same page is visible to both a person and an agent.

```bash
npm run panel      # from the repo root; http://127.0.0.1:8790
```

| File | Job |
|---|---|
| `server.mjs` | serves `extension/src` and `extension/icons`, runs the modes below, reloads the page on save |
| `chrome-stub.js` | `chrome.storage`/`tabs`/`runtime`/`sidePanel` backed by the page and the server |
| `diagram.html` | the production and development architectures, side by side |

## Modes

- `/` — fixtures only. No backend, no network beyond the page: the same lecture is returned every
  time. Use it for layout. Saving anything under `extension/src`, `extension/icons` or
  `extension/manifest.json` reloads.
- `/demo?v=<id>&t=<seconds>` — hybrid: a real YouTube embed and a look-alike bar beside the panel,
  both talking to the real local stack. Start it with `./run.sh` (`:8756` API, `:5174` dashboard).
  "Make a widget" posts a real frame to `/api/frame-widget`; the still comes from
  `data/<video>/frames` when the lecture is processed, otherwise the video's thumbnail. "Point at
  the screen" needs a drawable surface and does nothing here.
  It also has a two-tab strip (the lecture and a docs page) to preview the panel's per-tab state:
  the panel belongs to the lecture tab, hides on the other, and its own close link only changes
  that tab's dot. This is a UI prototype; only the real-browser probe can prove Chrome's side.

`PANEL_VIDEO` picks the lecture whose `data/<video>/concepts.json` fills the moments list.
`PANEL_PORT` moves the server. `PANEL_API` / `PANEL_APP` point `demo` at other addresses.

The panel's own HTML, CSS and JS are the files Chrome loads; only the API surface around them is
stubbed.
