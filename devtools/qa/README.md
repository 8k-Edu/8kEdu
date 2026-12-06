# qa

CI helpers for turning a red test run into something tracked.

## `file-issue.mjs`

Reads `extension/test-results/console-errors.json` (written by `extension/tests/console.js` when the
console guard fails) and files one Linear issue per distinct error signature. The signature lives in
the title, `[qa-<hash>]`, so the same failure recurring nightly files one issue, not one a night.
Known owners are assigned; `devtools/qa/owners.json` maps GitHub login → Linear user id, and
`QA_DEFAULT_ASSIGNEE` sets a fallback.

```bash
LINEAR_API_KEY=... \
QA_PR_AUTHOR=nickscip \
QA_RUN_URL=https://github.com/8k-Edu/8kEdu/actions/runs/123 \
node devtools/qa/file-issue.mjs
```

It is a no-op when the artifact or the credential is missing, so `ci.yml` can call it after any
failure.

## Linear credential

The script accepts either:

- `LINEAR_API_KEY` — a personal API key, sent as `Authorization: <key>`. Simplest for CI. Create it
  scoped to team **8KE** with the **Create issues** permission only (Linear supports restricted keys
  per team); a full-access key is overkill for this.
- `LINEAR_ACCESS_TOKEN` — an OAuth access token, sent as `Bearer <token>`. Tokens expire in 24h, so
  only use this if you also refresh them.

An OAuth app installed with `actor=app` behaves like a bot user and **does not consume a Linear
seat**, which is the clean long-term answer; it costs nothing on any plan. It needs a token refresh
step before it can sit in CI unattended.

## Owners

`owners.json` exists so the PR author owns the filed issue. Add a colleague by finding their Linear
user id (Settings → Profile, or the `users` GraphQL query) and keying it by their **GitHub** login.
An unmapped author files the issue unassigned rather than guessing.
