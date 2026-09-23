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
3. Open the toolbar popup to choose **local** or **cloud**, and press **test connection** —
   it calls `/api/info` and shows the live backend and model, so you know the wiring is good
   before you try it on a video.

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
| `src/panel.*` | extension | Side panel. Embeds `?view=embed#s=<spec>` so it reuses the real widget kit instead of shipping a second copy. |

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
