# 8kEdu — lectures you can touch

![8kEdu](app/public/assets/8kEdu_banner.png)

8kEdu turns a YouTube lecture into an interactive learning dashboard. It finds teachable moments, generates editable widgets, and learns from earlier lectures so later runs need less model work.

## Demo

| | |
|---|---|
| **Team** | Team 8kEdu |
| **Track** | Recursive Intelligence |
| **Loom video** | https://www.loom.com/share/cc3035fd7be945d3a884611ac7e5abff |
| **Live app** | https://dev.perspectivity.co/8kedu/ |
| **Repository** | https://github.com/8k-Edu/8kEdu |
| **App** | `/` lesson · `?view=graph` recursive memory · `?view=agent` agent activity |

## What it does

- Converts lecture transcripts and keyframes into interactive concepts.
- Synchronizes widgets, chapters, and transcript passages with the video.
- Renders matrices, attention, softmax, plots, and Python notebooks.
- Lets learners create, remix, share, and export interactive moments.
- Runs an autonomous heartbeat that discovers, processes, and sequences lessons.
- Reuses a persistent concept graph across teachers and videos.

## Recursive intelligence

Each analyzed lecture adds concepts, prerequisites, widget patterns, and validated examples to shared memory. The next run retrieves that knowledge before deciding which frames still need vision-model analysis.

The executed paired experiment seeds memory only with Karpathy, then processes the same 64 held-out VisualAI frames twice. Warm memory cuts actual Nemotron calls from 64 to 8 and elapsed time from 553.1 to 64.7 seconds.

The dashboard at `?view=graph` shows the learning curve, eight-video source library, 71-concept graph, cold/warm traces, recall, and retrieval precision. Self-attention now contains 23 grounded moments across four videos and teachers. See the [recursive experiment plan](docs/RECURSIVE.md) for the protocol and evidence.

Reproduce the isolated pair with:

```bash
KEDU_MAX_TOKENS=1024 KEDU_CONCURRENCY=4 uv run python -m agent.paired \
  --backend vllm --max-px 512
```

Rebuild the post-experiment eight-video source library from the committed concept specs with:

```bash
uv run python scripts/expand_recursive_demo.py
```

## Project summary

YouTube contains exceptional teaching, but video is passive: learners can watch an instructor manipulate a model without touching it. Rebuilding those interactions by hand for every lecture does not scale.

8kEdu watches a lecture through its transcript and keyframes, identifies teachable moments, and turns them into live widgets beside the player. Learners can change parameters, run Python, remix an artifact, or export selected moments.

An autonomous agent discovers and processes lectures, while a curator grows a reusable library. Nemotron produces structured concept specs; a deterministic React widget kit renders them. Supabase stores shared artifacts and learner state; widgets a learner generates in the player are kept on the API host in `data/<video_id>/user_concepts.json` and rejoin that video's timeline for everyone who watches it next.

The recursive layer connects equivalent concepts across teachers. Later runs reuse validated widgets and spend model calls only on uncertain frames, improving the content pipeline over time.

8kEdu is for students who learn by doing, teachers assembling interactive lessons, and creators who want one lecture to become a reusable learning experience.

## Architecture

```mermaid
flowchart LR
  V["YouTube lecture"] --> A["8kEdu agent"]
  A --> I["Transcript + keyframes"]
  I --> N["Nemotron analysis"]
  I --> F[("Supabase keyframe storage")]
  N --> M[("Supabase concept memory")]
  M --> W["React widget dashboard"]
  W --> L["Learner activity"]
  L -. "next heartbeat" .-> A
  M -. "retrieve before analyzing" .-> N
  F -. "pull on local miss" .-> N
  O["OpenShell containment"] -. "policy boundary" .-> A
```

`ingest.py` extracts transcripts, chapters, and keyframes, and publishes the keyframes to a private Supabase Storage bucket so they outlive the machine that ran it. `analyze.py` converts frames into structured concept specs, pulling a frame from that bucket when it isn't on local disk. `app/` renders the video, timeline, widgets, agent activity, and recursive graph.

## Run the dashboard locally

Requirements: Node 22.19+, Python 3.12, [`uv`](https://docs.astral.sh/uv/), and `ffmpeg`.

```bash
git clone https://github.com/8k-Edu/8kEdu.git
cd 8kEdu
uv sync
cd app && npm install && npm run dev
```

The repository ships prepared demo data, so every reading surface works with **no model calls
and no backend** — only minting a new widget needs one.

Vite picks its host from the branch, because both can be running at once:

| branch | url |
|---|---|
| `dev` | `http://dev.localhost:5174/` |
| anything else | `http://localhost:5173/` |

`*.localhost` resolves to loopback in modern browsers, so there is nothing to add to
`/etc/hosts`. The banner Vite prints on boot tells you which one you got.

To bring up everything — widget API, agent API, and the frontend:

```bash
./run.sh            # add --loop for the autonomous heartbeat
./run.sh --stop     # stop it all
```

That puts the widget API on `:8756` and the agent API on `:8787`. Logs land in
`/tmp/8kedu-logs/`.

> `run.sh` sources `.env` *after* the environment it inherits, so `KEDU_BACKEND=…` on the
> command line loses to the value in the file. Edit `.env`, or run `serve.py` on its own.

### The surfaces

| url | what it is |
|---|---|
| `/?v=<videoId>` | the lab — player, timeline, live widgets, point-at-the-screen |
| `/?v=<videoId>&t=<seconds>` | the lab, opened at a moment; append `#s=<spec>` to preselect a widget |
| `/?view=study&v=<videoId>` | the lecture read end to end, widgets inline, timestamps that seek |
| `/?view=explore` | the lecture feed |
| `/?view=concept&c=<slug>` | one concept across every teacher who covers it |
| `/?view=graph` | recursive memory: learning curve, concept graph, cold/warm traces |
| `/?view=agent` | live agent activity |
| `/?view=embed#s=<spec>` | one widget, no chrome — what the extension's panel embeds |

## Run the Chrome extension

The extension makes any YouTube lecture touchable without ingesting it first: a content script
reads the frame straight off the player, so nothing needs downloading. See
[`extension/README.md`](extension/README.md) for how the pieces fit.

1. Start the widget API: `uv run serve.py --port 8756` (add `--backend <name>` to pin one).
2. Open `chrome://extensions` and turn on **Developer mode**.
3. **Load unpacked** → select the `extension/` directory.
4. Open any YouTube lecture — a bar appears under the player.
5. Click the toolbar icon. Under **Where widgets are made** pick a source — **local** runs on
   your own machine, **your own** spends your ChatGPT plan or API key, **8kEdu** spends credits.
   The Server line names the model it reached.

The extension defaults the dashboard to `http://localhost:5174`, which is the `dev` branch's
port. On any other branch Vite serves **5173** (see the table above), so set the dashboard URL
under **Advanced** in the popup — otherwise "Open the dashboard" lands on a dead port.

**Load unpacked is a first install only.** After changing anything, press the **⟳ reload** icon
on the extension's card — loading it again just creates a duplicate. Content-script changes also
need the YouTube tab refreshed, because the old script stays injected in tabs already open.

Local mode expects `serve.py` on `:8756` and the dashboard on `:5174`; both come up with
`./run.sh`. The **Engine** and **Model** dropdowns list whatever that server can reach —
`GET /api/engines` reports it — so you can send a frame to the local default, LM Studio, a
custom endpoint or OpenRouter without restarting anything.

```bash
cd extension && npm install && npx playwright install chromium
npm test            # 9 end-to-end tests against the real extension
KEDU_LIVE=1 npm test   # also exercise a running stack and real inference
```

## Process a lecture

```bash
uv run ingest.py "https://www.youtube.com/watch?v=<id>"
uv run analyze.py --backend vllm --video <id>
uv run serve.py --backend vllm
```

Supported analysis backends include `mlx`, `lmstudio`, `vllm`, `openai`, `gemini`, and `openrouter`. Local inference is the default. In the lesson header, a signed-in account can switch to credit-metered OpenRouter or enter their own key; BYOK keys remain only in the running API process and are never persisted.

### Saved widgets

A widget minted from the video — by pointing at a region or asking in words — is written to
`data/<video_id>/user_concepts.json` on the API host and merged over the pipeline's
`concepts.json` when anyone loads that video. Signed-out visitors save under a shared `guest`
owner; a signed-in account owns what it saves, and only its owner can supersede it.

`KEDU_TEAM` lists the accounts allowed to change runtime behaviour through `/api/flags`, as
addresses or a whole domain written `@example.com` —
currently `guest_saves`, which turns guest persistence on and off without a redeploy. Being
signed in is not enough: Supabase sign-up is open, so authorization is the server's own
allowlist. `KEDU_SAVE_WIDGETS=0` disables persistence entirely, and notebook widgets are
excluded by default because their Python executes when the widget opens (`KEDU_SAVE_NOTEBOOKS=1`
opts in).

### Serving Nemotron on Apple Silicon (vLLM)

One model — Nemotron-3-Nano-Omni — does vision (reads keyframes), reasoning, and the agent's decisions. We serve the 4-bit MLX build with [`vllm-mlx`](https://pypi.org/project/vllm-mlx/) (OpenAI-compatible), so both the analysis pipeline and the agent brain point at one endpoint on `:8000`.

```bash
uv tool install vllm-mlx
# One-time: fix mlx_vlm loading the 4bit audio tower (see note below)
uv run python scripts/patch-vllm-nemotron-audio.py
# Serve vision + reasoning on :8000
./scripts/serve-vllm.sh
```

> **Note — audio-tower patch.** mlx-community's 4-bit conversion stores the Omni audio (`sound_encoder`) conv weights in MLX layout, but `mlx_vlm`'s loader assumes PyTorch layout and re-transposes them, crashing at load (`Expected shape (256, 3, 3, 1) but received (256, 3, 1, 3)`). 8kEdu uses only the vision + text towers; `scripts/patch-vllm-nemotron-audio.py` makes that transpose a no-op so the model loads. It is idempotent — re-run it after `uv tool upgrade vllm-mlx`. LM Studio (`--backend lmstudio`, `:1234`) remains a drop-in fallback that serves the same model via GGUF.

> **Alternative — native vllm-metal.** `scripts/serve-vllm-metal.sh` serves on [vllm-project/vllm-metal](https://github.com/vllm-project/vllm-metal) — upstream vLLM with a Metal backend and real **PagedAttention**. It doesn't support Nemotron-Omni's MoE, so it runs Qwen3-VL-4B (vision, `:8000`) + DeepSeek-R1-Distill-Qwen-7B (brain, `:8001`); set `VLLM_MODEL=qwen3-vl-4b`, `NEMOTRON_MODEL=deepseek-r1-distill-qwen-7b`, `NEMOTRON_BASE_URL=…:8001`. See [`docs/perf.html`](docs/perf.html) for what PagedAttention buys (concurrency 1.0×→9.8×, ×8 batching sweep).

## Configuration

Copy `.env.example` to `.env`. The main settings are:

```bash
SUPABASE_DB_URL="postgresql://..."
SUPABASE_URL="https://<project>.supabase.co"
SUPABASE_SECRET_KEY="sb_secret_..."
SUPABASE_PUBLISHABLE_KEY="sb_publishable_..."
APIFY_API_TOKEN="apify_api_..."

# Local inference — vLLM (Apple Silicon MLX), one endpoint for vision + brain
KEDU_BACKEND="vllm"
VLLM_BASE_URL="http://localhost:8000/v1"
VLLM_MODEL="mlx-community/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-4bit"
NEMOTRON_BASE_URL="http://localhost:8000/v1"
NEMOTRON_MODEL="mlx-community/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-4bit"
KEDU_TIMEOUT="240"

# LM Studio fallback (serves the same model over GGUF on :1234)
# KEDU_BACKEND="lmstudio"
# KEDU_BASE_URL="http://localhost:1234/v1"
# KEDU_MODEL="nvidia/nemotron-3-nano-omni"

AGENT_HANDLE="demo"
```

Apply the Supabase schema with `supabase db push` or run the SQL files in `supabase/migrations/`. Secrets stay in the gitignored root `.env`.

## Containment

The agent can run inside an OpenShell sandbox with allowlisted services and audit-logged egress. The policy and reproducible demos live in [`claw-agent/`](claw-agent/).

```bash
nemoclaw scoutclaw policy-add 8kedu --from-file claw-agent/policies/8kedu.yaml --yes
bash claw-agent/contain_demo.sh
bash claw-agent/contained_agent_demo.sh
```

## Data provenance

- Demo inputs are public YouTube lectures processed with `yt-dlp`.
- `data/<videoId>/` stores derived transcripts, keyframes, chapters, and concept specs—not source videos. Keyframe jpgs are gitignored; the durable copy is a private Supabase Storage bucket, indexed by `public.frames`, and `scripts/backfill_frames.py` uploads any that predate that.
- Concept specs are generated from keyframes and transcript windows by the configured vision-language model.
- Community seed profiles and vote counts are synthetic; they contain no real user data.
- Curator results come from public videos discovered at runtime and are cached for reuse.

## Current scope and next

Experiment `p20260719a` is a fresh executed pair: identical model, prompt hash, 64-frame target, image settings, token budget, temperature, and concurrency. Only Karpathy memory differs between conditions.

Known-concept recall and retrieval precision are both 100%; overall cold-concept recall is 66.7%. Next, we plan to adapt retrieved specs to each teacher's visuals, connect mastery to sequencing, and expand multi-user identity.

## Team

| Name | Role | Contact |
|---|---|---|
| Andy Khan | Agent loop, analysis engine, frontend, containment | support@perspectivity.co |
| Nickolas Scipione | Performance, observability, database and infrastructure | github.com/nickscip |

## Repository layout

```text
ingest.py                 video, transcript, chapter, and frame extraction
analyze.py                concept analysis and recursive-memory updates
serve.py                  live widget API
agent/                    heartbeat, curator, API, persistence, and keyframe storage
app/src/                  React dashboard and widget kit
extension/                Chrome extension: capture a frame from the learner's own player
claw-agent/               OpenShell policy and containment demos
data/<videoId>/           derived demo artifacts
docs/RECURSIVE.md         the paired cold/warm experiment behind the recursive claims
docs/archive/             hackathon-era notes, kept for provenance
supabase/migrations/      database schema
```
