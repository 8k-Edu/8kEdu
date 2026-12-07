---
name: kedu-deploy
description: Deploy 8kEdu to production (8kedu.com and dev.perspectivity.co/8kedu) and verify it, including the security and cost checks that must pass after every deploy. Use when asked to "deploy", "bring to live", "push to 8kedu.com", "why isn't the site updated", when editing the nginx config for 8kEdu, or after merging anything into dev.
---

# Deploy 8kEdu

Production is this server. `.github/workflows/deploy.yml` deploys on every push to `main` (and on
manual dispatch), so a merge to `main` is live a few minutes later. `dev` is integration only:
promote with a PR `dev` → `main`, watch CI, then merge. A red deploy fails the run; read its log
before deploying by hand.

## The two sites

| Site | nginx | Serves | API |
|---|---|---|---|
| https://8kedu.com | `/etc/nginx/sites-available/8kedu.com.conf` (listen 8091, k8s ingress in front) | `app/dist-root/` (vite build with base `/`) | `/api/` → 127.0.0.1:8756, `/agent/` and `/pub/` → 8787, `/v/` → 8756 |
| https://dev.perspectivity.co/8kedu | `/etc/nginx/sites-enabled/dev.perspectivity.co.conf` (shared with other projects) | `app/dist/` (vite build with base `/8kedu/`) | `/8kedu/api/` → 8756 etc. |

Backends are pm2 processes: `kedu-serve` (serve.py on 8756, `KEDU_BACKEND=openrouter` from `.env`, which costs money per call) and `kedu-api` (agent/api.py on 8787).

## Deploy

```bash
cd /home/projects/8kEdu
git checkout main && git pull --ff-only origin main   # the script refuses tracked edits / other branches
scripts/deploy.sh --dry-run                          # read the plan
scripts/deploy.sh                                    # build both bases, leak check, atomic swap, pm2 restart, smoke test
```

`deploy.sh` keeps one dated backup (`app/dist.bak-*`, `app/dist-root.bak-*`) and swaps it back if
the smoke check fails. It restores **builds only**, not code.

CI runs the same script over SSH on a push to `main`. It needs four repository secrets
(`DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`; `DEPLOY_KNOWN_HOSTS` optional) and the matching
public key in that user's `authorized_keys`, plus write access to `/home/projects/8kEdu` and
`pm2`. The run fails unless `data/.deployed-sha` on the server equals the pushed commit, so a
green run means the new asset hash is live. Deploy by hand only when CI cannot.

Pushing the same commit again does not redeploy: `deploy.sh --dry-run` shows whether it would.

## nginx changes

The configs are production and the dev.perspectivity.co one serves other projects too.
1. Back up first: `cp <conf> /root/<name>.bak-$(date +%Y%m%d)`.
2. Edit with an exact, unique anchor (a scripted replace that asserts the anchor occurs once).
3. `nginx -t` and only then `systemctl reload nginx`.
New routes on one site almost always need the twin on the other (8kedu.com uses `/x/`, dev uses `/8kedu/x/`).

## Verify after every deploy (all must hold)

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://8kedu.com/.cloud_endpoint.json           # 404 (DGX key leak, see below)
curl -s -o /dev/null -w "%{http_code}\n" https://dev.perspectivity.co/8kedu/.cloud_endpoint.json  # 404
curl -s -X POST https://8kedu.com/api/ingest -H 'Content-Type: application/json' -d '{"video":"kCc8FmEb1nY"}'   # 401 "sign in"
curl -s -X POST https://8kedu.com/api/widget -H 'Content-Type: application/json' -d '{"video":"kCc8FmEb1nY","time":10,"text":"x"}'  # "needs you to sign in"
curl -s "https://8kedu.com/api/catalog/feed?limit=1" | head -c 80                          # JSON, not index.html
curl -s https://8kedu.com/v/kCc8FmEb1nY | grep -c 'og:url'                                # 1
curl -s https://8kedu.com/ | grep -o '/assets/index-[^"]*'                                 # new hash = new build is live
```

## Things that went wrong before, so check for them

- **Blank page after a deploy (2026-12-07).** `index.html` had no Cache-Control, so browsers kept an old copy naming asset hashes the deploy had removed, and nginx answered the missing `.js` with `index.html` (text/html), which the browser refuses to run. Both sites now send `Cache-Control: no-cache` on the app shell, cache `/assets/` as immutable, and 404 a missing asset. Keep that if you touch the static `location` blocks. Check: `curl -sI https://8kedu.com/ | grep -i cache-control` → `no-cache`.

- **Secrets in the build.** Vite's `publicDir` is `data/`, so anything in `data/` ships. `data/.cloud_endpoint.json` (the DGX key) was public until 2026-12-01. The vite config now drops dotfiles, `*.log` and `*.lock`, `scripts/check-build.sh` fails the deploy on them, and both nginx sites 404 dotfiles. Never put a secret in `data/` under a name that doesn't start with a dot.
- **Anonymous spend.** With an OpenRouter default backend, any endpoint that runs a model must require a signed-in, non-anonymous account (`_authenticated_handle`) and spend or quota credits. Re-run the two POST checks above after touching serve.py.
- **8kedu.com used to have no `/api` route**, so the app silently got `index.html` from API calls. If a page says "catalog API offline", check the nginx location first.
- **The stale-site question.** "Why isn't my change on 8kedu.com?" means it wasn't deployed. Check `git log -1 origin/dev` against `data/.deployed-sha` and the asset hash.
- Playwright/Chrome can't run as root here, so visual checks have to be done by the user. Say so; don't claim you saw the page.
