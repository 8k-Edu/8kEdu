# Deploy 8kEdu on a Linux server

A complete, copy-pasteable guide to run 8kEdu on a normal Linux box (Ubuntu/Debian
assumed). **No GPU or Apple hardware required** — inference runs on the cloud
(OpenRouter) via API key, so the whole app, agent brain, and curator heartbeat run
anywhere.

> macOS-only bits (Apple-Silicon `vLLM`/MLX for *free local* inference, and the
> NemoClaw/OpenShell Docker sandbox for *containment*) are intentionally not part of a
> Linux deploy — they stay on the developer machine. The `mlx-vlm` dependency is marked
> `darwin`-only, so `uv sync` skips it on Linux automatically.

---

## 0. Architecture on the server

| Process | Port | What it serves |
|---|---|---|
| `serve.py --backend openrouter` | 8756 | live widget generation (`/api/*`) |
| `agent/api.py` | 8787 | dashboards + community (`/agent/*`, `/pub/*`) |
| `agent/curator.py` (optional) | — | autonomous heartbeat that grows the library |
| `nginx` | 80/443 | static frontend + reverse-proxy to the two APIs + serves `data/` |
| Supabase | (cloud) | shared cache, learner state, community, credits |
| OpenRouter | (cloud) | the vision + reasoning model (via API key) |
| `data/` on disk | — | keyframes, transcripts, and the saved-widget store |

Everything talks to Supabase (already cloud) and OpenRouter (cloud). The server holds
no model weights.

### `data/` is stateful

Not everything durable lives in Supabase. Widgets learners generate in the player are
written to `data/<video_id>/user_concepts.json`, and the runtime flags to `data/flags.json`
(see `agent/widget_store.py`, `agent/flags.py`). That means:

- **`data/` must be writable by the `serve.py` user and must survive a redeploy.** Put it on
  a persistent volume and deploy the code beside it, not over it — a fresh checkout with an
  empty `data/` silently drops every saved widget.
- **Back it up with the same seriousness as the database.** There is no second copy: the
  `concepts` table is rebuilt *from* disk by `upsert_concepts`, not the other way round.
- **One `serve.py` process only.** The store serialises writes with an in-process lock, so a
  second worker or a second replica can lose an update. Adding `--workers` is the signal to
  move the store to Postgres; nothing outside `agent/widget_store.py` has to change.
- `user_concepts*.json` and `flags.json*` are runtime state, not source. They are gitignored,
  excluded from the frontend build, and never served as static files — reads go through
  `/api/saved-widgets`.
- Set `KEDU_TEAM` to the accounts allowed to change runtime flags. Supabase sign-up is open,
  so a signed-in stranger is not a teammate; an empty allowlist means nobody qualifies.

---

## 1. System prerequisites

```bash
sudo apt-get update
sudo apt-get install -y git curl ffmpeg nginx

# uv (Python package/venv manager)
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.local/bin/env      # or restart shell

# Node 22 (for the frontend build)
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs
```

Verify: `uv --version`, `node --version` (>=22), `ffmpeg -version`.

---

## 2. Clone + install

```bash
cd /opt
sudo git clone https://github.com/8k-Edu/8kEdu.git
sudo chown -R $USER:$USER 8kEdu
cd 8kEdu

uv sync                          # creates .venv, installs deps (mlx skipped on Linux)
cd app && npm install && cd ..
```

---

## 3. Configure `.env` (cloud inference — the important part)

Create `/opt/8kEdu/.env`. This makes the **entire agent** — vision, widget generation,
and the reasoning brain — run on OpenRouter with your API key:

```bash
# ── Supabase (shared cache + community + credits) ─────────────────────────────
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_xxx
SUPABASE_SECRET_KEY=sb_secret_xxx
SUPABASE_DB_URL=postgresql://postgres.<project-ref>:<db-password>@aws-0-us-east-1.pooler.supabase.com:5432/postgres

# ── Cloud inference via OpenRouter (NO local model needed) ────────────────────
KEDU_ALLOW_CLOUD=1                         # unlocks cloud backends (cost guard)
# KEDU_CONTAINED=1                         # run analyze in the Docker egress sandbox (needs Docker)
KEDU_BACKEND=openrouter
OPENROUTER_API_KEY=sk-or-v1-xxxxxxxx       # <-- your OpenRouter key
OPENROUTER_MODEL=google/gemini-2.5-flash   # any OpenRouter vision model

# Agent brain (decisions + curator search queries) → same OpenRouter endpoint
NEMOTRON_BASE_URL=https://openrouter.ai/api/v1
NEMOTRON_MODEL=google/gemini-2.5-flash
NEMOTRON_API_KEY=sk-or-v1-xxxxxxxx         # same key as above

# ── Session ───────────────────────────────────────────────────────────────────
AGENT_HANDLE=server

# ── Saved widgets ─────────────────────────────────────────────────────────────
KEDU_TEAM=@example.com                     # accounts allowed to change /api/flags
                                           # (addresses, or a whole domain as @example.com)
# KEDU_SAVE_WIDGETS=0                      # stop persisting generated widgets entirely
# KEDU_SAVE_NOTEBOOKS=1                    # share notebooks too — off by default, see §0

# ── Analyze your own video ────────────────────────────────────────────────────
# KEDU_INGEST_PER_DAY=2                    # free analyses (link or upload) per account per UTC day
# KEDU_UPLOAD_MAX_MB=500                   # largest accepted upload
# KEDU_ADMINS=you@example.com              # admins are not counted against the daily limit
```

### Sign-in for "Analyze your own video"

Analyzing a video, and any widget request on a cloud `--backend`, needs a real account.
Anonymous Supabase sessions are refused, because anyone can mint them. Learners sign in with
Google or an emailed link; the link also creates the account. Both are switched on in the
Supabase dashboard, not in this repo:

1. **Authentication → URL Configuration.** Set the Site URL to the hosted app, e.g.
   `https://your.domain/8kedu/`, and add it to the Redirect URLs. Each sign-in returns to the
   page that started it, so the URL must match.
2. **Authentication → Sign In / Providers → Google.** Enable it, then paste the client ID and
   secret of a Google Cloud OAuth client whose authorized redirect URI is
   `https://<project-ref>.supabase.co/auth/v1/callback`.
3. **Authentication → Sign In / Providers → Email.** Keep sign-ups enabled so the emailed link
   can create accounts.

Uploaded files land in `data/up-<12 hex>/`. The nginx rules below only match 11-character
YouTube ids, and the build leaves `up-*` directories out of `dist/`, so uploads are served only
through `serve.py` (`/api/upload/<id>/…`). That route checks no owner, because a `<video>`
element cannot send a bearer token. The id is unguessable: it is a hash of the uploader and
the file. If nginx has a client body limit, raise `client_max_body_size` to at least
`KEDU_UPLOAD_MAX_MB` on `/api/upload`.

`supabase/config.toml` mirrors this for a local `supabase start`. It reads
`SUPABASE_AUTH_EXTERNAL_GOOGLE_CLIENT_ID` and `SUPABASE_AUTH_EXTERNAL_GOOGLE_SECRET` from the
environment, and stays disabled until you set them.

> **How it works:** `serve.py`/`analyze.py` read `KEDU_BACKEND=openrouter` +
> `OPENROUTER_API_KEY`; `agent/brain.py` (the agent's reasoning) reads
> `NEMOTRON_BASE_URL`/`NEMOTRON_MODEL`/`NEMOTRON_API_KEY`. Point all of them at
> OpenRouter and there is zero local-model dependency. `.env` is gitignored — never
> commit it.

**Rotate the key** if it was ever shared in plaintext.

---

## 4. Database

The schema lives in `supabase/migrations/`. Applying it is a separate, manual step: nothing in
CI or the deploy writes to the database, so a migration reaches production only when you run
`supabase db push` yourself. Do that **before** the code that needs it reaches `main`.

```bash
supabase link --project-ref <project-ref>
supabase db push
```

`supabase db push` applies each file in `supabase/migrations/` in lexical order and records the
version in `supabase_migrations.schema_migrations`. Two gates depend on that table:

- **CI** (`Migrations` job) starts a fresh local Supabase stack, applies every migration from an
  empty database, then runs `scripts/verify-migrations.sh`. It fails if a migration does not
  apply, if a file is missing from the history table, or if the resulting schema loses an
  expected table/column, RLS, a policy, or the grants that keep the publishable key out of
  private tables. Add the `Migrations` check to the `dev`/`main` rulesets so it blocks merges
  like the other required contexts.
- **`scripts/deploy.sh`** runs `scripts/check-migrations.sh` before it builds anything. If any
  local migration version is absent from the server's history table, the deploy stops with the
  missing filenames and changes nothing. It never applies migrations itself. If the table does
  not exist at all, the gate cannot know what was applied: it warns loudly and continues, so a
  database that was built before this history existed is not locked out of deploying.

Applying by hand with `psql` works, but it does not write the history table, so once the table
exists the deploy gate will refuse until the version is recorded:

```bash
for f in supabase/migrations/*.sql; do psql "$SUPABASE_DB_URL" -f "$f"; done
```

```sql
-- once per file just applied, so scripts/check-migrations.sh sees it
insert into supabase_migrations.schema_migrations(version, name)
values ('<14-digit version>', '<name>') on conflict do nothing;
```

The only bypass is `KEDU_ALLOW_UNTRACKED_MIGRATIONS=1 scripts/deploy.sh`, which warns and
continues; it exists to unblock a database whose history table is behind reality, not as a
routine.

(Optional) seed credits for a demo user — cloud generation costs 1 credit each:

```sql
insert into learners(handle, credits) values ('server', 1000)
on conflict (handle) do update set credits = 1000;
```

After the video-ownership migration (`*_video_ownership.sql`), check RLS on staging with two
real accounts. As account A, this must list A's uploads and every pipeline video, and the
update against B's upload must change 0 rows:

```sql
begin;
select set_config('request.jwt.claims', '{"sub":"<A-uuid>","role":"authenticated"}', true);
set local role authenticated;
select video_id, owner, source, status from public.videos;
update public.videos set title = 'x' where video_id = '<B-upload-id>';
rollback;

set role anon;  -- must return only source = 'pipeline' rows
select video_id, source from public.videos;
reset role;
```

Repeat as B: A's uploads must be absent. An upload whose owner account was deleted stays
invisible to everyone.

---

## 5. Build the frontend

```bash
cd /opt/8kEdu/app
npm run build           # → app/dist (static site)
cd ..
```

Rebuild after any frontend change. The build uses relative API paths (`/api`, `/agent`,
`/pub`), so nginx routing (below) is all that's needed — no build-time API URL.

---

## 6. Run the backends (systemd)

Create `/etc/systemd/system/kedu-serve.service`:

```ini
[Unit]
Description=8kEdu widget API (serve.py)
After=network-online.target

[Service]
WorkingDirectory=/opt/8kEdu
ExecStart=/opt/8kEdu/.venv/bin/python serve.py --backend openrouter --port 8756
Restart=always
User=%i

[Install]
WantedBy=multi-user.target
```

Create `/etc/systemd/system/kedu-api.service`:

```ini
[Unit]
Description=8kEdu dashboard/community API (agent.api)
After=network-online.target

[Service]
WorkingDirectory=/opt/8kEdu
ExecStart=/opt/8kEdu/.venv/bin/python -m agent.api
Restart=always
User=%i

[Install]
WantedBy=multi-user.target
```

(Optional) autonomous heartbeat `/etc/systemd/system/kedu-curator.service` — the
agent growing the library on cloud inference:

```ini
[Unit]
Description=8kEdu curator heartbeat
After=network-online.target

[Service]
WorkingDirectory=/opt/8kEdu
ExecStart=/opt/8kEdu/.venv/bin/python -m agent.curator --interval 600
Restart=always
User=%i

[Install]
WantedBy=multi-user.target
```

Enable:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kedu-serve kedu-api        # add kedu-curator to run the heartbeat
sudo systemctl status kedu-serve kedu-api --no-pager
```

Both apps auto-load `/opt/8kEdu/.env`, so no `EnvironmentFile` is needed.

---

## 7. nginx reverse proxy

`/etc/nginx/sites-available/8kedu` (replace `your.domain`):

```nginx
server {
    listen 80;
    server_name your.domain;
    root /opt/8kEdu/app/dist;

    # widget generation
    location /api/   { proxy_pass http://127.0.0.1:8756; }
    # dashboards + community
    location /agent/ { proxy_pass http://127.0.0.1:8787; }
    location /pub/   { proxy_pass http://127.0.0.1:8787; }

    # per-video pipeline output (concepts/transcript/chapters/frames), served from data/
    location ~ ^/[A-Za-z0-9_-]{11}/(concepts|transcript|chapters)\.json$ {
        root /opt/8kEdu/data;
    }
    location ~ ^/[A-Za-z0-9_-]{11}/frames/ {
        root /opt/8kEdu/data;
    }

    # SPA fallback (React Router-style: everything else → index.html)
    location / { try_files $uri $uri/ /index.html; }
}
```

```bash
sudo ln -sf /etc/nginx/sites-available/8kedu /etc/nginx/sites-enabled/8kedu
sudo nginx -t && sudo systemctl reload nginx
```

TLS: `sudo apt-get install -y certbot python3-certbot-nginx && sudo certbot --nginx -d your.domain`.

### Per-video share links (`/v/<id>`)

`https://8kedu.com/v/<id>` is the public link for one lecture, and the one X posts carry.
X, Slack and the rest read link-preview tags without running JavaScript, so `serve.py` renders
this page: the built `index.html` with that video's `og:*` and `twitter:card` tags added
(`agent/video_page.py`). The SPA then opens the video named in the path.

Each build hardcodes its own asset base, so `serve.py` must know which one the visitor's host
serves. It reads `app/dist-root/index.html` by default, or `app/dist/index.html` when nginx
sends `X-Forwarded-Prefix: /8kedu`. Add one block per host, **above** the SPA catch-all.

8kedu.com (root build, `app/dist-root/`):

```nginx
    location ^~ /v/ {
        proxy_pass http://127.0.0.1:8756;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Clear any client-sent prefix, which would otherwise select the /8kedu build.
        proxy_set_header X-Forwarded-Prefix "";
    }
```

dev.perspectivity.co (subpath build, `app/dist/`). This goes before `location /8kedu/`:

```nginx
    location ^~ /8kedu/v/ {
        proxy_pass http://127.0.0.1:8756/v/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Prefix /8kedu;
    }
```

Then run `sudo nginx -t && sudo systemctl reload nginx` and check it:

```bash
curl -s https://8kedu.com/v/kCc8FmEb1nY | grep -o '<meta property="og:[a-z]*"[^>]*>'
```

The `og:url` must contain `/v/kCc8FmEb1nY`. If the SPA catch-all answers instead, the page
still returns 200 but carries no tags, and the X post verification (`agent/xpost.py`)
records `link_resolved: false`. `KEDU_PUBLIC_URL` (default `https://8kedu.com`) and
`KEDU_DEV_PUBLIC_URL` (default `https://dev.perspectivity.co/8kedu`) set the `og:url` base.
Rebuild both frontends after changing `index.html`, since `serve.py` reads the built copy.

---

## 8. Add videos (the "drop a video" content)

The web UI's "drop a video" box opens videos that are **already analyzed**. Processing a
**new** YouTube video is a server-side CLI step (ingest + analyze on cloud inference):

```bash
cd /opt/8kEdu
.venv/bin/python ingest.py "https://www.youtube.com/watch?v=<VIDEO_ID>"
.venv/bin/python analyze.py --backend openrouter --video <VIDEO_ID>
```

Output lands in `data/<VIDEO_ID>/` and the Supabase cache; the video then works in the
app (open `https://your.domain/?v=<VIDEO_ID>`). To let judges process arbitrary videos
from the browser, wire a small `/api/ingest` endpoint that shells out to these two
commands — not built yet.

> **YouTube + datacenter IPs:** `yt-dlp` from a server IP can hit bot-checks. If a
> download 403s, pass browser cookies:
> `yt-dlp --cookies /opt/8kEdu/cookies.txt ...` (export cookies.txt from a logged-in
> browser), or run ingest from a residential machine and rsync `data/<id>/` up.

---

## 9. Smoke test

```bash
curl -s http://127.0.0.1:8756/health                       # {"ok":true,"sha":"...","uptime":123.4}
curl -s http://127.0.0.1:8787/agent/health                 # same shape, agent API
curl -s http://127.0.0.1:8756/api/info                      # {"backend":"openrouter",...}
curl -s http://127.0.0.1:8787/pub/config                    # {"url":...,"anon_key":...}
curl -s "http://127.0.0.1:8787/pub/feed?sort=hot" | head    # community feed
```

Then open `https://your.domain/` — landing, gallery, `?view=community`, `?view=agent`,
`?view=graph` should all load, and the live "ask → widget" flow should generate via
OpenRouter (watch `sudo journalctl -u kedu-serve -f`).

---

## 10. Automated deploys from `dev`

`scripts/deploy.sh` is the whole manual recipe in one command, for a checkout that runs
under pm2 (`deploy/ecosystem.config.js`) and serves two builds:

| Live dir | Site | Build |
|---|---|---|
| `app/dist` | dev.perspectivity.co/8kedu | `npx vite build --outDir dist-new` (base `/8kedu/` from `vite.config.js`) |
| `app/dist-root` | 8kedu.com | `npx vite build --base / --outDir dist-root-new` |

It runs these steps and stops at the first failure:

1. Fast-forwards the checkout to the deploy branch (`origin/main` by default, `origin/dev` when `KEDU_DEPLOY_BRANCH=dev`). It refuses if the checkout is on another branch or has edits to tracked files.
2. Runs `uv sync --frozen`, and `npm ci` in `app/` when `package-lock.json` has changed.
3. Runs `scripts/check-migrations.sh`: every version in `supabase/migrations/` must be present in the server's `supabase_migrations.schema_migrations`. A missing one stops the deploy before it builds, with the filenames and no changes. If the history table itself is missing, it warns and continues. It never applies a migration; see §4.
4. Builds both sites into `app/dist-new` and `app/dist-root-new`.
5. Runs `scripts/check-build.sh` over both builds. Any dotfile, `*.log` or `*.lock`, at any depth, aborts the deploy before anything live changes. A build once shipped `data/.cloud_endpoint.json`, which held an API key.
6. Runs `scripts/backup-db.sh`, a gzipped `pg_dump` into `KEDU_BACKUP_DIR` (default `/home/projects/8kEdu/backups/db`), keeping the newest `KEDU_BACKUP_KEEP` (default 14). If `SUPABASE_DB_URL` is missing, `pg_dump` is not installed or the dump fails, the deploy stops here — still before anything live changes.
7. Swaps each new build into place with an atomic `renameat2(RENAME_EXCHANGE)`. The previous build moves to `app/dist.bak-<timestamp>` and `app/dist-root.bak-<timestamp>`.
8. Runs `pm2 restart kedu-serve kedu-api`.
9. Smoke-checks `http://127.0.0.1:8756/api/catalog/feed?limit=1` for up to 30 s.
   - **Pass:** it deletes every older `*.bak-*`, so exactly one dated build backup remains. It then records the sha in `data/.deployed-sha`.
   - **Fail:** it swaps the build backups back in and exits 1. Only the builds roll back; the database dump stays, and the code stays at the new commit with pm2 running it.

Only one deploy runs at a time, enforced by `flock` on `/tmp/kedu-deploy.lock`; a second run exits 0 without doing anything. Every step can be re-run safely.

If the merge changes the deploy scripts, the script re-executes itself, so a deploy always uses the recipe from the commit it ships.

```bash
scripts/deploy.sh --dry-run    # print the plan; fetches, locks, builds and restarts nothing
scripts/deploy.sh              # deploy now
```

### Deploy when `dev` moves

`scripts/deploy-if-changed.sh` fetches `origin/dev` and runs `deploy.sh` only when it
differs from `data/.deployed-sha`. A failed deploy does not write that file, so the next
tick tries again. The script finds `uv`, `node` (through nvm) and `pm2` itself, because
cron's `PATH` has none of them.

Install either the cron line or the systemd timer, as the user that owns the pm2
processes:

```cron
*/5 * * * * /home/projects/8kEdu/scripts/deploy-if-changed.sh >> /var/log/kedu-deploy.log 2>&1
```

```ini
# /etc/systemd/system/kedu-deploy.service
[Unit]
Description=8kEdu: deploy origin/dev when it moves

[Service]
Type=oneshot
User=root
ExecStart=/home/projects/8kEdu/scripts/deploy-if-changed.sh

# /etc/systemd/system/kedu-deploy.timer
[Unit]
Description=8kEdu: check origin/dev every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
```

`sudo systemctl daemon-reload && sudo systemctl enable --now kedu-deploy.timer`. Logs go to
`journalctl -u kedu-deploy`.

Before you enable it:

- **Check that fetch works unattended.** `git fetch origin dev` must succeed as that user without a prompt. The repo is private, so this needs a deploy key or a credential helper.
- **The first run always deploys,** because `data/.deployed-sha` does not exist yet.
- **The first successful run prunes old backups.** It deletes any older `app/dist*.bak-*`, including ones made by hand, so copy aside any you want to keep.
- **Rehearse on a copy first.** Every live-facing knob can be overridden: `KEDU_DEPLOY_ROOT`, `KEDU_DEPLOY_BRANCH`, `KEDU_PM2`, `KEDU_SMOKE_URL` and `KEDU_DEPLOY_LOCK`. For example, `KEDU_DEPLOY_ROOT=/tmp/copy KEDU_PM2="echo pm2" KEDU_SMOKE_URL=http://127.0.0.1:9/ scripts/deploy.sh` exercises the rollback without touching the live checkout.

### pm2 log rotation

pm2 writes to `~/.pm2/logs` and never rotates it, so on a long-lived box the files grow until the
disk fills. Instead, the two apps write to `/home/projects/8kEdu/logs/` (`out_file`/`error_file` in
`deploy/ecosystem.config.js`), and `deploy/logrotate-8kedu` rotates those files daily, keeps 14
compressed copies, and uses `copytruncate` because pm2 holds the descriptors open. The paths in
that file must match the checkout pm2 runs from.

Install once:

```bash
mkdir -p /home/projects/8kEdu/logs        # as the pm2 user, so it can write there
sudo cp deploy/logrotate-8kedu /etc/logrotate.d/8kedu
sudo logrotate -d /etc/logrotate.d/8kedu  # dry run: prints the plan, changes nothing
```

Ubuntu/Debian already run `logrotate.timer` daily, so no cron entry is needed.

pm2 keeps the old log paths until the processes are re-registered from the ecosystem file, and
`scripts/deploy.sh` only runs `pm2 restart`, which does not re-read `out_file`. Do this once after
the change lands:

```bash
pm2 delete kedu-serve kedu-api
pm2 start deploy/ecosystem.config.js
pm2 save
```

The old `~/.pm2/logs/kedu-*` files can then be deleted.

---

## 11. Uptime alerts

Both APIs expose a cheap, unauthenticated liveness route that touches no database, model or
disk beyond one tiny file:

| Route | Process | Payload |
|---|---|---|
| `GET /health` (also `GET /api/health`) | `serve.py` | `{"ok":true,"sha":"<deployed>","uptime":<seconds>}` |
| `GET /agent/health` | `agent/api.py` | same shape |

`sha` comes from `data/.deployed-sha`, which `scripts/deploy.sh` writes after a passing smoke
check; it is omitted until the first deploy. `uptime` is seconds since that process started.
The `/api/health` alias exists because nginx already proxies `/api/`; `/health` needs its own
proxy rule if you want it on the root host.

`.github/workflows/uptime.yml` runs every six hours (`cron: '17 */6 * * *'`) and on demand. Its
`HEALTH_URLS` list is the place to correct paths if nginx routing changes:

```text
prod-site  https://8kedu.com/api/health
prod-agent https://8kedu.com/agent/health
dev-site   https://dev.perspectivity.co/8kedu/api/health
dev-agent  https://dev.perspectivity.co/8kedu/agent/health
```

Each URL gets three retries and a 15 s timeout, and the body must parse as JSON with
`"ok": true` — a static SPA fallback returning 200 does not count as healthy. On failure the
workflow opens (or reuses) an issue titled **Production health check failing**, with the
failing URLs and a UTC timestamp. While the issue stays open no new issue is created, so an
outage does not produce an issue per run. When every URL passes again the workflow comments
on that issue and closes it.

Six hours is deliberate: billing rounds each job up to a full minute, so four runs a day cost
about 120 min/month of the 2,000 included on GitHub Free. A more frequent check would shrink
detection latency but spend that budget; up to six hours of unnoticed downtime is the accepted
tradeoff. The job uses the built-in `GITHUB_TOKEN` (`issues: write`); no extra secret or paid
service is needed.

---

## Database backups

`scripts/backup-db.sh` writes a full logical `pg_dump` of the Supabase Postgres database to a
timestamped, gzipped SQL file. It is independent of Supabase's own backups and of the build
backups `scripts/deploy.sh` keeps — the copy you control and can restore yourself.

`scripts/deploy.sh` also runs it as step 6 of every deploy, immediately before the new builds
go live, so there is always a dump from just before the code changed. It uses the same
`SUPABASE_DB_URL` and retention as the nightly run below, and a failed dump aborts the deploy.

### Install the matching client

```bash
sudo apt-get install -y postgresql-client
pg_dump --version
```

`pg_dump` refuses to dump a server newer than itself, so install the client for the project's
Postgres major (`postgresql-client-17`, for example) or point `KEDU_PG_DUMP` at that binary:

```bash
KEDU_PG_DUMP=/usr/lib/postgresql/17/bin/pg_dump scripts/backup-db.sh --dry-run
```

Use a direct or session-mode connection (port 5432), not the transaction pooler on 6543:
`pg_dump` needs a session for its snapshot. The `SUPABASE_DB_URL` in `.env` already uses 5432.

### Configure

The script loads `.env` from the repo root, so `SUPABASE_DB_URL` needs no extra wiring. All
knobs are optional:

```bash
# .env
SUPABASE_DB_URL=postgresql://...        # source database
# BACKUP_DB_URL=postgresql://...        # override the source, e.g. the direct (non-pooler) host
# KEDU_BACKUP_DIR=/home/projects/8kEdu/backups/db
# KEDU_BACKUP_KEEP=14
```

If the URL has no inline password, give the cron/systemd user a `.pgpass` (`chmod 600`) or set
`PGPASSFILE`; the script passes `--no-password`, so a missing password fails immediately instead
of waiting for a TTY.

Create the directory as the service user, readable only by it:

```bash
mkdir -p /home/projects/8kEdu/backups/db
chmod 700 /home/projects/8kEdu/backups/db
```

Dumps are written `kedu-YYYYMMDDTHHMMSSZ.sql.gz` with mode 600 (`umask 077`). They contain auth
users and learner records, so treat them as secrets. A run writes to a hidden `.partial` file,
checks it is non-empty and valid gzip, then renames it into place.
Only after a good dump does it prune: it keeps the newest `KEDU_BACKUP_KEEP` files (default 14)
and deletes older `kedu-*.sql.gz` files. A failed dump never triggers pruning.

### Run it

```bash
scripts/backup-db.sh --dry-run      # validate URL, pg_dump, gzip and paths; no connection
scripts/backup-db.sh                # take one dump now
scripts/backup-db.sh --dir /mnt/backups/kedu --keep 30
```

`--dry-run` also prints the `pg_dump` version and never echoes the connection string.

### Schedule it

Cron (run as the user that owns the checkout; `.env` is loaded by the script):

```bash
mkdir -p /home/projects/8kEdu/logs
```

```cron
15 3 * * * /home/projects/8kEdu/scripts/backup-db.sh >> /home/projects/8kEdu/logs/db-backup.log 2>&1
```

Add that file to `/etc/logrotate.d/8kedu`, or use journald via systemd, which rotates for you:

```ini
# /etc/systemd/system/kedu-db-backup.service
[Unit]
Description=8kEdu nightly Postgres backup
After=network-online.target

[Service]
Type=oneshot
User=<service-user>
ExecStart=/home/projects/8kEdu/scripts/backup-db.sh

# /etc/systemd/system/kedu-db-backup.timer
[Unit]
Description=Nightly 8kEdu Postgres backup

[Timer]
OnCalendar=*-*-* 03:15:00
Persistent=true
RandomizedDelaySec=15min

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kedu-db-backup.timer
systemctl list-timers kedu-db-backup.timer
journalctl -u kedu-db-backup -n 50 --no-pager
```

`Persistent=true` runs a missed backup after downtime. The first successful run prunes old
`kedu-*.sql.gz` files beyond the retention count, including ones made by hand.

### Disk budget

The dump grows with the database (transcripts are the large table). Check before trusting the
retention window:

```bash
du -sh /home/projects/8kEdu/backups/db
ls -lh /home/projects/8kEdu/backups/db | tail
df -h /home/projects/8kEdu
```

A dump needs roughly its final size plus the same again while the `.partial` file exists. If
the volume is tight, lower `KEDU_BACKUP_KEEP`, move `KEDU_BACKUP_DIR` to a larger mount, or
archive dumps off the box. Fourteen compressed dumps is only a default, not a promise that
they fit.

### Restore drill

Restore into a scratch database, never production. `RESTORE_DB_URL` has no default and the
script refuses to run if it matches `SUPABASE_DB_URL` or `BACKUP_DB_URL`:

```bash
# A local throwaway Postgres is enough; a second Supabase project works too.
createdb kedu_restore
export RESTORE_DB_URL=postgresql://localhost/kedu_restore

scripts/restore-db.sh --dry-run /home/projects/8kEdu/backups/db/kedu-<timestamp>.sql.gz
scripts/restore-db.sh /home/projects/8kEdu/backups/db/kedu-<timestamp>.sql.gz
```

It prints row counts for `learners`, `videos`, `concepts`, `transcripts` and `kg_concept`.
Compare those with production using the same counts (production may be higher by however much
was written after the dump was taken; a restored count above production means something is
wrong):

```bash
psql "$SUPABASE_DB_URL" -X -P pager=off -c \
  "select 'learners', count(*) from public.learners union all
   select 'videos', count(*) from public.videos union all
   select 'concepts', count(*) from public.concepts union all
   select 'transcripts', count(*) from public.transcripts union all
   select 'kg_concept', count(*) from public.kg_concept;"
```

Then spot-check real rows (`select video_id, title from public.videos order by ingested_at desc
limit 5`) and drop the scratch database:

```bash
dropdb kedu_restore
```

Run this drill quarterly and after any schema migration that changes a key table. Record the
date and the counts; a backup nobody has restored is a guess.

The dump is plain SQL with `--clean --if-exists`, so restoring it into a non-empty scratch
database will drop and recreate the dumped objects. That is why the URL must be a scratch one.

### What is not covered

- **Supabase Storage objects.** The frames bucket is not in the database dump; the dump carries
  only the `storage` metadata rows. Back up the bucket separately if those objects matter.
- **`data/` on disk** — saved widgets, flags, keyframes and transcripts. See §0; it is stateful
  and needs its own backup.
- **Supabase project settings** — auth providers, redirect URLs, API keys and dashboard
  configuration. Recreate these from this guide.
- **Off-site copies.** A dump on the same host is not disaster recovery. Copy encrypted dumps
  to object storage or another machine, and keep at least one copy outside the provider.
- **Point-in-time recovery.** These are nightly logical snapshots, so up to a day of writes can
  be lost. Supabase's paid backups/PITR can narrow that window; this script does not replace it.

---

## Troubleshooting

- **`uv sync` tried to build mlx** → you're on macOS, or an old checkout. On Linux the
  `mlx-vlm` marker (`sys_platform == 'darwin'`) skips it; `git pull` to get it.
- **`cloud backend 'openrouter' is BLOCKED`** → set `KEDU_ALLOW_CLOUD=1` in `.env`.
- **Widget calls 401/insufficient credits** → check `OPENROUTER_API_KEY` and the
  learner's credit balance (`learners.credits`), or the user can add their own key in-app.
- **Empty dashboards** → `SUPABASE_DB_URL` wrong/unreachable; test with
  `psql "$SUPABASE_DB_URL" -c 'select 1'`.
- **Data files 404** → the nginx `root /opt/8kEdu/data` locations must point at the real
  repo `data/` dir; confirm `data/<id>/concepts.json` exists on disk.
