---
name: kedu-deploy
description: Deploy 8kEdu to production (8kedu.com) and verify it, including the security and cost checks that must pass after every deploy. Use when asked to "deploy", "bring to live", "push to 8kedu.com", "why isn't the site updated", when editing the nginx config for 8kEdu, or after merging anything into main.
---

# Deploy 8kEdu

Production is 8kedu.com on the Contabo server (`77.216.243.80`), checkout `/home/ubuntu/src/8kEdu`.
`.github/workflows/deploy.yml` deploys on every push to `main` (and on manual dispatch), so a
merge to `main` is live a few minutes later. `dev` is integration only: promote with a PR
`dev` → `main`, watch CI, then merge. A red deploy fails the run; read its log before deploying
by hand.

## The site

| Site | nginx | Serves | API |
|---|---|---|---|
| https://8kedu.com | `/etc/nginx/sites-available/8kedu.com.conf` | `app/dist-root/` (root vite build, base `/`) | `/api/` → 127.0.0.1:8756, `/agent/` and `/pub/` → 8787, `/v/` → 8756 |

Backends are systemd services: `kedu-serve` (`serve.py` on 8756, `KEDU_BACKEND=openrouter` from
`.env`, which costs money per call) and `kedu-api` (`agent/api.py` on 8787). Logs go to journald:
`journalctl -u kedu-serve -f`, `journalctl -u kedu-api -f`.

## Deploy

The server needs `git`, `curl`, `flock`, `python3`, `uv`, Node 22 with `npm`/`npx`, and
`postgresql-client` (`psql`, `pg_dump`). `deploy.sh` checks prerequisites before changing
anything and fails with an actionable error if one is missing.

```bash
cd /home/ubuntu/src/8kEdu
git checkout main && git pull --ff-only origin main   # the script refuses tracked edits / other branches
scripts/deploy.sh --dry-run                          # read the plan
scripts/deploy.sh                                    # build, leak check, backup, atomic swap, systemd restart, smoke test
```

`deploy.sh` restarts `kedu-serve` and `kedu-api` with `sudo -n systemctl restart` (override with
`KEDU_SYSTEMCTL`, `KEDU_SYSTEMCTL_APPS` or a full `KEDU_RESTART_CMD`). It keeps one dated build
backup (`app/dist-root.bak-*`). If restart or the smoke check fails it restores the build backup
and the previous commit (`git reset --hard`, keeping untracked `data/`), resyncs `uv`/`npm`
dependencies when lockfiles changed, restarts the services, and exits 1. If any rollback step
fails it logs `ROLLBACK INCOMPLETE` loudly — check services and logs by hand then.

CI runs the same script over SSH on a push to `main`. It needs four repository secrets
(`DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`; `DEPLOY_KNOWN_HOSTS` optional), the matching
public key in that user's `authorized_keys`, write access to `/home/ubuntu/src/8kEdu`, and
passwordless `sudo systemctl restart kedu-serve kedu-api` (or `KEDU_SYSTEMCTL` set on the host).
The run fails unless `data/.deployed-sha` on the server equals the pushed commit, so a green run
means the new asset hash is live. Deploy by hand only when CI cannot.

## Backups

- **Database:** `scripts/backup-db.sh` writes gzipped `pg_dump` files to
  `/home/ubuntu/src/8kEdu/backups/db` (keep 14). `deploy.sh` runs it before every swap.
- **Runtime data:** `scripts/backup-data.sh` archives `user_concepts*.json*`, `flags.json*`,
  `xposts.jsonl` and `catalog-raw/` to `/home/ubuntu/src/8kEdu/backups/data` (keep 14), skipping
  videos/frames/caches.
- **Schedule:** install `deploy/kedu-backup.service` and `deploy/kedu-backup.timer` to
  `/etc/systemd/system/`, then `sudo systemctl daemon-reload && sudo systemctl enable --now
  kedu-backup.timer`. `scripts/backup-all.sh` runs both; logs via `journalctl -u kedu-backup`.
  Test a run by hand with `scripts/backup-db.sh --dry-run` and `scripts/backup-data.sh --dry-run`.

## nginx changes

1. Back up first: `cp <conf> /root/<name>.bak-$(date +%Y%m%d)`.
2. Edit with an exact, unique anchor (a scripted replace that asserts the anchor occurs once).
3. `nginx -t` and only then `systemctl reload nginx`.

## Verify after every deploy (all must hold)

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://8kedu.com/.cloud_endpoint.json           # 404 (DGX key leak, see below)
curl -s -X POST https://8kedu.com/api/ingest -H 'Content-Type: application/json' -d '{"video":"kCc8FmEb1nY"}'   # 401 "sign in"
curl -s -X POST https://8kedu.com/api/widget -H 'Content-Type: application/json' -d '{"video":"kCc8FmEb1nY","time":10,"text":"x"}'  # "needs you to sign in"
curl -s "https://8kedu.com/api/catalog/feed?limit=1" | head -c 80                          # JSON, not index.html
curl -s https://8kedu.com/v/kCc8FmEb1nY | grep -c 'og:url'                                # 1
curl -s https://8kedu.com/ | grep -o '/assets/index-[^"]*'                                 # new hash = new build is live
```

## Things that went wrong before, so check for them

- **Blank page after a deploy (2026-12-07).** `index.html` had no Cache-Control, so browsers kept an old copy naming asset hashes the deploy had removed, and nginx answered the missing `.js` with `index.html` (text/html), which the browser refuses to run. The site now sends `Cache-Control: no-cache` on the app shell, cache `/assets/` as immutable, and 404 a missing asset. Keep that if you touch the static `location` blocks. Check: `curl -sI https://8kedu.com/ | grep -i cache-control` → `no-cache`.

- **Secrets in the build.** Vite's `publicDir` is `data/`, so anything in `data/` ships. `data/.cloud_endpoint.json` (the DGX key) was public until 2026-12-01. The vite config now drops dotfiles, `*.log` and `*.lock`, `scripts/check-build.sh` fails the deploy on them, and nginx 404s dotfiles. Never put a secret in `data/` under a name that doesn't start with a dot.
- **Anonymous spend.** With an OpenRouter default backend, any endpoint that runs a model must require a signed-in, non-anonymous account (`_authenticated_handle`) and spend or quota credits. Re-run the two POST checks above after touching serve.py.
- **8kedu.com used to have no `/api` route**, so the app silently got `index.html` from API calls. If a page says "catalog API offline", check the nginx location first.
- **The stale-site question.** "Why isn't my change on 8kedu.com?" means it wasn't deployed. Check `git log -1 origin/main` against `data/.deployed-sha` and the asset hash.
- Playwright/Chrome can't run as root here, so visual checks have to be done by the user. Say so; don't claim you saw the page.
