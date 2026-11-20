# 8kEdu — lectures you can touch

![8kEdu](app/public/assets/8kEdu_banner.png)

8kEdu turns a YouTube lecture into an interactive learning dashboard. It finds teachable moments, generates editable widgets beside the player, and reuses concepts across lectures so later runs need less model work.

## What it does

- Converts lecture transcripts and keyframes into interactive concepts.
- Synchronizes widgets, chapters, and transcript passages with the video.
- Renders matrices, attention, softmax, plots, and Python notebooks learners can edit.
- Lets learners create, remix, share, and export interactive moments.
- Runs an autonomous heartbeat that discovers, processes, and sequences lectures.
- Reuses a persistent concept graph across teachers and videos.

## Recursive intelligence

Each analyzed lecture adds concepts, prerequisites, widget patterns, and validated examples to a shared graph. Processing a new lecture retrieves known concepts before spending a model call on them, so the agent covers the same ground faster and more consistently. In the recorded paired experiment, warm memory cut model calls on held-out frames from 64 to 8. The design and data model are in [docs/RECURSIVE.md](docs/RECURSIVE.md).

## Architecture

```mermaid
flowchart LR
  V["YouTube lecture"] --> A["8kEdu agent"]
  A --> I["Transcript + keyframes"]
  I --> N["Vision + reasoning model"]
  I --> F[("Supabase keyframe storage")]
  N --> M[("Concept memory")]
  M --> W["React widget dashboard"]
  W --> L["Learner activity"]
  L -. "next heartbeat" .-> A
  M -. "retrieve before analyzing" .-> N
  F -. "pull on local miss" .-> N
  O["Egress sandbox"] -. "policy boundary" .-> A
```

`ingest.py` extracts transcripts, chapters, and keyframes, and publishes the keyframes to a private Supabase Storage bucket so they outlive the machine that ran it. `analyze.py` converts frames into structured concept specs, pulling a frame from that bucket when it isn't on local disk. `app/` renders the video, timeline, widgets, agent activity, and concept graph. The browser extension (`extension/`) mints widgets from a lecture in place.

## Quick start

Requirements: Node 22.19+, Python 3.12, [`uv`](https://docs.astral.sh/uv/), and `ffmpeg`.

```bash
git clone https://github.com/8k-Edu/8kEdu.git
cd 8kEdu
uv sync
cd app && npm install && npm run dev
```

Open `http://localhost:5173`. One prepared lecture ships (`kCc8FmEb1nY`), so the lesson and graph work without new model calls; ingest your own with the steps below.

To start the API, widget service, frontend, and autonomous loops together:

```bash
./run.sh --loop
```

Then:

- `http://localhost:5173/` — interactive lesson
- `http://localhost:5173/?view=graph` — concept graph and processing history
- `http://localhost:5173/?view=agent` — live agent activity

## Process a lecture

```bash
uv run ingest.py "https://www.youtube.com/watch?v=<id>"
uv run analyze.py --backend vllm --video <id>
uv run serve.py --backend vllm
```

Supported analysis backends: `mlx`, `lmstudio`, `vllm`, `openai`, `gemini`, `openrouter`. Local inference is the default. In the lesson header a signed-in account can switch to credit-metered OpenRouter or enter its own key; BYOK keys live only in the running API process and are never persisted.

### Saved widgets

A widget minted from the video — by pointing at a region or asking in words — is written to `data/<video_id>/user_concepts.json` on the API host and merged over the pipeline's `concepts.json` when anyone loads that video. Signed-out visitors save under a shared `guest` owner; a signed-in account owns what it saves, and only its owner can supersede it.

`KEDU_TEAM` lists accounts allowed to change runtime behaviour through `/api/flags` — addresses, or a whole domain written `@example.com`. Sign-in is not enough: sign-up is open, so authorization is this server-side allowlist. `KEDU_SAVE_WIDGETS=0` disables persistence; notebook widgets are excluded by default because their Python runs when the widget opens (`KEDU_SAVE_NOTEBOOKS=1` opts in).

### Serving a local model on Apple Silicon

One model can do vision, reasoning, and the agent's decisions. `scripts/serve-vllm.sh` serves the 4-bit MLX build of Nemotron-3-Nano-Omni with [`vllm-mlx`](https://pypi.org/project/vllm-mlx/) (OpenAI-compatible), so both the pipeline and the agent point at one endpoint on `:8000`.

```bash
uv tool install vllm-mlx
uv run python scripts/patch-vllm-nemotron-audio.py   # one-time, see below
./scripts/serve-vllm.sh
```

> **Audio-tower patch.** The 4-bit Omni conversion stores the audio (`sound_encoder`) conv weights in MLX layout, but `mlx_vlm`'s loader assumes PyTorch layout and re-transposes them, crashing at load. 8kEdu uses only the vision and text towers, and the patch makes that transpose a no-op. It is idempotent — re-run it after `uv tool upgrade vllm-mlx`. LM Studio (`--backend lmstudio`, `:1234`) serves the same model over GGUF as a drop-in fallback.

> **Native vllm-metal.** `scripts/serve-vllm-metal.sh` uses [vllm-project/vllm-metal](https://github.com/vllm-project/vllm-metal) — upstream vLLM with a Metal backend and PagedAttention. It doesn't support Nemotron-Omni's MoE, so it runs Qwen3-VL-4B (vision, `:8000`) plus DeepSeek-R1-Distill-Qwen-7B (brain, `:8001`); set `VLLM_MODEL=qwen3-vl-4b`, `NEMOTRON_MODEL=deepseek-r1-distill-qwen-7b`, `NEMOTRON_BASE_URL=…:8001`. [`docs/perf.html`](docs/perf.html) has the PagedAttention measurements.

## The Chrome extension

The extension makes any YouTube lecture touchable without ingesting it first: a content script
reads the frame straight off the player, so nothing needs downloading.

1. Start the widget API: `uv run serve.py --port 8756`.
2. `chrome://extensions` → **Developer mode** → **Load unpacked** → the `extension/` directory.
3. Open a lecture. A bar appears under the player; the toolbar icon and the side panel both
   carry the same settings.

Under **Where widgets are made** there are three answers, and each carries its own auth:

| source | runs on | pays |
|---|---|---|
| local | your machine — LM Studio, Ollama, or whatever the server was started on | nothing |
| your own | your ChatGPT plan, or an API key you paste | you, directly |
| 8kEdu | the 8kEdu server | credits on your account |

Sign in with ChatGPT is the account for the whole product, and it runs through the *local*
server whatever source is selected — its OAuth redirect must be HTTP loopback on `127.0.0.1`,
so it cannot complete anywhere else. Plans and keys are held in that process's memory only,
never written to disk. Set `KEDU_BYO=0` on any server that is not the learner's own machine.

**Load unpacked is a first install only.** After changing anything, press **⟳ reload** on the
extension's card; loading it again just creates a duplicate.

```bash
cd extension && npm install && npx playwright install chromium
npm test                # end-to-end tests against the real extension
KEDU_LIVE=1 npm test    # also exercise a running stack and real inference
```

## Configuration

Copy `.env.example` to `.env`. The main settings:

```bash
SUPABASE_DB_URL="postgresql://..."
SUPABASE_URL="https://<project>.supabase.co"
SUPABASE_SECRET_KEY="sb_secret_..."
SUPABASE_PUBLISHABLE_KEY="sb_publishable_..."
APIFY_API_TOKEN="apify_api_..."

# Local inference — one endpoint for vision and brain
KEDU_BACKEND="vllm"
VLLM_BASE_URL="http://localhost:8000/v1"
VLLM_MODEL="mlx-community/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-4bit"
NEMOTRON_BASE_URL="http://localhost:8000/v1"
NEMOTRON_MODEL="mlx-community/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-4bit"
KEDU_TIMEOUT="240"

# LM Studio fallback (same model over GGUF on :1234)
# KEDU_BACKEND="lmstudio"

AGENT_HANDLE="demo"
```

Apply the Supabase schema with `supabase db push`, or run the SQL in `supabase/migrations/`. Secrets stay in the gitignored root `.env`.

## Containment

The reasoning step — the part that reads untrusted frames — can run inside a sandbox with an egress allowlist and an audit log, so a lecture cannot make the agent leak. Two implementations of the same guarantee:

- [`claw-agent/`](claw-agent/) — an OpenShell policy for a machine with that runtime;
- [`deploy/containment/`](deploy/containment/) — Docker plus a filtering proxy for a cloud box.

Off by default. `KEDU_CONTAINED=1` runs the analyze step in the cloud sandbox; the video download stays host-side either way, since YouTube's rotating CDN can't be allowlisted.

## Data provenance

- Inputs are public YouTube lectures processed with `yt-dlp`.
- `data/<videoId>/` holds derived transcripts, keyframes, chapters, and concept specs — not source videos. Keyframe jpgs are gitignored; the durable copy is a private Supabase Storage bucket indexed by `public.frames`, and `scripts/backfill_frames.py` uploads any that predate it.
- Concept specs are generated from keyframes and transcript windows by the configured vision-language model.
- Community seed profiles and vote counts are synthetic; they contain no real user data.

## Repository layout

```text
ingest.py                 video, transcript, chapter, and frame extraction
analyze.py                concept analysis and concept-graph updates
serve.py                  live widget API
agent/                    heartbeat, curator, API, persistence, and keyframe storage
app/src/                  React dashboard and widget kit
extension/                side panel and toolbar popup for YouTube
claw-agent/               OpenShell containment policy
deploy/containment/       Docker egress sandbox for the analyze step
data/<videoId>/           derived lecture artifacts
supabase/migrations/      database schema
docs/                     recursive-intelligence design, deploy notes, perf
```
