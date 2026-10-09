# Agent guide

Conventions for anyone (human or agent) working in this repo.

## Code comments

Let the code speak for itself. Do **not** write comments that describe *what* the
code does — clear names, small functions, and obvious structure should make that
unnecessary. If a comment is restating the line below it, delete it and, if the code
wasn't clear enough on its own, improve the code instead (rename, extract, simplify).

Only add a comment when it captures something you genuinely cannot read from the code:

- **why** a non-obvious choice was made — a workaround, an ordering constraint, a
  perf tradeoff, a deliberate deviation from the obvious approach
- an **external gotcha** — an API quirk, a service limit, a spec/RFC reference
- a **pointer** to related code when the connection isn't visible locally
  (e.g. `see agent/db.py cache_get`)

Keep them short. Prefer one line. A paragraph of narration above a function is a
smell — move the durable parts into a docstring and cut the rest.

This applies to every language here: Python, JS/JSX, SQL, shell.

## Extension development is one command

The extension (`extension/`) has no build step, and its dev loop must stay a single command:

```bash
cd extension && npm install   # once, after a clone
npm run dev                   # every session
```

`npm run dev` loads the extension into a Chromium browser and reloads it on save, via `web-ext`
(details and the reload caveats live in `extension/README.md`). Keep it that way:

- **No required setup beyond install.** The browser binary comes from each developer's own
  `~/.web-ext-config.mjs` or a `WEB_EXT_*` variable — never from a committed path, so no
  teammate is forced onto one browser.
- **If a build step ever becomes necessary, it happens inside `npm run dev`.** The command stays
  the only thing anyone types.
- **Don't split the loop.** No "start the watcher, then start the browser" two-step, and no
  per-command environment. `dev:fresh` exists only as a profile variant of `dev`.
