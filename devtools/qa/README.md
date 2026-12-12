# qa

CI helpers for turning a red run into a tracked Linear issue.

## `file-issue.mjs`

Files Linear issues in team 8KE. Every lane uses the same script; `QA_KIND` picks the title prefix,
label and default artifact.

| `QA_KIND` | Title prefix | Label | Payload |
|---|---|---|---|
| `test` (default) | `[qa-<sig>]` | `ci` | console-error artifact |
| `visual` | `[visual-<sig>]` | `ci` | console-error artifact, else summary |
| `nightly` | `[nightly]` | `ci` | summary |
| `quality` | `[quality]` | `ci` | summary |
| `deploy` | `[deploy]` | `deploy` | summary |
| `uptime` | `[uptime]` | `uptime` | summary + failed lines |

`test` is the historical path: `ci.yml` calls it with no `QA_KIND`, reads
`extension/test-results/console-errors.json` (written by `extension/tests/console.js` when the
console guard fails), and files one issue per distinct error signature.

Summary lanes pass one small JSON artifact:

```json
{ "summary": "Production health check failing",
  "runUrl": "https://github.com/8k-Edu/8kEdu/actions/runs/123",
  "details": ["prod-site https://8kedu.com/api/health (HTTP 502)"] }
```

`QA_SUMMARY` and `QA_RUN_URL` override `summary` and `runUrl`; `QA_ARTIFACT` overrides the artifact
path and accepts either an array of errors or `{ "errors": [...] }`. An artifact with errors files
signature issues; otherwise the summary files a single issue per kind. An unknown kind exits 2.

Dedupe is by the bracketed token in the title, so a recurrence refiles only once the previous issue
is Done or Canceled. For summary kinds that means one open issue per kind (uptime, nightly, …);
`QA_TITLE_PREFIX` and `QA_LABEL` override the kind defaults. `QA_MODE=recover` finds the open issue
for the kind and comments the recovery run URL instead of filing, which is what `uptime.yml` does
when the endpoints pass again.

```bash
QA_KIND=uptime \
QA_ARTIFACT=uptime-failures.json \
QA_RUN_URL=https://github.com/8k-Edu/8kEdu/actions/runs/123 \
LINEAR_CLIENT_ID=... LINEAR_CLIENT_SECRET=... \
node devtools/qa/file-issue.mjs
```

A missing artifact or credential is a no-op, so a failure step can call it unconditionally.
`QA_DRY_RUN=1` prints the titles and labels without calling Linear.

Known owners are assigned; `owners.json` maps GitHub login → Linear user id, and
`QA_DEFAULT_ASSIGNEE` sets a fallback.

## Linear credential

CI uses an **OAuth2 app with client-credentials tokens**, so there is no personal key and no
refresh token to rotate. Each run asks Linear for a fresh app-actor token (valid 30 days, but the
token is not stored), and the issues are authored by the app rather than a person.

One-time setup (workspace admin):

1. Linear → Settings → API → **Create OAuth2 application**
   ([direct link](https://linear.app/settings/api/applications/new)).
2. Enable **client credentials tokens** on the app (required; the grant is rejected otherwise).
3. Grant the app access to team **8KE** on the app's details page if the team is private —
   app-actor tokens otherwise see only public teams.
4. Add repository secrets:
   - `LINEAR_CLIENT_ID`
   - `LINEAR_CLIENT_SECRET`

`file-issue.mjs` still accepts `LINEAR_API_KEY` for a local run, but client credentials win when both are present — CI keeps the key secret for compatibility and can drop it once the OAuth path is confirmed.

The token's scopes are `read`, `issues:create` and `comments:create`. It can open an issue and
comment, but not close or edit one, so recovery is a comment on the open issue and closing stays a
human's action. Widening the scope would let the filer close issues, at the cost of a token that can
rewrite everything in the team.

App-actor tokens cannot assign an issue to a member, so the filer posts an owner mention as a comment
instead — mentions notify, descriptions do not. Personal keys and user-actor tokens assign normally.

## Owners

`owners.json` exists so the PR author owns the filed issue. Add a colleague by finding their Linear
user id (Settings → Profile, or the `users` GraphQL query) and keying it by their **GitHub** login.
An unmapped author files the issue unassigned rather than guessing.
