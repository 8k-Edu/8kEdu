# Security

## Database and RLS

The publishable (anon) key is handed to every browser by `/pub/config`, so the schema must
treat it as public. The baseline migration (`20260718231310_remote_schema.sql`) granted
`anon` and `authenticated` `DELETE, INSERT, SELECT, UPDATE` on every public table — plus
`TRUNCATE` through `GRANT ALL` — and set default privileges that repeated the grant for
every future table. RLS was enabled only on `videos` (`20261201120000_video_ownership.sql`)
and `frames` (`20260729223941_frames_storage.sql`). With the publishable key alone, a
visitor could therefore read and rewrite `learners`, `goals`, `mastery`, `runs`,
`monitored_channels`, `concepts`, `inference_cache`, `transcripts`, `artifacts_pub`,
`votes`, `widget_events`, and the whole `kg_*` graph.

`20261203120000_public_api_lockdown.sql` closes that:

- Default table, sequence and routine privileges for `anon` and `authenticated` are revoked,
  so new tables no longer inherit write access.
- All client grants are revoked on the private tables, and RLS is enabled on all of them
  (deny-by-default; `service_role` bypasses RLS and keeps its grants).
- The only client-reachable tables are now `videos` (public pipeline rows readable by
  everyone, owner edits/deletes for signed-in owners) and `votes`.
- `votes` is select+insert only: counts are public, an insert must carry
  `voter = auth.uid()::text`, and update/delete are not granted or policied.
- `anon`'s leftover `DELETE` privilege on `videos` is revoked.
- The `frames` bucket stays private with no `storage.objects` policy; keyframes are read
  server-side with the secret key.

There are no `SECURITY DEFINER` functions in the migrations, so no pinned `search_path` is
missing. `tests/test_rls_grants.py` replays every migration (grants, revokes, RLS, policies)
and fails if a table loses RLS, a client gets a write without a matching policy, or the
publishable key reaches a private table.

### Decisions for a human

- **High — `/agent/*` is publicly proxied.** `docs/DEPLOY_ON_SERVER.md` forwards
  `/agent/` to `agent/api.py`, which has no authentication: anyone can read
  `/agent/state`, `/agent/perf?scope=all`, `/agent/library` and trigger
  `POST /agent/tick`. Needs an auth gate or a separate operator-only listener.
- **High — `/pub/artifact` and `/pub/fork` accept a caller-supplied `owner` with no
  session.** They write `artifacts_pub` through the service connection, so the RLS lockdown
  does not cover them: anyone can publish or remix as another owner and poison the feed.
  `/pub/vote` likewise accepts any `voter` string server-side. Decide whether these routes
  should require a Supabase session (the browser already has one for voting).
- **Medium — the catalog API trusts a client-supplied follower id.** `catalog_feed.owner`
  and `catalog_follow.follower` are plain strings from the request, so follow/unfollow and
  custom-feed ownership can be spoofed if an id is known. It is a separate database reached
  only by the server, so the publishable key cannot touch it, but the API still needs an
  identity if feeds are meant to be private.
- **Low — `agent/db_rest.py` still falls back to `SUPABASE_PUBLISHABLE_KEY`.** After this
  migration its writes fail unless `SUPABASE_SECRET_KEY` is set (the video-ownership
  migration already made the secret key a precondition). Consider removing the fallback so
  a misconfigured sandbox fails loudly instead of silently losing privileges.

---

## Containment and egress

8kEdu's reasoning step reads untrusted lecture frames. Containment puts that step in a
container that has no direct route to the internet and reaches only the inference endpoints
(`openrouter.ai:443`, `opencode.ai:443`, `api.bf16.ai:443`) through an auditing proxy. Two implementations of the same property:

| Path | Mechanism | Where |
|---|---|---|
| Cloud / production | Docker `--internal` network + squid CONNECT allowlist | `deploy/containment/` |
| Mac demo | OpenShell/`scoutclaw` policy | `claw-agent/policies/8kedu.yaml` |

### What is enforced by default

- **No containment on the ingest path.** `serve.py` runs `ingest.py` and `analyze.py` on the
  host, with the full process environment (Supabase secret, database URL, inference key) and
  the host's unrestricted network. The repo's production process manager
  (`deploy/ecosystem.config.js`) does not set `KEDU_CONTAINED`, so a normal deploy takes this
  path unless the server's `.env` opts in.
- Container images are built from the repo root with `.env` excluded from the build context
  (`.dockerignore`), so the Docker daemon does not receive the server's secrets.

### What is opt-in

- `KEDU_CONTAINED=1` makes `serve.py` call `deploy/containment/analyze-contained.sh` for the
  analyze step of a browser-driven ingest. That script:
  - attaches the reasoner only to `kedu-internal`, a Docker `--internal` network (verified,
    not assumed: a pre-existing non-internal network of that name is refused);
  - starts `kedu-gw`, a dual-homed squid gateway, and reattaches it to `kedu-egress` on every
    run so a failed first connect cannot silently remove egress;
  - passes only `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` into the reasoner, not `.env`;
  - runs the reasoner as the invoking host uid with `--cap-drop ALL` and
    `no-new-privileges`, and mounts only `data/<videoId>`;
  - mounts results back into `data/<videoId>`; the host persists them.
- The squid allowlist is the exact hosts `openrouter.ai`, `opencode.ai` and `api.bf16.ai` on port 443, CONNECT only.
  Everything else is denied at L7 and logged as `TCP_DENIED`. There is no TLS interception,
  no `--no-check-certificates`, and no wildcard.
- The audit trail is one JSON line per decision inside the gateway container (`/var/log/squid/access.log`).
- `KEDU_CONTAINED=1` is ignored when an admin has configured a custom cloud endpoint
  (`/api/cloud-endpoint`, persisted in `data/.cloud_endpoint.json`): that path runs host-side
  because the gateway only allowlists the inference hosts.

### Enabling it

```bash
# server .env
KEDU_CONTAINED=1

# verify the running process actually has it
pm2 jlist | jq -r '.[] | select(.name=="kedu-serve") | .pm2_env.KEDU_CONTAINED // "unset"'
```

### Verify the allowlist

Run these on the host that runs Docker. They assume the images/containers already exist;
`deploy/containment/contain-analyze-cloud.sh` creates them and performs the same checks.

```bash
# 1. scripts parse
bash -n deploy/containment/*.sh && echo ok

# 2. squid accepts the config
docker run --rm --entrypoint squid kedu-egress-gw -f /etc/squid/squid.conf -k parse

# 3. the allowlist is exact and deny-by-default
docker exec kedu-gw sh -c "grep -E '^(acl openrouter|http_access|access_log)' /etc/squid/squid.conf"
# expect: acl openrouter dstdomain openrouter.ai
#         http_access allow CONNECT openrouter SSL_ports
#         http_access deny all

# 4. the reasoner network is internal
docker network inspect kedu-internal --format '{{.Internal}}'          # true

# 5. gateway is dual-homed (internal + egress only)
docker inspect kedu-gw --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'

# 6. allowed path: CONNECT through the gateway → 200
docker run --rm --network kedu-internal -e HTTPS_PROXY=http://kedu-gw:3128 \
  --entrypoint curl kedu-analyze-sandbox -sS -o /dev/null -w '%{http_connect}\n' \
  --max-time 10 https://openrouter.ai/api/v1/models

# 7. denied path: any other host → 403, and the direct path has no route
docker run --rm --network kedu-internal -e HTTPS_PROXY=http://kedu-gw:3128 \
  --entrypoint curl kedu-analyze-sandbox -sS -o /dev/null -w '%{http_connect}\n' \
  --max-time 10 https://example.com
docker run --rm --network kedu-internal --entrypoint curl kedu-analyze-sandbox \
  -sS -o /dev/null -w '%{http_code}\n' --max-time 5 https://openrouter.ai/api/v1/models
# expect: 403 for the first, curl failure (no route) for the second

# 8. decisions are audited
docker exec kedu-gw cat /var/log/squid/access.log | grep -E 'TCP_(TUNNEL|DENIED)' | tail -20
```

---

## Secrets and PII

### What is protected

- **Environment files.** `.env` is gitignored, along with every `.env.*` variant except the
  placeholder-only `.env.example`; `.envrc`, `.direnv/`, `*.pem` and `*.key` are ignored too.
  `run.sh` sources `.env` into the process, and `agent/db.py load_env()` copies values with
  `os.environ.setdefault()`. Nothing prints the loaded values.
- **Server-side credentials.** Supabase (`SUPABASE_SECRET_KEY`, `SUPABASE_DB_URL`), OpenRouter,
  Gemini/OpenAI/Anthropic, X OAuth 1.0a (`X_*`), TryPost, the transcript grabber and Apify keys
  are read from the environment and used server-side only. `/pub/config` exposes the Supabase
  URL and publishable key by design; the secret key, DB password and provider keys are never
  returned by an endpoint.
- **Learner credentials.** BYOK API keys are persisted encrypted at rest in the gitignored
  `data/.provider_keys.json` (`0600`, Fernet keyed by handle) when `KEDU_BYOK_SECRET` (at least
  32 chars) is set — the sole key, with no fallback to `SUPABASE_SECRET_KEY` — and are otherwise
  held in process memory; the optional Sign-in-with-ChatGPT session remains memory-only
  (`serve.py` `_siwc_session`), while server-side inference preferences persist in the
  gitignored `data/.prefs.json` (`0600`, handle -> source/engine/model). Keys are never
  returned — endpoints report only which providers are held. The operator-set cloud endpoint is the
  exception: its key is written to the gitignored `data/.cloud_endpoint.json`, now created
  `0600`; reads expose only the endpoint and model, and a URL carrying `user:password@` is
  rejected.
- **Error text.** `agent/redact.py` removes URL userinfo, bearer/basic headers, credential-like
  query or JSON fields, JWTs and known key prefixes. It is applied to client-facing errors and
  stored/logged errors in `serve.py`, `agent/api.py`, `agent/loop.py`, `agent/curator.py`,
  `agent/xpost.py` and `agent/tools.py`. This matters because psycopg2 echoes a malformed DSN
  — including the password — verbatim.
- **Logs and local state.** `serve.log`, `nohup.out`, `logs/`, `data/xposts.jsonl`,
  `data/*/user_concepts*.json*`, `data/flags.json*` and uploaded-video directories are
  gitignored. Uploads live under unguessable `up-<12-hex>` ids and are excluded from the build.
- **Build output.** `app/vite.config.js` serves `../data` as `publicDir` but blocks cached
  frames/crops, runtime state, uploads, dotfiles and logs in dev, and deletes them at the end
  of a build. `scripts/check-build.sh` then recursively refuses any dotfile, `*.log` or
  `*.lock` in the built tree before `scripts/deploy.sh` swaps it live. CI builds the app and
  runs the same check.
- **PII in public views.** Saved widgets drop the raw owner before returning rows and report
  only "you / a guest / another learner" (`serve.py` `_attribution`). Uploaded videos are kept
  out of the public library. The extension does not send page content or search history
  anywhere except the configured 8kEdu API.
- **Secret scanning.** `.github/workflows/ci.yml` runs gitleaks 8.30.1 (pinned by SHA-256)
  over each pushed or pull-request commit range. `.gitleaks.toml` allows only X's published
  OAuth example credentials used by `tests/test_xclient.py`.

### How to rotate

All rotations end with `pm2 restart kedu-serve kedu-api` (or `./run.sh --stop && ./run.sh`) so
the process reloads `.env`.

- **BYOK encryption key** — generate a new `KEDU_BYOK_SECRET` (`openssl rand -base64 32`);
  existing persisted learner keys become unreadable and must be re-entered.
- **Supabase** — create a new secret key in the dashboard, rotate the database password, then
  update `SUPABASE_SECRET_KEY`, `SUPABASE_PASSWORD` and `SUPABASE_DB_URL`. The publishable key
  is public, but rotate it if it was abused. Old keys stop working immediately.
- **OpenRouter / Gemini / OpenAI / Anthropic** — revoke the key in the provider console, put
  the replacement in `OPENROUTER_API_KEY` / `GEMINI_API_KEY` / `KEDU_API_KEY` / the BYOK
  provider key, and restart. BYOK keys must be re-entered by learners after a restart anyway.
- **X** — regenerate the access token in the developer app (Read and Write enabled), rotate
  the consumer key/secret as well if either leaked, update all four `X_*` values. Leave
  `X_POST_LIVE` unset to stay in dry-run while testing.
- **TryPost** — delete the workspace API key in Settings → API keys, create a new one, update
  `TRYPOST_API_KEY`.
- **Transcript grabber** — ask Perspectivity for a new bearer key and update
  `KEDU_TRANSCRIPT_KEY`; the collector stops on the first 401/403 rather than burning the queue.
- **Apify / Hugging Face** — regenerate `APIFY_API_TOKEN` / `HF_TOKEN` in the provider console.
- **Operator login** — change `KEDU_ADMIN_USER` / `KEDU_ADMIN_PASS`. Existing admin bearer
  tokens live only in `_auth_cache` and disappear on restart, so a restart is the revocation.
- **After any exposure** — remove the value from logs and `data/xposts.jsonl`, rotate it, check
  `git log -S` for the value, and use gitleaks (`detect --redact`) before rewriting history.

### BYOK limits

Key-backed work is limited in memory, per identity, by a sliding window. The identity is the
same handle that owns the key: an 8kEdu account handle, or `_this-machine` for the
unauthenticated local/extension path (`_byo_handle`). Over the limit returns HTTP `429` with a
`Retry-After` header and a `retry_after` field; nothing reaches the provider.

| What is limited | Env | Default |
|---|---|---|
| Set/clear a key (`POST /api/keys`, `POST /api/openrouter-key`) | `KEDU_BYOK_KEY_LIMIT` / `KEDU_BYOK_KEY_WINDOW` | 20 per 600 s |
| Analysis requests routed to a learner's key (`/api/widget`, `/api/region`, `/api/frame-widget`) | `KEDU_BYOK_ANALYSIS_LIMIT` / `KEDU_BYOK_ANALYSIS_WINDOW` | 60 per 600 s |

"Analysis routed to a learner's key" means a `byok:*` engine, or the cloud path when the
learner holds an OpenRouter key. Local keyless providers (`ollama`, `lmstudio`) are not
limited by this limiter. The check runs at request entry, so a cached answer still counts:
this is abuse control on the endpoint, not a measure of provider spend.

There is no key-verification endpoint. A key is exercised only when an analysis request uses
it; on top of that, `/api/engines` lists a provider's models with the held key (model list
only, 6 s timeout, no logging or echoing of the key). The limiter does **not** bound:

- provider-side spend or quota — the learner's provider bills them directly, and a key can be
  used elsewhere;
- calls made directly to a provider with a key the learner obtained from this server;
- concurrent requests already in flight when the limit is reached;
- multiple server processes — each process has its own counters, so a multi-worker deploy
  multiplies the effective limit.

Keys are persisted only encrypted at rest under `KEDU_BYOK_SECRET` (or kept memory-only without
a valid key), never
returned by any endpoint, and upstream errors pass through `agent/redact.py` plus an exact
replacement of any key held by that handle before they are logged or stored (`_redacted_error`).

### Residual risks

| Severity | Risk |
|---|---|
| High | **Containment is not on by default.** Live ingest analyzes untrusted frames on the host with every secret in the environment and unrestricted egress. The model's text is not executed by the pipeline (notebook cells are only AST-parsed at analysis time), so this needs a parser/dependency bug or a future code path that acts on model output — but the egress guarantee the docs describe does not hold for a default deploy. |
| Medium | **The download is never contained.** `yt-dlp` runs host-side, parses untrusted media, and may execute YouTube's player JavaScript via deno/node, with the full environment and open egress. |
| Medium | **The autonomous agent bypasses the sandbox.** `agent/curator.py` and `agent/tools.py` invoke `analyze.py` directly, even when `KEDU_CONTAINED=1`; only the `serve.py` ingest path checks the flag. |
| Medium | **The custom cloud endpoint is an admin-controlled SSRF surface.** `/api/cloud-endpoint` validates only the URL scheme, so an admin (or a stolen admin session) can point inference at an internal host, and that path runs host-side, outside the sandbox. Private endpoints are the documented use case, so this cannot be blocked by IP range; restrict egress on the serving host instead. |
| Medium | **OpenShell's Postgres passthrough is broad.** `claw-agent/policies/8kedu.yaml` allows `*.pooler.supabase.com` on 5432/6543 with `access: full` (raw TCP, no L7 inspection). A compromised agent holding database credentials could send them to any Supabase pooler host. An exact project pooler host would narrow this. |
| Low | **TLS verification is disabled under `KEDU_SANDBOX=1`.** `ingest.py` and `agent/tools.py` pass `--no-check-certificates` because the OpenShell proxy MITMs TLS; the proxy becomes the only authentication of YouTube. The Docker path does not set this flag and does not intercept TLS. |
| Low | **The inference key is visible to the host.** It is passed with `-e`, so `docker inspect` and process listings show it. Anyone who can read those is already root-equivalent via the Docker socket, but the key can leak into monitoring or backups. |
| Low | **Images are tag-pinned, not digest-pinned.** `python:3.12-slim`, `debian:12-slim`, and the pip/apt packages resolve at build time. Pin digests for reproducible production builds. |
| Low | **The gateway has no client ACL.** Any container that can reach `kedu-gw:3128` can use it to reach OpenRouter; the allowlist still blocks every other host and the audit log records the source IP. |
| Low | **The gateway itself is the boundary.** Squid runs as a root master (then drops its workers to `proxy`) in a dual-homed container with full internet access; a squid compromise defeats containment. The reasoner can only reach the gateway on the internal network, not the internet directly. |
| Low | **The audit log is not tamper-evident.** It is Docker stdout: no signatures, no retention policy, and it is lost when the gateway container is removed. Ship it to append-only storage if it is used as evidence. |
| Low | **The reasoner can write anywhere in its mounted video directory.** It runs as the host uid, so it cannot write outside `data/<videoId>`, but it can replace that video's frames or specs. Treat generated concepts as untrusted input to the host. |
| High | `/api/login` has no rate limiting or lockout and is reachable on the hosted site. A weak `KEDU_ADMIN_PASS` can be brute-forced; the resulting admin token lasts 30 days and cannot be revoked without a restart. Use a long random password and rate-limit or IP-allowlist the route at nginx. |
| High | Setting `KEDU_SIWC=1` on a shared server re-opens the hosted token exposure: `/api/siwc/status` returns this machine's minted 8kEdu session bearer and email to any caller that omits `Origin` (curl, a non-browser client), because a missing Origin is treated as a trusted local caller. SIWC is off by default; only enable it on the learner's own machine, or block `/api/siwc/*` at nginx. |
| High | `agent/api.py` is proxied publicly at `/agent/*` and `/pub/*` with `allow_origins=["*"]`. Its write endpoints (`/agent/tick`, `/agent/kg/build`, `/pub/artifact`, `/pub/vote`, `/pub/fork`) need no account, so any visitor can start agent work or write community rows. It is a demo surface, not an authenticated one. |
| Medium | `.env` is executed as shell by `run.sh`. Anyone who can write the file can run commands as the service user; keep it `0600` and owned by that user. `data/.cloud_endpoint.json` holds a key and needs the same protection. |
| Medium | Extension bearer tokens and the dashboard's Supabase session are stored unencrypted in `chrome.storage.local` (extension) and localStorage (dashboard SDK). Any code running as the same OS user or extension can read them; sign-out clears the extension copy but not the Supabase refresh token. |
| Medium | The public community feed returns each artifact's `owner` handle (`auth-<uuid>`, `guest-xxxx` or a caller-supplied string). It is pseudonymous, but it links a learner's posts across videos; strip it when the feed becomes more than a demo. |
| Low | An uploaded video is private only through its unguessable 48-bit `up-<12-hex>` id. The id is a hash of uploader handle plus bytes, so someone who already knows the file and handle could confirm it. Treat share links as unlisted, not access-controlled. |
| Low | `/tmp/8kedu-logs`, `data/xposts.jsonl` and pm2 logs are plaintext on the host. Error text is now redacted, but learner prompts, transcripts and post copy can still appear in them. |
| Low | Git history contains a former developer's home-directory path and a few `@perspectivity.co` test addresses. They are not credentials, but they are public and would need a history rewrite to remove. |
| Info | Gitleaks scans only the pushed/PR commit range in CI, not every commit on every run. `.gitleaks.toml` also permanently allows X's public documentation example keys, which appear in tests. |

---

## Public API authorization

`docs/DEPLOY_ON_SERVER.md` proxies `/agent/` and `/pub/` from nginx straight to
`agent/api.py`, so everything below is reachable from the internet. The API now makes its
own authorization decisions rather than relying on the proxy.

### Agent API

A caller is an operator when the bearer token is a live Supabase session whose email is on
`KEDU_ADMINS` or `KEDU_TEAM`. An unset allowlist admits nobody, because sign-up is open and
authentication alone is not a privilege.

Operator-only:

- `POST /agent/tick`
- `POST /agent/kg/build`
- `POST /agent/recursion/replay`
- `GET /agent/perf` for any scope other than `mine` (the global telemetry view)

A missing token gets `401`; a verified account that is not on an allowlist gets `403`.

Still anonymous, because the public dashboards render them:

- `GET /agent/health`, `/agent/containment`, `/agent/vllm_metrics`, `/agent/xposts`
- `GET /agent/graph`, `/agent/recursion`
- `GET /agent/state` and `/agent/perf?scope=mine` — both read the `AGENT_HANDLE` workspace
  (default `demo`), which is the public autonomy demo, not another learner's rows
- `GET /agent/library` — the shared gallery that Explore and the home page load

`POST /agent/learn/propose` and `POST /agent/learn/choose` also remain anonymous. They are
the public "learn anything" demo and write only the shared `AGENT_HANDLE` goal and
curriculum. That means an anonymous caller can replace the demo course and trigger a video
search. Options: require any verified account, require an operator, or keep the open demo.
Recommended default once Learn has a sign-in control: require a verified, non-anonymous
account. The handlers are not per-user isolated today, so an account gate is about abuse,
not privacy.

### Community API

`POST /pub/artifact` and `POST /pub/fork` no longer read an `owner` from the body. The owner
is `auth-<uid>` from the verified session, or the server's `anon` identity when no token is
sent. A present but invalid token is rejected with `401`. Anonymous publishing and forking
stay open so the one-tap share flow keeps working; an anonymous caller can no longer publish
or remix as a signed-in user. If feed spam becomes a problem, require a session on both
routes — the browser already attaches one when it has it.

`POST /pub/vote` binds a verified session to its `auth.uid` string. Without a session the
voter is `anon:<browser label>`, so a client-supplied value cannot collide with a real
account id. Anonymous voting is best-effort and not sybil-resistant: the label is chosen by
the browser. Votes made through the Supabase client are still enforced by the `votes` RLS
policy. Requiring an account for server-side voting is the stronger option if vote integrity
matters more than the anonymous demo.

### Catalog follows and custom feeds

The catalog is a separate database reached only by `serve.py`; the publishable key cannot
touch it. Follows and custom-feed ownership are browser-scoped by design today: the Explore
UI stores a random `kedu.follower` id and sends it with each request. The API reserves the
`auth-` prefix for verified sessions, so a browser cannot claim an account id, and when a
request does carry a valid Supabase token the follower key becomes that account's
`auth-<uid>` and the body `follower` is ignored. The Explore UI does not attach a token yet,
so its follows remain anonymous and can be spoofed by anyone who learns the local id. That
is acceptable while follows are public and carry no privileges; making feeds private means
wiring the Explore UI to the account session and migrating the local ids.

### Decisions for a human

- **Learn mutations** (`/agent/learn/propose`, `/agent/learn/choose`) are still anonymous.
  Recommended: require a verified non-anonymous account once the Learn screen can sign in.
- **Anonymous publishing and voting** remain open by design. Recommended default: keep them
  for the demo, and revisit if the feed is abused.
- **Catalog follows** remain browser-scoped. Recommended default: keep them anonymous; they
  are not private data.
