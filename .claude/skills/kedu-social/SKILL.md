---
name: kedu-social
description: Run 8kEdu's social growth pipeline - the weekly "analyzed video to X" post, its quality gate, the post log, share pages with link previews, and taking it from dry-run to live. Use for "post to X", "why didn't it post", "go live on X", "social growth", "schedule posts", link-preview problems, or choosing a scheduler like TryPost or Postiz.
---

# 8kEdu on social

## What exists (merged in PR #43)

- **Share pages:** `GET /v/<id>` on serve.py returns the app with that video's `og:` and `twitter:card` tags (`agent/video_page.py`). nginx routes `/v/` on 8kedu.com and `/8kedu/v/` on dev.perspectivity.co. Uploads (`up-…` ids) never get one.
- **Copy:** `agent/xpost.py` writes a hook, 2–3 bullets and hashtags from `concepts.json`, then appends the share link. Length uses X's weighted count (a link counts 23, `•` counts 2). There's a template fallback when the LLM is down.
- **Quality gate:** a video needs at least `KEDU_XPOST_MIN_WIDGETS` (5) valid specs and a transcript, and no widget timed outside the video or with an empty explanation. A skip is logged and never posts.
- **Client:** `agent/xclient.py` uses only the standard library (OAuth 1.0a, `POST /2/tweets`, v1.1 media upload). It's **dry-run unless `--live` or `X_POST_LIVE=1`**.
- **Log:** every attempt goes to `data/xposts.jsonl`. `GET /agent/xposts` and the dashboard's "Posted to X" panel show it.
- **Weekly job:** `xpost.weekly_job()` runs on the curator heartbeat, one video per week. `KEDU_XPOST_WEEKLY=0` turns it off.

```bash
uv run python -m agent.xpost --video kCc8FmEb1nY --no-llm            # dry-run, prints the post
uv run python -m agent.xpost --video kCc8FmEb1nY --check-link         # also checks the share page resolves
uv run python -m agent.xpost --weekly                                 # run this week's job now
uv run python -m agent.xpost --video <id> --live                      # real post (needs X keys)
```

## Going live on X (Linear 8KE-8 and 8KE-9 stay In Review until this is done)

1. The user creates an X developer app with **Read and Write** access, then regenerates the access token.
2. Put `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN` and `X_ACCESS_SECRET` in `.env`. Never ask for them in chat, and never go looking for them.
3. Make one manual `--live` post and confirm `link_resolved: true` in the log.
4. Then set `X_POST_LIVE=1`.

If X refuses the v1.1 media upload, posts go text-only and the log records `media_error`.

## Schedulers for more platforms (decision pending with the user, as of 2026-12-01)

- **TryPost** (github.com/trypostit/trypost): AGPL, and free and fully featured when self-hosted. It's Laravel plus Postgres plus Redis in Docker, about 1–2 GB RAM.
  - **Platforms:** X, LinkedIn, Bluesky, Mastodon, Threads, YouTube, Instagram, TikTok and more. Bluesky and Mastodon need no developer keys.
  - **Agent access:** an MCP server at `{APP_URL}/mcp/trypost` (OAuth in a browser) and a REST API (`Authorization: Bearer`, Settings → API, 60 requests/min).
  - **X still needs our own X app keys** even through TryPost.
  - **Proposed:** self-host at a subdomain such as `post.8kedu.com`, then point the weekly job at TryPost's `POST /api/posts` so one run posts everywhere. Needs the user's go-ahead plus a DNS/ingress entry.
- **Postiz:** hosted MCP at `https://mcp.postiz.com/mcp`, key in a Bearer header. The user adds it themselves:
  `claude mcp add --transport http -s user postiz https://mcp.postiz.com/mcp --header "Authorization: Bearer <key>"`.

## Sign in with ChatGPT is not a social login

OpenAI only allows ChatGPT-plan sign-in for apps running on the user's own machine (loopback redirect). A hosted site needs partner approval: https://openai.com/form/sign-in-with-chatgpt-interest/. Don't build a hosted version without approval. The website's dialog explains this and points to the extension.
