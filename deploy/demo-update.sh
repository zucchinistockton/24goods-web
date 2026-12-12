#!/usr/bin/env bash
# Pull-based continuous deployment for the demo host (no inbound access from CI).
# Run by goods24-demo-update.timer. Pulls :main from GHCR, recreates changed
# containers, health-checks through Caddy and reports a GitHub commit status.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="${REPO:-zucchinistockton/24goods-web}"
COMPOSE=(docker compose -f deploy/docker-compose.yml --env-file deploy/.env --profile demo)
# Read only the three settings this script needs instead of sourcing the file: compose's
# --env-file parser takes a whole line as the value, but `source` runs it, so one unquoted value
# with a space (REDEEM_HOST is a Caddy *site address list*) killed the deploy with exit 127.
# It also keeps every demo secret out of this shell's environment.
env_get() { sed -n "s/^$1=//p" deploy/.env | tail -1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"; }
API_IMAGE="$(env_get API_IMAGE)"
WEB_IMAGE="$(env_get WEB_IMAGE)"
PUBLISH_HTTP="$(env_get PUBLISH_HTTP)"
[[ -n "$API_IMAGE" && -n "$WEB_IMAGE" ]] || { echo "deploy/.env: API_IMAGE / WEB_IMAGE missing" >&2; exit 1; }

git fetch -q origin main && git merge -q --ff-only origin/main || echo "warn: git fast-forward skipped"

img_id() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || echo none; }
before="$(img_id "$API_IMAGE")$(img_id "$WEB_IMAGE")"
# Private GHCR: log in only for the pull, never leave the (broad-scope) gh token in
# ~/.docker/config.json. Prefer a dedicated read:packages token via GHCR_TOKEN.
gh_token="${GHCR_TOKEN:-$(gh auth token)}"
trap 'docker logout ghcr.io >/dev/null 2>&1 || true' EXIT
# Fail loudly: a swallowed login error left the demo serving a 12-hour-old image while the script
# reported success (the gh token had lost `read:packages`, and the package is private).
if ! printf '%s' "$gh_token" | docker login ghcr.io -u "${GHCR_USER:-zucchinistockton}" \
     --password-stdin >/dev/null 2>&1; then
  echo "ghcr.io login failed: GHCR_TOKEN (or the gh token) needs the read:packages scope" >&2
  exit 1
fi
"${COMPOSE[@]}" pull -q api web
docker logout ghcr.io >/dev/null 2>&1 || true
after="$(img_id "$API_IMAGE")$(img_id "$WEB_IMAGE")"
running=$("${COMPOSE[@]}" ps --status running -q | wc -l)
if [[ "$before" == "$after" && "$running" -ge 6 ]]; then
  exit 0  # nothing new
fi

sha=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$API_IMAGE" 2>/dev/null || true)
status() {
  [[ -n "$sha" && "$sha" != "<no value>" ]] || return 0
  gh api -X POST "repos/$REPO/statuses/$sha" -f state="$1" -f context="deploy/demo" \
    -f description="$2" >/dev/null 2>&1 || true
}
status pending "deploying to demo host"
if "${COMPOSE[@]}" up -d --wait --wait-timeout 300 --remove-orphans \
   && curl -fsS -o /dev/null "http://127.0.0.1:${PUBLISH_HTTP:-80}/api/v1/categories"; then
  status success "demo host running ${sha:0:7}"
  docker image prune -f >/dev/null
else
  status failure "demo deploy failed — see journalctl -u goods24-demo-update"
  exit 1
fi
