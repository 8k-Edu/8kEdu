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

wait_gateway_running() {
  local gateway="${1:-}" status="" tries=0
  [ -n "$gateway" ] || { echo "refusing: no gateway name" >&2; exit 2; }
  while [ "$tries" -lt 10 ]; do
    status="$(docker inspect --format '{{.State.Status}}' "$gateway" 2>/dev/null || true)"
    if [ "$status" = running ] && [ "$tries" -ge 1 ]; then return 0; fi
    case "$status" in exited|dead) break ;; esac
    tries=$((tries + 1))
    sleep 0.5
  done
  echo "gateway '$gateway' is not running (status: ${status:-missing})" >&2
  docker logs "$gateway" 2>&1 | tail -40 >&2 || true
  exit 1
}


now_ms() {
  python3 -c 'import time; print(int(time.time() * 1000))'
}

image_size_bytes() {
  docker image inspect --format '{{.Size}}' "$1" 2>/dev/null || echo 0
}

record_image_build() {
  local image=$1 duration_ms=$2 size=$3 root meta
  root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
  meta=$(printf '{"image":"%s","size_bytes":%s}' "$image" "${size:-0}")
  bash "$root/scripts/record-ops-event.sh" image_build ok "$duration_ms" "$meta" >/dev/null 2>&1 || true
}

build_image() {
  local image=$1 dockerfile=$2 start end size
  start=$(now_ms)
  docker build -q -f "$dockerfile" -t "$image" . >/dev/null
  end=$(now_ms)
  size=$(image_size_bytes "$image")
  record_image_build "$image" "$((end - start))" "$size"
}
