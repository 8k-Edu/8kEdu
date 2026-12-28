# Plugin API

8kEdu has one data contract, the **concept spec**: one teachable moment of a lecture and the
widget that makes it touchable. The pipeline writes it, the server returns it, and the app,
the study guides and the extension all render it. This folder makes that contract explicit
and lets a third party add a widget kind without forking the app.

| File | What it is |
|---|---|
| [`concept.schema.json`](concept.schema.json) | JSON Schema (draft 2020-12) for a concept spec |
| [`manifest.schema.json`](manifest.schema.json) | JSON Schema for a plugin manifest |
| [`example/`](example/) | a working plugin: a bar chart the learner drags |

`tests/test_plugin_api.py` validates every moment of the committed sample lecture
(`data/kCc8FmEb1nY/concepts.json`) against the schema, checks that its built-in kinds and
params rules match `analyze.BUILTIN_WIDGETS`, and checks that specs `analyze.valid()` rejects
fail the schema too. `app/src/widgets.test.js` checks that the app's pipeline widget registry
matches the schema, and `app/src/plugins.test.js` covers the loader.

## The concept spec

```json
{
  "has_concept": true,
  "widget": "softmax",
  "title": "Probabilistic Text Generation via Softmax",
  "explanation": "Adjusting the temperature changes how deterministic the predictions are.",
  "params": { "logits": [2.5, 1.8, 0.2, -1.0, 0.5], "temperature": 1.0 },
  "time": 58.2,
  "frame": "f_000058.jpg"
}
```

- `has_concept`, `widget` and `params` are required. `title`, `explanation`, `time` (seconds)
  and `frame` (keyframe under `data/<videoId>/frames/`) are present on everything the
  pipeline emits.
- Extra properties are allowed: saved widgets also carry `id`, `user_made` and attribution.
- Built-in kinds are owned by `analyze.BUILTIN_WIDGETS` (validation, prompt guidance and
  params schema), `app/src/widgets.tsx` (component, color, icon, pipeline exposure) and the
  schemas here. The tests above keep all of them in sync. Rules the schema cannot express,
  such as matrix shapes and notebook cells that parse as Python, live in each widget's
  validator in `analyze.py`.
- Any other `widget` must match `^[a-z][a-z0-9_]{1,39}$` and is rendered by a plugin.

Treat the schema as versioned with the repo: a breaking change to it is a breaking change for
every plugin and every cached spec.

## Writing a plugin

A plugin is a static folder: a `manifest.json` and one HTML page per widget kind.

```json
{
  "name": "example-bars",
  "version": "1.0.0",
  "widgets": [
    { "kind": "example_bars", "entry": "bars.html", "title": "Draggable bar chart", "height": 260 }
  ]
}
```

- `kind` cannot shadow a built-in (`softmax`, `notebook`, ...). The first manifest to claim
  a kind keeps it.
- `entry` is resolved against the manifest URL and must stay on the manifest's origin.
- `height` is the initial frame height in pixels, 80 to 1200.

### Messages

The app renders the entry in an `<iframe sandbox="allow-scripts">` and talks to it only with
`postMessage`:

| Direction | Message | Meaning |
|---|---|---|
| plugin → app | `{ "type": "kedu:ready" }` | the page is listening; the app answers with `kedu:init` |
| app → plugin | `{ "type": "kedu:init", "kind", "params", "theme" }` | the spec's `params`, and `"dark"` or `"light"` |
| plugin → app | `{ "type": "kedu:resize", "height": 240 }` | resize the frame (clamped to 80 to 1200) |
| plugin → app | `{ "type": "kedu:state", "state": { ... } }` | the current params after the learner's edits; "share remix" on the video page puts them in the link, so use the same shape as `params` |

The app ignores anything else, and ignores messages from any window other than the frame it
created. `kedu:init` can arrive more than once (when params change); render from scratch each
time. See [`example/bars.html`](example/bars.html) for the whole protocol in 80 lines.

## Security model

- **Sandboxed, always.** `allow-scripts` without `allow-same-origin` gives the plugin an
  opaque origin: no access to the app's DOM, cookies, local storage or Supabase session, and
  no top-level navigation, popups or forms. Never add `allow-same-origin`; together with
  `allow-scripts` it removes the sandbox.
- **Allowlisted manifests only.** The app loads manifests from the operator's build-time
  list and from nowhere else: not from a query parameter, a remix link or a spec. A remix
  link with an unknown kind renders "no renderer" rather than fetching code.
- **Manifests over https**, or from the app's own origin, or from a loopback address for
  local development. Entries must share the manifest's origin, so approving a manifest
  approves exactly the code it can load.
- Plugin kinds are a front-end feature. The pipeline (`analyze.py`) still generates only
  built-in kinds; plugin specs come from saved widgets, edited `concepts.json` files, or the
  embed view.

## Registering plugins

Set `VITE_KEDU_PLUGINS` when you build or run the app: manifest URLs separated by commas or
whitespace.

```bash
cd app
VITE_KEDU_PLUGINS="https://plugins.example.org/bars/manifest.json" npx vite build
```

A manifest that fails to load or validate is skipped with a console warning; the rest of the
app is unaffected. Lookups go through `useWidget(kind)` in `app/src/PluginWidget.tsx`, used by
the video page, the study guides and the embed view alike.

## Running the example

`docs/` is not served by the app, so serve the example from its own loopback port:

```bash
python3 -m http.server 8800 --directory docs/plugin-api/example
cd app && VITE_KEDU_PLUGINS=http://localhost:8800/manifest.json npm run dev
```

Then open the embed view with the example spec in the URL hash:

```bash
echo "http://localhost:5173/?view=embed#s=$(base64 -w0 docs/plugin-api/example/concept.json)"
```

The bar chart renders inside the sandboxed frame. Drag a bar and the shares rebalance.
