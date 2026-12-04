#!/usr/bin/env bash
# Guards shared by the containment scripts. Keep them side-effect free so tests can source
# this file and call the pure checks directly.

valid_video_id() {
  [[ "${1:-}" =~ ^[A-Za-z0-9_-]{11}$ || "${1:-}" =~ ^up-[0-9a-f]{12}$ ]]
}

require_video_id() {
  valid_video_id "${1:-}" || { echo "refusing: invalid video id '${1:-}'" >&2; exit 2; }
}

require_limit() {
  [[ "${1:-}" =~ ^[0-9]+$ ]] && [ "${1:-0}" -gt 0 ] \
    || { echo "refusing: invalid frame limit '${1:-}'" >&2; exit 2; }
}

require_internal_network() {
  local net="${1:-}" internal
  [ -n "$net" ] || { echo "refusing: no network name" >&2; exit 2; }
  internal="$(docker network inspect --format '{{.Internal}}' "$net" 2>/dev/null || true)"
  [ "$internal" = "true" ] \
    || { echo "refusing: docker network '$net' is not internal (found '${internal:-missing}')" >&2; exit 2; }
}
