#!/usr/bin/env bash
# Trim BEpusdt's own log files (issue #129). BEpusdt writes /var/log/bepusdt/{task,bepusdt}.log
# inside its container (no volume, no rotation; production reached 283 MB by 2026-12-10, mostly
# chain-scan warnings). The files are opened O_APPEND, so cutting the head in place is safe: the
# next write lands at the new end. `fallocate --collapse-range` removes the head without copying
# and without losing a line written meanwhile; where the filesystem refuses it, the tail is kept
# through a copy (a line written during that copy can be lost).
#
# Runs on c4 hourly from /etc/cron.d/kesiv-bepusdt-log (`scripts/prod.sh install-log-trim`).
# Env: MAX_MB (trim above, default 50), KEEP_MB (keep the last, default 5),
#      BEPUSDT_CONTAINER (default goods24-bepusdt-1), LOG_DIR (tests: trim this directory instead).
set -euo pipefail

MAX_MB="${MAX_MB:-50}"
KEEP_MB="${KEEP_MB:-5}"
[[ "$MAX_MB" =~ ^[0-9]+$ && "$KEEP_MB" =~ ^[0-9]+$ && "$KEEP_MB" -lt "$MAX_MB" ]] \
  || { echo "MAX_MB / KEEP_MB must be integers with KEEP_MB < MAX_MB" >&2; exit 2; }

dir="${LOG_DIR:-}"
if [[ -z "$dir" ]]; then
  pid=$(docker inspect -f '{{.State.Pid}}' "${BEPUSDT_CONTAINER:-goods24-bepusdt-1}" 2>/dev/null || echo 0)
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || exit 0 # not running (USDT profile off): nothing to trim
  dir="/proc/$pid/root/var/log/bepusdt"
fi

max=$((MAX_MB * 1024 * 1024))
keep=$((KEEP_MB * 1024 * 1024))
for name in task.log bepusdt.log; do
  f="$dir/$name"
  [[ -f "$f" ]] || continue
  size=$(stat -c %s "$f")
  ((size > max)) || continue
  cut=$(((size - keep) / 4096 * 4096)) # collapse-range wants filesystem-block multiples
  if fallocate --collapse-range --offset 0 --length "$cut" "$f" 2>/dev/null; then
    how=collapse
  else
    tmp=$(mktemp)
    tail -c "$keep" "$f" >"$tmp"
    cat "$tmp" >"$f"
    rm -f "$tmp"
    how=copy
  fi
  echo "$(date -u +%FT%TZ) trimmed $name: $size -> $(stat -c %s "$f") bytes ($how)"
done
