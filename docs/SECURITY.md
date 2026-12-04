# Security

## Database and RLS

The publishable (anon) key is handed to every browser by `/pub/config`, so the schema must
treat it as public. The baseline migration (`20260718231310_remote_schema.sql`) granted
`anon` and `authenticated` `DELETE, INSERT, SELECT, UPDATE` on every public table — plus
`TRUNCATE` through `GRANT ALL` — and set default privileges that repeated the grant for
every future table. RLS was enabled only on `videos` (`20261201120000_video_ownership.sql`)
and `frames` (`20260729223941_frames_storage.sql`). With the publishable key alone, a
visitor could therefore read and rewrite `learners`, `goals`, `mastery`, `runs`,
`monitored_channels`, `concepts`, `inference_cache`, `transcripts`, `artifacts_pub`,
`votes`, `widget_events`, and the whole `kg_*` graph.

`20261203120000_public_api_lockdown.sql` closes that:

- Default table, sequence and routine privileges for `anon` and `authenticated` are revoked,
  so new tables no longer inherit write access.
- All client grants are revoked on the private tables, and RLS is enabled on all of them
  (deny-by-default; `service_role` bypasses RLS and keeps its grants).
- The only client-reachable tables are now `videos` (public pipeline rows readable by
  everyone, owner edits/deletes for signed-in owners) and `votes`.
- `votes` is select+insert only: counts are public, an insert must carry
  `voter = auth.uid()::text`, and update/delete are not granted or policied.
- `anon`'s leftover `DELETE` privilege on `videos` is revoked.
- The `frames` bucket stays private with no `storage.objects` policy; keyframes are read
  server-side with the secret key.

There are no `SECURITY DEFINER` functions in the migrations, so no pinned `search_path` is
missing. `tests/test_rls_grants.py` replays every migration (grants, revokes, RLS, policies)
and fails if a table loses RLS, a client gets a write without a matching policy, or the
publishable key reaches a private table.

### Decisions for a human

- **High — `/agent/*` is publicly proxied.** `docs/DEPLOY_ON_SERVER.md` forwards
  `/agent/` to `agent/api.py`, which has no authentication: anyone can read
  `/agent/state`, `/agent/perf?scope=all`, `/agent/library` and trigger
  `POST /agent/tick`. Needs an auth gate or a separate operator-only listener.
- **High — `/pub/artifact` and `/pub/fork` accept a caller-supplied `owner` with no
  session.** They write `artifacts_pub` through the service connection, so the RLS lockdown
  does not cover them: anyone can publish or remix as another owner and poison the feed.
  `/pub/vote` likewise accepts any `voter` string server-side. Decide whether these routes
  should require a Supabase session (the browser already has one for voting).
- **Medium — the catalog API trusts a client-supplied follower id.** `catalog_feed.owner`
  and `catalog_follow.follower` are plain strings from the request, so follow/unfollow and
  custom-feed ownership can be spoofed if an id is known. It is a separate database reached
  only by the server, so the publishable key cannot touch it, but the API still needs an
  identity if feeds are meant to be private.
- **Low — `agent/db_rest.py` still falls back to `SUPABASE_PUBLISHABLE_KEY`.** After this
  migration its writes fail unless `SUPABASE_SECRET_KEY` is set (the video-ownership
  migration already made the secret key a precondition). Consider removing the fallback so
  a misconfigured sandbox fails loudly instead of silently losing privileges.
