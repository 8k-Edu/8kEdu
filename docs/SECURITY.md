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
container that has no direct route to the internet and reaches exactly one destination
(`openrouter.ai:443`) through an auditing proxy. Two implementations of the same property:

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
- The squid allowlist is the single exact host `openrouter.ai` on port 443, CONNECT only.
  Everything else is denied at L7 and logged as `TCP_DENIED`. There is no TLS interception,
  no `--no-check-certificates`, and no wildcard.
- The audit trail is one JSON line per decision on the gateway's stdout
  (`docker logs kedu-gw`).
- `KEDU_CONTAINED=1` is ignored when an admin has configured a custom cloud endpoint
  (`/api/cloud-endpoint`, persisted in `data/.cloud_endpoint.json`): that path runs host-side
  because the gateway only allowlists OpenRouter.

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
docker logs kedu-gw 2>&1 | grep -E 'TCP_(TUNNEL|DENIED)' | tail -20
```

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
