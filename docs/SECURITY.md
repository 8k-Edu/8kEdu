# Security

## Public API authorization

`docs/DEPLOY_ON_SERVER.md` proxies `/agent/` and `/pub/` from nginx straight to
`agent/api.py`, so everything below is reachable from the internet. The API now makes its
own authorization decisions rather than relying on the proxy.

### Agent API

A caller is an operator when the bearer token is a live Supabase session whose email is on
`KEDU_ADMINS` or `KEDU_TEAM`. An unset allowlist admits nobody, because sign-up is open and
authentication alone is not a privilege.

Operator-only:

- `POST /agent/tick`
- `POST /agent/kg/build`
- `POST /agent/recursion/replay`
- `GET /agent/perf` for any scope other than `mine` (the global telemetry view)

A missing token gets `401`; a verified account that is not on an allowlist gets `403`.

Still anonymous, because the public dashboards render them:

- `GET /agent/health`, `/agent/containment`, `/agent/vllm_metrics`, `/agent/xposts`
- `GET /agent/graph`, `/agent/recursion`
- `GET /agent/state` and `/agent/perf?scope=mine` — both read the `AGENT_HANDLE` workspace
  (default `demo`), which is the public autonomy demo, not another learner's rows
- `GET /agent/library` — the shared gallery that Explore and the home page load

`POST /agent/learn/propose` and `POST /agent/learn/choose` also remain anonymous. They are
the public "learn anything" demo and write only the shared `AGENT_HANDLE` goal and
curriculum. That means an anonymous caller can replace the demo course and trigger a video
search. Options: require any verified account, require an operator, or keep the open demo.
Recommended default once Learn has a sign-in control: require a verified, non-anonymous
account. The handlers are not per-user isolated today, so an account gate is about abuse,
not privacy.

### Community API

`POST /pub/artifact` and `POST /pub/fork` no longer read an `owner` from the body. The owner
is `auth-<uid>` from the verified session, or the server's `anon` identity when no token is
sent. A present but invalid token is rejected with `401`. Anonymous publishing and forking
stay open so the one-tap share flow keeps working; an anonymous caller can no longer publish
or remix as a signed-in user. If feed spam becomes a problem, require a session on both
routes — the browser already attaches one when it has it.

`POST /pub/vote` binds a verified session to its `auth.uid` string. Without a session the
voter is `anon:<browser label>`, so a client-supplied value cannot collide with a real
account id. Anonymous voting is best-effort and not sybil-resistant: the label is chosen by
the browser. Votes made through the Supabase client are still enforced by the `votes` RLS
policy. Requiring an account for server-side voting is the stronger option if vote integrity
matters more than the anonymous demo.

### Catalog follows and custom feeds

The catalog is a separate database reached only by `serve.py`; the publishable key cannot
touch it. Follows and custom-feed ownership are browser-scoped by design today: the Explore
UI stores a random `kedu.follower` id and sends it with each request. The API reserves the
`auth-` prefix for verified sessions, so a browser cannot claim an account id, and when a
request does carry a valid Supabase token the follower key becomes that account's
`auth-<uid>` and the body `follower` is ignored. The Explore UI does not attach a token yet,
so its follows remain anonymous and can be spoofed by anyone who learns the local id. That
is acceptable while follows are public and carry no privileges; making feeds private means
wiring the Explore UI to the account session and migrating the local ids.

### Decisions for a human

- **Learn mutations** (`/agent/learn/propose`, `/agent/learn/choose`) are still anonymous.
  Recommended: require a verified non-anonymous account once the Learn screen can sign in.
- **Anonymous publishing and voting** remain open by design. Recommended default: keep them
  for the demo, and revisit if the feed is abused.
- **Catalog follows** remain browser-scoped. Recommended default: keep them anonymous; they
  are not private data.
