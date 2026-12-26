#!/usr/bin/env bash
# Shared by backup-db.sh and restore-db.sh. Sourcing it has no side effects.

db_die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

db_load_env() {
  local file=$1 line key value
  [[ -r $file ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    line=${line#"${line%%[![:space:]]*}"}
    case $line in
      ''|'#'*) continue ;;
      'export '*) line=${line#export } ;;
    esac
    [[ $line == *=* ]] || continue
    key=${line%%=*}
    key=${key%"${key##*[![:space:]]}"}
    [[ $key =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [[ -n ${!key:-} ]] && continue
    value=${line#*=}
    value=${value#"${value%%[![:space:]]*}"}
    value=${value%"${value##*[![:space:]]}"}
    case $value in
      \"*\") value=${value:1:${#value}-2} ;;
      \'*\') value=${value:1:${#value}-2} ;;
    esac
    export "$key=$value"
  done < "$file"
}

db_redact_url() {
  printf '%s\n' "$1" | sed -E 's#(://)[^/@]*@#\1***@#'
}

db_require_cmd() {
  command -v "$1" >/dev/null 2>&1 || db_die "$2"
}

db_check_dir() {
  local dir=$1 probe=$1 parent
  if [[ -d $dir ]]; then
    if [[ ! -w $dir ]]; then
      printf 'error: backup directory is not writable: %s\n' "$dir" >&2
      return 1
    fi
    return 0
  fi
  while [[ ! -e $probe ]]; do
    parent=$(dirname -- "$probe")
    [[ $parent == "$probe" ]] && break
    probe=$parent
  done
  if [[ ! -d $probe || ! -w $probe ]]; then
    printf 'error: cannot create %s (nearest existing path %s is not a writable directory)\n' \
      "$dir" "$probe" >&2
    return 1
  fi
}

prune_glob() {
  local dir=$1 keep=$2 pattern=$3 path
  local -a files=()
  local i=0 sorted
  if [[ ! $keep =~ ^[1-9][0-9]*$ ]]; then
    printf 'error: retention must be a positive integer, got %s\n' "$keep" >&2
    return 2
  fi
  shopt -s nullglob
  for path in "$dir"/$pattern; do
    files+=("$path")
  done
  shopt -u nullglob
  if ((${#files[@]} <= keep)); then
    return 0
  fi
  sorted=$(printf '%s\n' "${files[@]}" | LC_ALL=C sort -r)
  while IFS= read -r path; do
    i=$((i + 1))
    if ((i > keep)); then
      rm -f -- "$path" || return 1
      printf 'pruned %s\n' "$path"
    fi
  done <<< "$sorted"
}

prune_backups() {
  prune_glob "$1" "$2" 'kedu-*.sql.gz'
}
