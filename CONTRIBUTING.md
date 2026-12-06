# Contributing to 8kEdu

Thanks for helping. The conventions below are a summary; [AGENTS.md](AGENTS.md) is the single
source for them and wins if the two ever disagree.

## Workflow

1. Branch off `dev`.
2. Keep one concern per PR. A bug fix, a feature, and a refactor are three PRs.
3. Run all three test suites (below) and make sure they pass.
4. Open the PR into `dev`.
5. Merge with a merge commit, then delete the branch.

## Bugs

Bugs live in Linear, team **8KE**, with the `bug` label. File through the GitHub form
(`.github/ISSUE_TEMPLATE/bug.yml`) and link any existing Linear issue; Linear syncs the two, so
triage and discussion happen in Linear, not in the GitHub thread.

Priority is severity: **P0** outage, data loss, or the pipeline is down; **P1** a main flow is
wrong with no workaround; **P2** a flow is wrong but has a workaround; **P3** cosmetic. Set it
during triage, not when filing.

**Weekly triage (30 minutes).** Work the new `bug` issues oldest first: reproduce or ask for the
missing step, close duplicates and non-bugs with a reason, set priority and an owner. P0/P1 go to
Todo now; P2/P3 stay in Backlog until they have a slot. A fix is Done only after it is checked on
`dev`.

**Bug bash — the last 3 days before a release.**

1. Feature freeze; only `fix:` and `docs:` PRs merge into `dev`.
2. Triage every open P0/P1, plus anything filed since the last release, and re-check severity.
3. Verify each fix on `dev` by hand; browser-chrome behavior goes through `brave-probe.mjs`.
4. Close the loop: comment the verification on the Linear issue, then move it to Done.

## Dependencies

Dependabot opens weekly PRs, grouped for minor/patch updates. Cooldowns keep us off
fresh releases: 3 days for patches, 7 for minors, 30 for majors. `uv` also refuses to
resolve anything published in the last 7 days (`exclude-newer` in `pyproject.toml`), so
a bad upload has time to be yanked before it reaches a lockfile. Override that once for
a deliberate hotfix with `UV_EXCLUDE_NEWER=false uv lock`.

- Merge minor/patch PRs once CI is green.
- Never auto-merge a major. Read the changelog, check for breaking changes, and run the
  full Python, app and extension suites on its own PR.
- One lockfile per package directory (`package-lock.json` for npm); do not add a second
  package manager's lockfile alongside it.

## Commit messages

Conventional commits: a short imperative subject with a type prefix, then a body that explains
why the change is needed and anything a reviewer could not see from the diff.

```text
fix: keep data/'s dotfiles, logs and locks out of the build

data/ is Vite's publicDir, so anything an operator leaves there was copied into dist/.
```

Common types: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`.

## Tests

Run all checks before opening a PR:

```bash
uv sync && uv run pytest                        # Python suite
uv run ty check                                 # Python types (strict)
(cd app && npm install && npm test)             # app unit tests
(cd app && npm run typecheck)                   # app types (strict)
(cd app && npm run lint)                        # app type-aware lint
(cd extension && npm install && npm test)       # extension end-to-end suite
(cd extension && npm run typecheck)             # extension types (strict)
(cd extension && npm run lint)                  # extension type-aware lint
```

The extension suite needs a Playwright Chromium (`npx playwright install chromium`). Behavior that
depends on browser chrome (side panel open and close, user gestures, native closes) cannot be
exercised headlessly; confirm it with `node extension/tests/brave-probe.mjs` before calling it
fixed.

As root, `tests/test_frame_resolver.py::ResolveFrameTests::test_read_only_directory_falls_back_to_the_cache_dir`
fails because root ignores directory permissions. Run the suite as a normal user.

## Extension development

```bash
cd extension && npm install    # once, after a clone
npm run dev                    # every session
```

`npm run dev` loads the extension into a Chromium browser and reloads it on save. Keep that a
single command: no required setup beyond `npm install`, no committed browser path, and if a build
step is ever needed it runs inside `npm run dev`. See [AGENTS.md](AGENTS.md) and
[extension/README.md](extension/README.md).

## Code comments

Let the code speak for itself. Do not write comments that describe what the code does; improve
names and structure instead. Comment only what the code cannot say: why a non-obvious choice was
made, an external gotcha (API quirk, service limit, spec reference), or a pointer to related code
elsewhere. Keep them short. This applies to Python, JS/JSX, SQL, and shell alike. The full policy
is in [AGENTS.md](AGENTS.md#code-comments).

## Keep it lean

The repository is public and meant to stay small. Never commit:

- agent-workflow artifacts (plans and specs written by skills);
- editor or OS junk such as `.DS_Store`;
- demo assets once their demo has passed (delete them, do not archive);
- generated data beyond the committed sample in `data/`;
- secrets: `.env` is gitignored; document new settings in `.env.example` instead.

## Adding a widget kind

### Built-in

A built-in widget kind touches three places that must agree:

1. `app/src/widgets.tsx`: write the component and register it in the `WIDGETS` map.
2. `analyze.py`: add the kind to `ALLOWED` and teach `valid()` what a well-formed spec of that
   kind looks like, so the pipeline accepts it.
3. The concept/widget spec JSON Schema, `docs/plugin-api/concept.schema.json`: add the kind to
   `$defs.builtinKind` (`tests/test_plugin_api.py` keeps it equal to `ALLOWED`) and describe its
   params in an `if`/`then` rule. Add it to the reserved list in `manifest.schema.json` too, so
   no plugin can claim it.

Add tests for the validation (`tests/`) and any pure rendering logic (`app/src/*.test.js`).

### Third-party

A widget kind that lives outside this repository is a plugin: a manifest plus a page the app
renders in a sandboxed iframe. See [docs/plugin-api/README.md](docs/plugin-api/README.md) and
the example in `docs/plugin-api/example/`.

## License

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
