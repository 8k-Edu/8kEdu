# Disaster recovery drills

Quarterly, the on-call engineer walks this checklist against a scratch environment and records
the result in the log. A drill is done when every verification step has an observed answer, not
when the steps have been read.

Schedule it for the first week of Jan/Apr/Jul/Oct. Nothing schedules it for you; put it on the
calendar at the start of each quarter. Do not run a destructive step against production.

Owners are roles, not names: **ops** (deploy host), **backend** (`serve.py`, `agent/`),
**frontend** (`app/`, `extension/`), **data** (Supabase).

## Baseline facts to confirm before anything breaks

| Fact | Where it lives | Check |
|---|---|---|
| Deploy host and SSH access | `docs/DEPLOY_ON_SERVER.md` | `ssh <host> systemctl status kedu-serve kedu-api --no-pager` |
| Repo clone on the host | `/opt/8kEdu` | `git -C /opt/8kEdu rev-parse --short HEAD` matches `data/.deployed-sha` |
| Database backup | `scripts/backup-db.sh`, `KEDU_BACKUP_DIR` | newest dump is < 24 h old and non-empty |
| Restore path | `scripts/restore-db.sh` | restores into a scratch DB, row counts match |
| Secrets | host `.env`, GitHub Secrets, Supabase dashboard | every key in `.env.example` has an owner and a way to rotate it |
| Health signal | `.github/workflows/uptime.yml` | four URLs green; alert issue flow tested once per drill |
| Build reproducibility | `scripts/ci-preflight.sh` | passes on a clean clone |

## Drill 1 — lost deploy host

**Scenario:** the server is unreachable, its disk is gone, or the provider account is lost.

1. **ops** provisions a replacement host and follows `docs/DEPLOY_ON_SERVER.md` from §1.
2. Clone from GitHub, restore `data/` from the last build/state backup, restore the database with
   `scripts/restore-db.sh` into the new Supabase project (or the existing one).
3. Point DNS at the new host (see Drill 2) and run `sudo certbot --nginx -d <domain>`.
4. Verify: `curl -sS https://<domain>/api/health` and `/agent/health` return `"ok": true`; the
   deploy workflow's candidate smoke passes; `.github/workflows/uptime.yml` goes green.
5. Record the wall-clock time from "host declared lost" to first green `/api/health`.

**Target:** under one day. The host holds no unique source; only `data/` state and `.env` need a
plan. Confirm in the log where those two actually live.

## Drill 2 — expired TLS certificate or DNS lapse

**Scenario:** the certificate expired, or the domain lapsed / points at the wrong place.

1. **ops** checks the live chain and dates:
   `openssl s_client -connect <domain>:443 -servername <domain> </dev/null 2>/dev/null | openssl x509 -noout -dates`
   and the record `dig +short <domain>`.
2. Renew with `sudo certbot renew --dry-run`, then `sudo certbot renew` and reload nginx.
3. Verify in a fresh browser profile: no certificate warning, the SPA loads, `/api/health` is
   green over HTTPS, and `http://` redirects to `https://`.
4. Confirm the registrar auto-renew date and the account email are current.

**Target:** under one hour once noticed. Uptime checks going red with `curl` errors are the
signal; a certificate problem is otherwise invisible to the API checks if the client skips
verification, so run the `openssl` command explicitly.

## Drill 3 — lost or paused Supabase project

**Scenario:** the project is deleted, paused for inactivity, or its keys are unrecoverable.

1. **data** creates a replacement project, runs `supabase/migrations` in order
   (`docs/DEPLOY_ON_SERVER.md` §4), and creates the private frame bucket.
2. Restore the database from the newest `scripts/backup-db.sh` dump with
   `scripts/restore-db.sh`; confirm `select count(*)` on widgets, votes and transcripts.
3. Update `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `SUPABASE_SECRET_KEY` on the host and in
   GitHub Secrets, then restart `kedu-serve` and `kedu-api`.
4. Verify: guest sign-in works, a vote is accepted once per identity, a saved widget survives a
   page reload, and the frame bucket remains private (an unauthenticated frame URL returns 4xx).
5. Note what was lost between the last dump and the incident (dumps run nightly).

**Target:** under four hours. If the project is only paused, the Supabase dashboard can restore
it; try that before rebuilding.

## Drill 4 — credential rotation

**Scenario:** a key leaked, a contractor left, or a provider forces rotation.

Rotate one credential per drill and verify the dependent path:

| Credential | Rotate at | Verify after |
|---|---|---|
| `OPENROUTER_API_KEY` | OpenRouter dashboard | one `/api/widget` call answers; billing shows the new key |
| `SUPABASE_SECRET_KEY` | Supabase → Settings → API | saved-widget load and frame reads work; old key returns 401 |
| `SUPABASE_PUBLISHABLE_KEY` | Supabase → Settings → API | guest sign-in and the remix feed work in the browser |
| `KEDU_TRANSCRIPT_KEY` | transcript grabber operator | a study guide pulls a transcript for a video with none on disk |
| `X_API_KEY` / `X_ACCESS_SECRET` | X developer portal | `python -m agent.xpost --dry-run` still builds a post |
| GitHub Actions secrets | GitHub → Settings → Secrets | a `workflow_dispatch` run of `quality.yml` and `uptime.yml` succeeds |
| Linear OAuth client | Linear API settings | `devtools/qa/file-issue.mjs` files a dry-run issue |

1. **backend** rotates the secret, updates the host `.env`, restarts the affected services.
2. Revoke the old value at the provider only after the new one is verified; for a leak, revoke
   first and accept the short outage.
3. Search the repo history and CI logs for the old value, then record where it was exposed.

**Target:** under two hours. Never delete the only working key before the replacement is tested.

## Drill 5 — database restore (existing runbook)

Follow `docs/DEPLOY_ON_SERVER.md` §"Database backups": take a fresh dump, restore it into a
scratch database with `scripts/restore-db.sh`, compare row counts for `widgets`, `votes` and
`transcripts`, and keep the scratch database until the counts are signed off. This is the only
drill with a scripted path; still record the dump name, size and restore duration.

## Drill 6 — CI and monitoring unavailable

**Scenario:** GitHub Actions is down, the repo is inaccessible, or the Linear token expired.

1. **frontend/backend** run `scripts/ci-preflight.sh --browser` locally; it covers the hermetic
   build, the API routes and the browser smoke.
2. **ops** curls the four `HEALTH_URLS` from `uptime.yml` by hand and records the responses.
3. Rotate the Linear token if issue filing failed, and run
   `QA_DRY_RUN=1 node devtools/qa/file-issue.mjs` to confirm the new token.

**Target:** no silent gap longer than the uptime interval (six hours). This drill is also the
check that the release process does not depend on one person's laptop.

## After every drill

Record one row per drill; a blank "verified" cell means the drill failed and needs a follow-up
issue (file it in Linear, team **8KE**).

| Date | Drill | Owner | Verified | Time to green | Gaps found | Follow-up |
|---|---|---|---|---|---|---|
| | | | | | | |

Carry unresolved gaps into the next quarter. Do not mark a drill complete because the steps
were theoretically possible; the value is in the observed verification.
