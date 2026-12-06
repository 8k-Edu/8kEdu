# qa

CI helpers for turning a red test run into something tracked.

## `file-issue.mjs`

Reads `extension/test-results/console-errors.json` (written by `extension/tests/console.js` when the
console guard fails) and files one Linear issue per distinct error signature. The signature lives in
the title, `[qa-<hash>]`, so a recurrence dedupes while the previous issue is open; once it is Done or
Canceled a recurrence files again.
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

App-actor tokens cannot assign an issue to a member, so the filer posts an owner mention as a comment
instead — mentions notify, descriptions do not. Personal keys and user-actor tokens assign normally.

## Owners

`owners.json` exists so the PR author owns the filed issue. Add a colleague by finding their Linear
user id (Settings → Profile, or the `users` GraphQL query) and keying it by their **GitHub** login.
An unmapped author files the issue unassigned rather than guessing.
