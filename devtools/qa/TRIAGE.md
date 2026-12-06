# Console errors are failures

The extension suite fails any test whose page logs a console error, throws an uncaught page
error, or fails a request. `extension/test-results/console-errors.json` holds one entry per
distinct error from the failed run:

```json
{ "test": "...", "file": "...", "url": "...", "kind": "console.error", "text": "...",
  "stack": "...", "timestamp": "...", "count": 1 }
```

## When a run goes red

1. Read the console block in the Playwright output, or the artifact above, and reproduce with
   `cd extension && npx playwright test tests/<file>.spec.js -g "<test title>"`.
2. Open one Linear issue in team 8KE via the Linear MCP in this agent session:

   - Title: `Console error in <spec>: <first error text>`
   - Body: the failing test and file, every deduplicated error (kind, text, url, stack), and the
     command that reproduces it.

3. Leave the test red until the issue is fixed.

## If it is noise

Only genuinely environmental noise belongs in `extension/tests/console-allowlist.json` — a
fixture request the real site would answer, for example. Add the narrowest match (exact text or a
targeted regex), a `reason`, and the issue ref if one exists:

```json
{ "match": "GET https://www.youtube.com/api/stats — net::ERR_ABORTED", "reason": "fixture never answers the stats beacon" }
```

Never allowlist broad patterns such as `.*`, and never allowlist a real app error to get green.
