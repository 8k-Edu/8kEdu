# 8kEdu browser extension

Makes any YouTube lecture touchable in place. Press **make a widget** under the player, or
**point at the screen** and drag a box around a figure, and that moment becomes a live,
editable widget in the side panel — then opens in your dashboard.

## Why it needs no ingest

The batch pipeline (`ingest.py`) downloads a video and samples keyframes. The extension can't
and doesn't need to: the learner's own player already decoded the frame, so a content script
reads it straight off the `<video>` element with `canvas.drawImage`. YouTube lecture playback
is not DRM-wrapped, so the canvas stays untainted and `toDataURL` works.

Transcripts are best-effort, in this order:

1. `GET /api/transcript?video=` — for a processed lecture the server already has a deduped,
   chaptered transcript, which beats raw captions anyway.
2. `ytInitialPlayerResponse.captions` → the signed `timedtext` URL as `json3`, contributed back
   via `POST /api/transcript` so the dashboard can build a study guide for a lecture nobody has
   run the pipeline over.
3. Nothing. **This is not a failure.** The transcript is only context for the prompt; the model
   reads the frame. A lecture with no captions at all still mints widgets.

Step 2 is unreliable and you should not count on it: YouTube gates `timedtext` behind a
proof-of-origin token the page does not hand out, and in testing it answered `200` with an
empty body. The code treats an empty reply as normal and falls through to step 3.

## Install (unpacked)

1. `chrome://extensions` → enable **Developer mode** → **Load unpacked** → pick this directory.
2. Open any YouTube lecture. A bar appears under the player.
3. Open the toolbar popup to choose **local**, **your own** or **8kEdu**; for **your own**,
   paste a provider key (OpenAI, Anthropic, Gemini or OpenRouter) in the popup. The server line
   tests the connection automatically and shows the live backend and model, so you know the
   wiring is good before you try it on a video.

By default the toolbar icon opens this popup, whose **Toggle panel** item opens — or closes —
the panel, moving the page in and out of theater mode either way.
Turn on **Toolbar icon opens the side panel** (its own popup section, or the panel footer)
to make the icon behave the same way; the popup is then unreachable, which is why the same
toggle also lives in the panel. Closing the panel by any of these paths hands the page back
its own layout, not a forced default view: the exit only undoes theater the panel itself
entered — a learner's own theater mode or a click of YouTube's size button is never overridden.

The panel is tab-specific on purpose. A global panel — the manifest's `side_panel.default_path`
— follows the learner to every tab: close it on a second tab and it reappears the next time you
visit. That key is therefore absent, and each tab is armed separately when it announces a
lecture. Chrome remembers each tab's open or closed state on its own, so closing the panel on
one tab leaves the others exactly where they were. `tests/panel-tabs-probe.mjs` is the
real-browser proof for that, including the non-lecture tab.

The panel is the single sender of theater, on boot and when a new lecture tab announces
itself. Opening a side panel needs a live user gesture, and some of the paths here cannot
carry one (a content-script click relayed through the service worker is rejected even on
Brave and Chrome-for-Testing), so a mint started under the player does not force the panel
open everywhere; where the relay fails, the bar says `is ready — open the panel to see it`
instead of pretending.

`tests/brave-probe.mjs` drives real Brave (or `KEDU_EXEC=path` for any build) through the
whole loop — bar mount, mint note, panel boot, theater in and out on toggle — and is how the
gesture/gestureless split above was discovered. It is a manual tool, not part of `npm test`.

## Developing with auto-reload

```bash
cd extension && npm install
npm run dev
```

Chrome has no built-in watcher for unpacked extensions, so this uses
[`web-ext`](https://extensionworkshop.com/documentation/develop/web-ext-command-reference/),
Mozilla's extension development CLI. It loads the extension from this directory and **reloads it
whenever a source file changes** — no trip to `chrome://extensions`.

It defaults to Brave; `BROWSER_BIN` points it at any other Chromium:

```bash
BROWSER_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" npm run dev
BROWSER_BIN=google-chrome npm run dev        # Linux
```

This works on stable Chrome even though `--load-extension` no longer does: web-ext installs the
extension over the DevTools protocol instead, which is the same reason our Playwright suite has
to use the bundled Chromium.

Two things it cannot reload for you, because they do not come from the extension package alone:

- Content scripts (`content.js`, `page.js`, `content.css`) are injected when a page loads, so
  reload the YouTube tab after changing them.
- The panel document is already open; close and reopen it after changing `panel.*`.

### Running the panel outside the extension

```bash
npm run panel
```

Serves the same `src/panel.html` as an ordinary http page with a stand-in for the `chrome.*`
surface, so it can be opened and driven in a normal tab (Chrome's side panel, and any extension
page, is invisible to agent tools). Chrome never loads it: it sits in `dev/`, outside `extension/`, so it cannot be packaged.
See [`devtools/panel/README.md`](../devtools/panel/README.md) for the two modes and what is stubbed.

### The dev profile

`npm run dev` keeps its browser profile in `.web-ext-profile/` (gitignored), so the source
choice and stored preferences survive between runs. That persistence is
`--keep-profile-changes`, which is what web-ext means by "insecure for daily use": it disables
browser auto-updates in that profile
and lets a local process attach over the debug channel. That channel is how the reload works, but
it makes the profile a tool, not a browser — every dev has their own, and nobody should sign into
their real accounts or browse with it.

`npm run dev:fresh` does the same thing with a throwaway profile: nothing persists, nothing to
keep clean, at the cost of re-picking your server each run.

`web-ext` v10 needs Node 22 or later.

## Testing against a local stack

```bash
KEDU_MAX_TOKENS=1500 ./run.sh
```

That brings up `serve.py` on `:8756`, the agent API on `:8787`, and the dashboard on
`:5174`. Then pick **local** in the popup.

`run.sh` sources `.env` *after* the environment it inherits, so `KEDU_BACKEND` in `.env` wins
over an inline override — change the file, or restart `serve.py` on its own to switch backend:

```bash
pkill -f serve.py && KEDU_MAX_TOKENS=1500 uv run serve.py --backend openrouter --port 8756
```

## How the pieces fit

| File | World | Job |
|---|---|---|
| `src/page.js` | page | Reads `ytInitialPlayerResponse` / the player object, which an isolated content script can't see. Replies over `postMessage`. |
| `src/content.js` | isolated | The bar under the player, frame capture, the drag-a-box layer. |
| `src/background.js` | worker | Every network call. YouTube's page CSP restricts `connect-src`, so fetches must not originate in the page's world. |
| `src/handoff.js` | dashboard origin | Reads the Supabase session the dashboard already stored, so widgets minted on YouTube are owned by the learner's account rather than the shared `guest` owner. |
| `src/config.js` | both | Modes, storage keys and the `/api/info`, `/api/engines`, `/api/billing` calls, so the popup and the panel cannot drift. |
| `src/popup.*` | extension | Toolbar popup: a shortcut launcher. Everything here also lives in the panel. |
| `src/panel.*` | extension | Side panel. Embeds `?view=embed#s=<spec>` so it reuses the real widget kit instead of shipping a second copy. Its Settings tab carries the server/engine pickers, the dashboard links and account state. |

## Tests

```bash
cd extension && npm install && npx playwright install chromium
npm test
```

Seven end-to-end tests drive the real extension — real content script, real MV3 service
worker, real canvas capture — in about six seconds, headless.

They are hermetic. YouTube itself is never contacted: a Playwright route answers
`https://www.youtube.com/watch*` with a fixture page, which is enough for Chrome to inject
the content script against the real host match. The fixture's `<video>` is fed by
`canvas.captureStream()`, so `videoWidth`/`videoHeight` are truthful and `drawImage` produces
a genuinely untainted frame — the same conditions as a lecture, with none of the ads,
consent dialogs, or network flakiness. A stub HTTP server stands in for the widget API and
records what the extension actually posted.

Two browser facts this suite is built around, both learned the hard way:

- Stable Chrome dropped `--load-extension`, so `channel: 'chrome'` silently loads no
  extension at all — `chrome://extensions` comes up empty and nothing errors.
- Playwright's headless *shell* cannot run extensions either. Full Chromium under the new
  headless mode is the one combination that works: `channel: 'chromium'`, `headless: true`.

`KEDU_HEADED=1 npm test` runs it with a visible window when you need to watch.

## Releasing

A release is a `v*` tag whose version equals `manifest.json`'s. The tag workflow validates the
manifest, runs these tests, packages a reproducible zip, attests it and publishes the zip,
checksum and SBOM to a GitHub Release. Locally:

```bash
python3 scripts/package-extension.py --tag v0.1.0 --out-dir dist
```

The zip holds only `manifest.json`, `icons/` and `src/`. Cutting a release, verifying the
artifact, and the manual Chrome Web Store / Brave upload are covered in
[`docs/extension-release.md`](../docs/extension-release.md).

## Server side

`POST /api/frame-widget` (in `serve.py`) is the extension's endpoint: it takes the captured
image plus an optional normalized region, and returns the same validated concept spec the rest
of the pipeline emits.

It keys its cache on the *moment*, not the image. A processed video has canonical keyframe
names, so a capture keys identically to `/api/region` and the two share one entry; an
unprocessed video has no manifest, so timestamps quantize onto `ingest.py`'s sampling floor.
Two learners pointing at the same spot in the same lecture therefore pay for one inference —
which is the whole economic argument, and it would be lost if arbitrary float timestamps each
became their own key.

## Known limits

- Capture is blocked while an ad is playing (`videoWidth` is 0 and the element holds ad
  content). The bar says so and you retry after skipping.
- Capture resolution follows whatever quality the player is currently serving. 640×360 reads
  accurately in testing — the pipeline itself sources at ≤480p — but a heavily downgraded
  stream on a bad connection will read worse.
