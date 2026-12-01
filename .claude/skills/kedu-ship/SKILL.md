---
name: kedu-ship
description: The 8kEdu way to take work from a branch to merged-and-tracked - branch off dev, PR into dev, wait for CI, merge, then update Linear (team 8KE). Use when asked to push, open a PR, merge, "finish up issues", "close them in Linear", or when coordinating several parallel builders (worktree subagents) whose branches must land on dev.
---

# Ship a change in 8kEdu

## Branch, PR, CI, merge

- Default branch is **`dev`** (`main` is an old, diverged branch; don't target it unless asked).
- Branch from up-to-date dev: `git checkout dev && git pull --ff-only && git checkout -b feat/<thing>`.
- Commit style is in `AGENTS.md`: short imperative `feat:` / `fix:` / `ci:` / `docs:` subject, a body that says why. End commits with the session's attribution lines.
- Before pushing, scan the diff for secrets:
  `git diff origin/dev..HEAD | grep -nE "^\+.*(sk-[A-Za-z0-9]{10}|(api_key|token|secret)\s*[:=]\s*['\"][A-Za-z0-9_-]{16})"`
  (X's OAuth example vector in `tests/test_xclient.py` is public documentation, not a leak.)
- `gh pr create --base dev`, then `gh pr checks <n> --watch` (run it in the background). CI = python (`uv run pytest`), app (`npm ci && npm test` + build + leak check), extension (Playwright). Merge with `gh pr merge <n> --merge --delete-branch` only when green.
- Gate the merge on the watch's own exit code. `gh pr checks --watch | tail && gh pr merge` merges even when a check failed, because the pipe's status is tail's. Use `gh pr checks <n> --watch >/dev/null; [ $? -eq 0 ] && gh pr merge ...`.
- Extension tests (Playwright) have raced the slower GitHub runner before. If one fails on a change that can't affect it, fix the race (poll with `expect.poll`, give background work longer) rather than re-running until it passes.
- A PR opened before a workflow existed never gets checks. Push the same commits to a new branch, open a new PR, close the old one as superseded.
- **Force-push is blocked** in this environment. After rebasing a pushed branch, push it under a new name (`git push origin HEAD:refs/heads/<branch>-v2`) and replace the PR, rather than trying to force.
- Merged into dev is not live: follow the `kedu-deploy` skill.

## Several builders in parallel

- Give each a worktree (`isolation: "worktree"`) and one group of issues, with hard limits in the brief: no push; no nginx / pm2 / crontab / `.env` / `app/dist*`; no applying Supabase migrations; no real calls to X, OpenRouter or Supabase prod; no hunting for credentials.
- Worktrees can fail to create when several start at the same instant ("failed to read ... commondir"). Just retry the one that failed.
- Integrate yourself, one branch at a time: rebase onto the latest dev, run all three suites, push, PR, CI, merge. Expect conflicts in `serve.py` imports and in `app/src/App.jsx` / `lab.jsx` (the sidebar `AppShell` wraps every main view). When a conflict spans several commits, send it back to the builder that wrote the branch.

## Linear (workspace 8KEdu, team key 8KE)

Reached through the claude.ai Linear connector. Statuses: Backlog, Todo, In Progress, In Review, Done, Canceled, Duplicate.
- Before starting a teammate's issue, comment "Taken over by Andy's session (date): ..." on it.
- Close an issue as **Done** only after its PR is merged **and** you have checked it yourself. Attach the PR with `links`.
- Built but not live because it needs the user (credentials, dashboard settings, a migration to apply) → **In Review**, with a comment listing exactly what's missing.
- Leave non-code issues open with a reason (credit applications, process cadence, research spikes needing a decision).
- Linear syncs issues to GitHub (issue #40 appeared from 8KE-35). The repo is private, but don't put secret values in issue text.
- New work that shipped without an issue: create one, mark it Done, link the PR.
