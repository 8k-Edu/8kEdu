# Security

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
- **Learner credentials.** BYOK API keys, the Sign-in-with-ChatGPT session and server-side
  preferences live in process memory (`serve.py` `_byok_keys`, `_siwc_session`, `_prefs`) and
  are lost on restart. They are never written to disk and never returned — endpoints report
  only which providers are held. The operator-set cloud endpoint is the exception: its key is
  written to the gitignored `data/.cloud_endpoint.json`, now created `0600`; reads expose only
  the endpoint and model, and a URL carrying `user:password@` is rejected.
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

### Residual risks

| Severity | Risk |
|---|---|
| High | `/api/login` has no rate limiting or lockout and is reachable on the hosted site. A weak `KEDU_ADMIN_PASS` can be brute-forced; the resulting admin token lasts 30 days and cannot be revoked without a restart. Use a long random password and rate-limit or IP-allowlist the route at nginx. |
| High | If `KEDU_BYO` is left at its default (`1`) on a shared server, `/api/siwc/status` returns this machine's minted 8kEdu session bearer and email to any caller that omits `Origin` (curl, a non-browser client), because a missing Origin is treated as a trusted local caller. Set `KEDU_BYO=0` on anything that is not the learner's own machine, or block `/api/siwc/*` at nginx. |
| High | `agent/api.py` is proxied publicly at `/agent/*` and `/pub/*` with `allow_origins=["*"]`. Its write endpoints (`/agent/tick`, `/agent/kg/build`, `/pub/artifact`, `/pub/vote`, `/pub/fork`) need no account, so any visitor can start agent work or write community rows. It is a demo surface, not an authenticated one. |
| Medium | `.env` is executed as shell by `run.sh`. Anyone who can write the file can run commands as the service user; keep it `0600` and owned by that user. `data/.cloud_endpoint.json` holds a key and needs the same protection. |
| Medium | Extension bearer tokens and the dashboard's Supabase session are stored unencrypted in `chrome.storage.local` (extension) and localStorage (dashboard SDK). Any code running as the same OS user or extension can read them; sign-out clears the extension copy but not the Supabase refresh token. |
| Medium | The public community feed returns each artifact's `owner` handle (`auth-<uuid>`, `guest-xxxx` or a caller-supplied string). It is pseudonymous, but it links a learner's posts across videos; strip it when the feed becomes more than a demo. |
| Low | An uploaded video is private only through its unguessable 48-bit `up-<12-hex>` id. The id is a hash of uploader handle plus bytes, so someone who already knows the file and handle could confirm it. Treat share links as unlisted, not access-controlled. |
| Low | `/tmp/8kedu-logs`, `data/xposts.jsonl` and pm2 logs are plaintext on the host. Error text is now redacted, but learner prompts, transcripts and post copy can still appear in them. |
| Low | Git history contains a former developer's home-directory path and a few `@perspectivity.co` test addresses. They are not credentials, but they are public and would need a history rewrite to remove. |
| Info | Gitleaks scans only the pushed/PR commit range in CI, not every commit on every run. `.gitleaks.toml` also permanently allows X's public documentation example keys, which appear in tests. |
