# 8kEdu: lectures you can touch

![8kEdu](app/public/assets/8kEdu_banner.png)

8kEdu turns a YouTube lecture into an interactive learning dashboard. It finds teachable
moments, generates editable widgets beside the player, and reuses concepts across lectures so
later runs need less model work.

It is a Python pipeline and API (FastAPI, `yt-dlp`, `ffmpeg`, any OpenAI-compatible vision
model), a React dashboard, and a Chrome/Brave extension. Inference runs locally by default; cloud
backends are opt-in.

## Features

- Converts lecture transcripts and keyframes into interactive concepts.
- Synchronizes widgets, chapters, and transcript passages with the video.
- Renders matrices, attention, softmax, function plots, spreadsheets, and Python notebooks
  (Pyodide) that learners can edit.
- Lets learners mint a widget from any moment by pointing at a region of the frame or asking in
  words, then remix, share, and export it (notebook, Markdown, slide deck/PDF, Anki).
- Study guides, a concept index, and per-concept pages built from the processed lectures.
- A curated library of lectures (HackerTube and TristanTube) with transcripts and HN discussion.
- An autonomous heartbeat that discovers, processes, and sequences lectures.
- A persistent concept graph shared across teachers and videos.
- A browser extension that makes any YouTube lecture touchable without ingesting it first.
- A plugin API for third-party widget kinds, rendered in a sandboxed iframe.

## Recursive intelligence

Each analyzed lecture adds concepts, prerequisites, widget patterns, and validated examples to a
shared graph. Processing a new lecture retrieves known concepts before spending a model call on
them, so the agent covers the same ground faster and more consistently. In the recorded paired
experiment, warm memory cut model calls on held-out frames from 64 to 8. The design and data
model are in [docs/RECURSIVE.md](docs/RECURSIVE.md).

## Architecture

```mermaid
flowchart LR
  YT["YouTube lecture"] --> ING["ingest.py<br/>transcript + keyframes"]
  ING --> AN["analyze.py<br/>vision model -> concept specs"]
  ING --> ST[("Supabase Storage<br/>keyframes")]
  AN --> KG[("Concept graph<br/>Supabase Postgres")]
  AN --> D["data/&lt;videoId&gt;/"]
  AG["agent/<br/>loop + curator"] --> ING
  AG --> KG
  D --> APP["app/ (React SPA)"]
  SV["serve.py :8756<br/>/api/*"] --> APP
  AA["agent/api.py :8787<br/>/agent/*, /pub/*"] --> APP
  CAT[("catalog DB<br/>KEDU_CATALOG_DB_URL")] --> SV
  EXT["extension/"] --> SV
  KG -. "retrieve before analyzing" .-> AN
  ST -. "pull on local miss" .-> SV
```

| Component | Role |
|---|---|
| `ingest.py` | Downloads a lecture with `yt-dlp`, extracts transcript, chapters, and keyframes, and publishes the keyframes to a private Supabase Storage bucket so they outlive the machine that ran it. |
| `analyze.py` | Reads keyframes and transcript windows with a vision model and writes concept specs to `data/<videoId>/concepts.json`, consulting the concept graph first. Pulls a frame from the bucket when it is not on local disk. |
| `serve.py` | The live widget API on `:8756`: widget, region, and frame-widget generation, saved widgets, transcripts, engines and keys, billing, flags, ingest triggers. It also mounts the catalog router under `/api/catalog`. |
| `agent/` | `loop.py` (learner heartbeat), `curator.py` (grows the library), `brain.py` (reasoning model client), `kg.py` (concept graph), `storage.py` (keyframes), `widget_store.py` and `flags.py` (runtime state), and `api.py`, the dashboard API on `:8787` (`/agent/*`, `/pub/*`). |
| `catalog/` | Mirrors HackerTube and TristanTube into its own Postgres database (`importer.py`, `sources.py`), collects transcripts nightly (`collect.py`), summarizes them (`overview.py`), and serves the read side (`api.py`). |
| `app/` | React/Vite single-page app. Its `publicDir` is `data/`, so processed lectures are served straight from the pipeline output. |
| `extension/` | Chrome/Brave side panel and popup that reads the frame off the YouTube player and mints widgets in place. |

### Views

The app is one page; `app/src/App.tsx` switches views on the query string. A left navigation
sidebar (collapsible, a hamburger menu on phones) links the main views.

| URL | View |
|---|---|
| `/?v=<videoId>` | the video page: player, timeline, widgets, transcript, and remix/export tools for one lecture |
| `/?view=about` | public landing page |
| `/?view=explore` | feed of catalog lectures |
| `/?view=library` | the HackerTube and TristanTube library |
| `/?view=guides` | every processed lecture as a study guide |
| `/?view=study&v=<videoId>` | the study guide for one lecture |
| `/?view=concept&c=<slug>` | one concept across lectures |
| `/?view=learn` | goal-driven course built by the agent |
| `/?view=community` | shared remixes, votes, and forks |
| `/?view=agent` | live agent activity |
| `/?view=graph` | concept graph and processing history |
| `/?view=perf` | inference performance |
| `/?view=embed` | a single chrome-free widget, used by the extension's side panel |

## Repository layout

| Path | Contents |
|---|---|
| `ingest.py`, `analyze.py`, `serve.py` | the pipeline: download and keyframes, vision backends and spec generation, live API |
| `siwc.py`, `transcripts.py` | the optional Sign in with ChatGPT flow, and transcript collection |
| `agent/` | heartbeat, curator, dashboard API, concept graph, persistence, keyframe storage |
| `catalog/` | curated lecture catalog: import, nightly transcript collection, API, schema |
| `app/` | React dashboard; the widget kit is `app/src/widgets.tsx` |
| `extension/` | browser extension and its Playwright suite; see [extension/README.md](extension/README.md) |
| `supabase/` | config and migrations |
| `data/<videoId>/` | derived lecture artifacts (a committed sample; the rest is regenerated) |
| `tests/` | Python suite |
| `scripts/` | local model serving, frame backfill, catalog cron, maintenance |
| `claw-agent/` | OpenShell containment policy |
| `deploy/` | Docker egress sandbox, pm2 and Kubernetes configs |
| `docs/` | recursive-intelligence design, deploy guide, perf report, plugin API |

## Quick start

Requirements: Node 22.19+, Python 3.12, [`uv`](https://docs.astral.sh/uv/), and `ffmpeg`.

```bash
git clone https://github.com/8k-Edu/8kEdu.git
cd 8kEdu
cp .env.example .env     # then fill in what you need; see Configuration
uv sync
cd app && npm install && npm run dev
```

Vite serves on `http://localhost:5173`, or on `http://dev.localhost:5174` when the checked-out
branch is `dev`. One prepared lecture ships (`kCc8FmEb1nY`), so the video page, study guide, and graph
work without new model calls. Views that need the APIs (widget generation, agent, community,
catalog) need the backend processes too.

The dev server proxies `/api` to `serve.py` on `:8756`, and `/agent` and `/pub` to the agent API
on `:8787`. To start all of them together:

```bash
./run.sh            # serve.py :8756, agent API :8787, and the Vite dev server
./run.sh --loop     # also the learner heartbeat (every 60s) and the curator (every 5 min)
./run.sh --stop     # stop everything
```

Logs go to `/tmp/8kedu-logs/`. `run.sh` sources `.env` after the inherited environment, so an
uncommented value there overrides a command-line prefix such as `KEDU_BACKEND=vllm ./run.sh`.

To run the pieces by hand:

```bash
uv run serve.py --backend lmstudio --port 8756
uv run python -m agent.api --port 8787
```

## Process a lecture

```bash
uv run ingest.py "https://www.youtube.com/watch?v=<id>"
uv run analyze.py --backend vllm --video <id>
uv run serve.py --backend vllm
```

Analysis backends: `mlx`, `lmstudio`, `vllm`, `openai`, `gemini`, `openrouter`. Local inference
is the default. In the lesson header a signed-in account can switch to credit-metered OpenRouter
or enter its own key; BYOK keys are persisted encrypted at rest when `KEDU_BYOK_SECRET` is set.

### Saved widgets

A widget minted from the video, by pointing at a region or asking in words, is written to
`data/<video_id>/user_concepts.json` on the API host and merged over the pipeline's
`concepts.json` when anyone loads that video. Signed-out visitors save under a shared `guest`
owner; a signed-in account owns what it saves, and only its owner can supersede it.

`KEDU_TEAM` lists accounts allowed to change runtime behaviour through `/api/flags`: addresses,
or a whole domain written `@example.com`. Sign-in is not enough: sign-up is open, so
authorization is this server-side allowlist. `KEDU_SAVE_WIDGETS=0` disables persistence;
notebook widgets are excluded by default because their Python runs when the widget opens
(`KEDU_SAVE_NOTEBOOKS=1` opts in).

### Exporting to Anki

`GET /api/anki?video=<id>&t=<sec>[&t=<sec>...]` returns an Anki `.apkg` deck (built with
`genanki`) with one note per moment: the quote (the transcript around the moment), the widget
title and explanation, a timestamped YouTube link, and the keyframe image when one is available.
Omit `t` to export every moment of the lecture. On the video page, **Export to Anki** sits next to
**share remix**, and the selected-moments export bar has an **anki** button.

### Serving a local model on Apple Silicon

One model can do vision, reasoning, and the agent's decisions. `scripts/serve-vllm.sh` serves
the 4-bit MLX build of Nemotron-3-Nano-Omni with [`vllm-mlx`](https://pypi.org/project/vllm-mlx/)
(OpenAI-compatible), so both the pipeline and the agent point at one endpoint on `:8000`.

```bash
uv tool install vllm-mlx
uv run python scripts/patch-vllm-nemotron-audio.py   # one-time, see below
./scripts/serve-vllm.sh
```

> **Audio-tower patch.** The 4-bit Omni conversion stores the audio (`sound_encoder`) conv
> weights in MLX layout, but `mlx_vlm`'s loader assumes PyTorch layout and re-transposes them,
> crashing at load. 8kEdu uses only the vision and text towers, and the patch makes that
> transpose a no-op. It is idempotent; re-run it after `uv tool upgrade vllm-mlx`. LM Studio
> (`--backend lmstudio`, `:1234`) serves the same model over GGUF as a drop-in fallback.

> **Native vllm-metal.** `scripts/serve-vllm-metal.sh` uses
> [vllm-project/vllm-metal](https://github.com/vllm-project/vllm-metal), upstream vLLM with a
> Metal backend and PagedAttention. It doesn't support Nemotron-Omni's MoE, so it runs
> Qwen3-VL-4B (vision, `:8000`) plus DeepSeek-R1-Distill-Qwen-7B (brain, `:8001`); set
> `VLLM_MODEL=qwen3-vl-4b`, `NEMOTRON_MODEL=deepseek-r1-distill-qwen-7b`,
> `NEMOTRON_BASE_URL=…:8001`. [`docs/perf.html`](docs/perf.html) has the PagedAttention
> measurements.

On Linux, where `mlx-vlm` is skipped, use a cloud backend such as `openrouter` or any
OpenAI-compatible server.

## The curated catalog

`catalog/` mirrors two curated lecture lists, HackerTube and TristanTube, into a Postgres
database of its own and queues every video for a transcript. It refuses to run without
`KEDU_CATALOG_DB_URL`, and refuses outright if that equals `SUPABASE_DB_URL`, so a bulk import
never lands in the production database.

```bash
uv run python -m catalog.importer               # download both lists, import, queue
uv run python -m catalog.collect run --limit 100  # collect transcripts through the grabber
uv run python -m catalog.collect report         # what the last runs cost and returned
```

`scripts/catalog-nightly.sh` is the cron entry for nightly collection. Transcript collection
needs `KEDU_TRANSCRIPT_KEY`. `serve.py` serves the read side under `/api/catalog`, which the
explore and library views use.

## The browser extension

The extension makes any YouTube lecture touchable without ingesting it first: a content script
reads the frame straight off the player, so nothing needs downloading.

1. Start the widget API: `uv run serve.py --backend lmstudio --port 8756` (or any backend above).
2. `chrome://extensions` → **Developer mode** → **Load unpacked** → the `extension/` directory.
3. Open a lecture. A bar appears under the player; the toolbar icon and the side panel both
   carry the same settings.

For development, `cd extension && npm install && npm run dev` loads the extension into a Chromium
browser with `web-ext` and reloads it on save.

Under **Where widgets are made** there are three answers, and each carries its own auth:

| source | runs on | pays |
|---|---|---|
| local | your machine: LM Studio, Ollama, or whatever the server was started on | nothing |
| your own | an API key you paste (OpenAI, Anthropic, Gemini, OpenRouter) | you, directly |
| 8kEdu | the 8kEdu server | credits on your account |

Provider keys run through the *local* server whatever source is selected: they are persisted
encrypted at rest when `KEDU_BYOK_SECRET` is configured, otherwise held in memory only. Sign in with ChatGPT is frozen off by default; set
`KEDU_SIWC=1` only on the learner's own machine if you want the old ChatGPT-plan path back.
Set `KEDU_BYO=0` on any server that is not the learner's own machine.

**Load unpacked is a first install only.** After changing anything, press **reload** on the
extension's card; loading it again just creates a duplicate. Details are in
[extension/README.md](extension/README.md).

## Plugins

Third-party widget kinds plug in without forking the widget kit. A plugin ships a manifest; the
app loads manifests from an allowlist fixed at build time (`VITE_KEDU_PLUGINS`) and renders
plugin widgets in a sandboxed iframe (`sandbox="allow-scripts"`). The concept/widget spec and
the manifest are described by JSON Schemas (`docs/plugin-api/concept.schema.json`,
`docs/plugin-api/manifest.schema.json`), and `docs/plugin-api/example/` is a working plugin. See
[docs/plugin-api/README.md](docs/plugin-api/README.md).

## Configuration

Copy `.env.example` to `.env` (gitignored) and fill in what you use. Every knob is documented
in `.env.example`; the groups are:

- **LLM backends.** `KEDU_BACKEND`, `KEDU_BASE_URL`, `KEDU_MODEL`, `KEDU_API_KEY`, and
  `KEDU_ALLOW_CLOUD` (required for `gemini`/`openai`, as a cost guard); the `vllm` backend's
  `VLLM_BASE_URL`, `VLLM_MODEL`, `VLLM_BRAIN_MODEL`; the agent brain's `NEMOTRON_BASE_URL` and
  `NEMOTRON_MODEL`.
- **Performance tuning.** `KEDU_CONCURRENCY`, `KEDU_MAX_TOKENS`, `KEDU_TIMEOUT` for the client,
  and `VLLM_TIMEOUT`, `VLLM_MAX_NUM_SEQS`, `VLLM_KV_CACHE_QUANT` for `scripts/serve-vllm.sh`.
- **Session.** `AGENT_HANDLE`.
- **Supabase.** `SUPABASE_URL`, `SUPABASE_PROJECT_REF`, `SUPABASE_PUBLISHABLE_KEY`,
  `SUPABASE_SECRET_KEY`, `SUPABASE_PASSWORD`, `SUPABASE_JWKS_URL`, `SUPABASE_DB_URL`.
- **Keyframe storage.** `KEDU_FRAMES_BUCKET`, `KEDU_FRAME_REMOTE`, `KEDU_FRAME_FETCH_TIMEOUT`,
  `KEDU_FRAME_CACHE_DIR`, `KEDU_RECOVER_FRAMES`, `KEDU_RECOVER_TIMEOUT`. Values must be unquoted.
- **Saved widgets.** `KEDU_SAVE_WIDGETS`, `KEDU_SAVE_NOTEBOOKS`.
- **Cloud inference.** `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`; `HF_TOKEN` for gated model
  downloads; `APIFY_USER_ID` for YouTube discovery.
- **Bring your own.** `KEDU_BYO`, `KEDU_BYOK_SECRET` (the sole BYOK encryption key, at least
  32 chars; generate with `openssl rand -base64 32`; no fallback to `SUPABASE_SECRET_KEY`),
  `KEDU_SIWC`, `KEDU_SIWC_TIMEOUT`.
- **Roles.** `KEDU_ADMINS`, `KEDU_TEAM`.
- **Transcript collection.** `KEDU_TRANSCRIPT_URL`, `KEDU_TRANSCRIPT_KEY`.
- **Curated catalog.** `KEDU_CATALOG_DB_URL`.
- **Local inference for the extension.** `KEDU_LMSTUDIO_URL`, `KEDU_OLLAMA_URL`.

Apply the Supabase schema with `supabase db push`, or run the SQL in `supabase/migrations/`.

## Running tests

```bash
uv run pytest                                   # Python suite
cd app && npm install && npm test               # app unit tests; npm install is required first
cd extension && npm install && npm test         # extension end-to-end suite (Playwright)
```

The extension suite needs a Playwright Chromium (`npx playwright install chromium`);
`KEDU_LIVE=1 npm test` also exercises a running stack and real inference. Behavior that depends
on browser chrome (side panel open and close, user gestures) cannot run headlessly; see
`node extension/tests/brave-probe.mjs` in [AGENTS.md](AGENTS.md).

`tests/test_frame_resolver.py::ResolveFrameTests::test_read_only_directory_falls_back_to_the_cache_dir` fails
when run as root, because root ignores directory permissions. Run the suite as a normal user.

## Building

```bash
cd app && npx vite build
```

The build excludes cached frames, runtime state (`user_concepts*.json`, `flags.json`),
dotfiles, logs, and locks from `data/`.

## Deploying

[docs/DEPLOY_ON_SERVER.md](docs/DEPLOY_ON_SERVER.md) is a complete guide for a Linux server with
nginx, OpenRouter for inference, and Supabase. Note that `data/` holds saved widgets and flags
and must persist across deploys.

## Containment

The reasoning step, the part that reads untrusted frames, can run inside a sandbox with an
egress allowlist and an audit log, so a lecture cannot make the agent leak. Two implementations
of the same guarantee:

- [`claw-agent/`](claw-agent/): an OpenShell policy for a machine with that runtime;
- [`deploy/containment/`](deploy/containment/): Docker plus a filtering proxy for a cloud box.

Off by default. `KEDU_CONTAINED=1` runs the analyze step in the cloud sandbox; the video download
stays host-side either way, since YouTube's rotating CDN can't be allowlisted. The enforcement
matrix, residual risks, and allowlist verification commands are in
[docs/SECURITY.md](docs/SECURITY.md#containment-and-egress).

## Data provenance

- Inputs are public YouTube lectures processed with `yt-dlp`.
- `data/<videoId>/` holds derived transcripts, keyframes, chapters, and concept specs, not source
  videos. Keyframe jpgs are gitignored; the durable copy is a private Supabase Storage bucket
  indexed by `public.frames`, and `scripts/backfill_frames.py` uploads any that predate it.
- Concept specs are generated from keyframes and transcript windows by the configured
  vision-language model.
- The catalog mirrors two curated lists. HackerTube data is licensed ODC-BY 1.0 (attribution:
  `HackerTube data by @karpathy, from the open-index/hacker-news archive`, from
  hackertube.org). TristanTube's channels and blurbs come from Tristan Hume's YouTube tier list
  (thume.ca); its license is unspecified, so it is used with attribution.
- Community seed profiles and vote counts are synthetic; they contain no real user data.

## Contributing

See [AGENTS.md](AGENTS.md) for the contributor and agent guide.

Inference supported by [bf16.ai](https://bf16.ai) (1M-context uncensored LLM API · Zero Data Retention).

## License

The code is released under the [MIT License](LICENSE). The license covers the code only. Lecture
content, including videos, transcripts, and keyframes derived from them, belongs to its creators.
Catalog data keeps its own terms: HackerTube data is ODC-BY.
