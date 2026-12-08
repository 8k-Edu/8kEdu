# Agent guide

Conventions for anyone (human or agent) working in this repo.

## What this is

8kEdu turns a YouTube lecture into interactive widgets. `ingest.py` downloads a lecture and
samples keyframes, `analyze.py` reads them with a vision model into concept specs, and
`serve.py` serves widget requests to the dashboard (`app/`) and the browser extension
(`extension/`). `agent/` is the autonomous loop that discovers and processes lectures.

## Layout

| Path | What lives there |
|---|---|
| `serve.py`, `ingest.py`, `analyze.py` | the pipeline: API, download/keyframes, vision backends and spec generation |
| `agent/` | autonomous loop, curator, API, storage, database |
| `devtools/` | development-only tooling (never deployed, never packaged in the extension) |
| `app/` | React dashboard; the widget kit lives here |
| `extension/` | Chrome/Brave side panel and popup — see `extension/README.md` |
| `supabase/` | schema and migrations |
| `data/` | processed lectures (a committed sample; the rest is regenerated) |
| `tests/` | Python suite |
| `docs/` | recursive-intelligence design, deploy notes, perf report |

## Run and verify

```bash
uv sync && uv run pytest          # Python suite
uv run ty check                   # Python types (strict; CI-enforced)
(cd app && npm run typecheck)     # app types (strict; CI-enforced)
(cd app && npm run lint)          # app type-aware lint (CI-enforced)
(cd extension && npm run typecheck)  # extension types (strict; CI-enforced)
(cd extension && npm run lint)    # extension type-aware lint (CI-enforced)
./run.sh                          # whole stack: serve :8756, agent API, dashboard :5174
./run.sh --stop                   # stop it; --loop adds the 60s heartbeat
cd extension && npm test          # extension suite, hermetic, ~8s
node extension/tests/brave-probe.mjs   # real browser: side panel, gestures, native closes
supabase start && scripts/verify-migrations.sh   # migrations apply + RLS/grants (CI-enforced)
```

`.env` holds backend config; see `.env.example` for every knob. `run.sh` sources `.env` after
the inherited environment, so an uncommented value there overrides a command-line prefix.

Done means the relevant suite passes. Behavior that depends on browser chrome — side panel
open and close, user gestures, native closes — cannot be exercised headlessly; confirm it with
`brave-probe.mjs` before calling it fixed.

## Working here

Branch off `dev`, use conventional commit messages, open a PR into `dev`, merge it (merge
commit) and delete the branch. Keep one concern per PR. `dev` is integration: `main` is
production and deploys on merge, so promote with a PR `dev` → `main` once `dev` is verified.

## Keep it lean

This repo is public and meant to stay small. Never commit: agent-workflow artifacts (plans and
specs written by skills), editor or OS junk (`.DS_Store`), demo assets once their demo has
passed, or generated data beyond the committed sample. When a demo is over, delete it rather
than archiving it.

## Code comments

Let the code speak for itself. Do **not** write comments that describe *what* the
code does — clear names, small functions, and obvious structure should make that
unnecessary. If a comment is restating the line below it, delete it and, if the code
wasn't clear enough on its own, improve the code instead (rename, extract, simplify).

Only add a comment when it captures something you genuinely cannot read from the code:

- **why** a non-obvious choice was made — a workaround, an ordering constraint, a
  perf tradeoff, a deliberate deviation from the obvious approach
- an **external gotcha** — an API quirk, a service limit, a spec/RFC reference
- a **pointer** to related code when the connection isn't visible locally
  (e.g. `see agent/db.py cache_get`)

Keep them short. Prefer one line. A paragraph of narration above a function is a
smell — move the durable parts into a docstring and cut the rest.

This applies to every language here: Python, JS/JSX, SQL, shell.

## Extension development is one command

The extension (`extension/`) has no build step, and its dev loop must stay a single command:

```bash
cd extension && npm install   # once, after a clone
npm run dev                   # every session
```

`npm run dev` loads the extension into a Chromium browser and reloads it on save, via `web-ext`
(details and the reload caveats live in `extension/README.md`). Keep it that way:

- **No required setup beyond install.** The browser binary comes from each developer's own
  `~/.web-ext-config.mjs` or a `WEB_EXT_*` variable — never from a committed path, so no
  teammate is forced onto one browser.
- **If a build step ever becomes necessary, it happens inside `npm run dev`.** The command stays
  the only thing anyone types.
- **Don't split the loop.** No "start the watcher, then start the browser" two-step, and no
  per-command environment. `dev:fresh` exists only as a profile variant of `dev`.

## Gotchas

- Never undo a scratch edit with `git checkout -- <file>` on a file that has uncommitted work:
  it reverts to the last commit and silently discards it. Copy the file aside, make the edit,
  then restore from the copy.
- When two surfaces must stay in sync, they share the logic instead of duplicating it
  (`extension/src/config.js` for the popup and panel; one `leaveTheater` for both close paths).
  If two places have to match, extract the match.
