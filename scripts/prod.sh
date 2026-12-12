#!/usr/bin/env bash
# Kesiv production operations, run from the dev box. Never run on c4 itself.
#
#   scripts/prod.sh sync                  copy deploy/ files (+ TLS certs) to c4:/opt/kesiv/deploy
#   scripts/prod.sh bootstrap             FIRST RUN ONLY: generate secrets/env on c4 (MODE=prod), fetch admin login
#   scripts/prod.sh deploy [tag]          deploy ONE build (default tag: main, or a 40-char <sha>):
#                                         pull -> digest -> checks -> pin in .env -> migrate -> up
#   scripts/prod.sh verify [tag]          read-only: one build everywhere? pinned? files in step?
#   scripts/prod.sh status | ps           container state, health, disk, memory
#   scripts/prod.sh logs [svc] [args]     e.g. logs api -f --tail 100
#   scripts/prod.sh backup                run a backup on c4 now and copy it to /root/kesiv-backups/
#   scripts/prod.sh install-backup-cron   nightly backup on c4 (03:30), 14-day retention
#   scripts/prod.sh smoke                 read-only checks against https://shop.kesiv.com
#   scripts/prod.sh record-images [label] append the running images + digests to image-history.log
#   scripts/prod.sh install-log-trim      hourly trim of BEpusdt's own log files on c4 (>50 MB -> last 5 MB)
#
# Secrets (never in git): /root/.secrets/{c4_ssh_pw,ghcr_token,zpay.env,prod-certs/}. See docs/production.md.
set -euo pipefail

HOST="${PROD_HOST:-141.98.198.150}"
PORT="${PROD_SSH_PORT:-2204}"
RUSER="${PROD_SSH_USER:-root}"
SECRETS="${PROD_SECRETS_DIR:-/root/.secrets}"
REMOTE="/opt/kesiv"
RDEPLOY="$REMOTE/deploy"
DOMAIN="${PROD_DOMAIN:-shop.kesiv.com}"
ORIGIN_PORT=8088
GHCR_USER="${GHCR_USER:-zucchinistockton}"
LOCAL_BACKUPS="${PROD_LOCAL_BACKUPS:-/root/kesiv-backups}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

c_ok() { printf '\033[32m%s\033[0m\n' "$*"; }
c_warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

need() { command -v "$1" >/dev/null || die "missing '$1' on this box"; }
need sshpass; need ssh; need tar; need curl
[[ -r "$SECRETS/c4_ssh_pw" ]] || die "missing $SECRETS/c4_ssh_pw"

SSH_OPTS=(-p "$PORT" -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o LogLevel=ERROR)
# stdin passes through (used to pipe the GHCR token / tar streams)
rsh() { sshpass -f "$SECRETS/c4_ssh_pw" ssh "${SSH_OPTS[@]}" "$RUSER@$HOST" "$@"; }
rcp_from() { sshpass -f "$SECRETS/c4_ssh_pw" scp -P "$PORT" -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR "$RUSER@$HOST:$1" "$2"; }
# The production stack includes two profile-gated services: `procurement` (supplier adapters,
# profile `procurement`) and `bepusdt` (USDT gateway, profile `usdt`). Without COMPOSE_PROFILES
# compose does not see them, so `deploy` pulled and recreated api/delivery/web only and left
# procurement running the PREVIOUS image (found 2026-12-11 deploying aecb980: the half-price
# chain was live in api while procurement, which runs it, still ran 71b699e). It also made
# `--remove-orphans` ambiguous for those containers.
PROFILES="${PROD_COMPOSE_PROFILES:-procurement,usdt}"
DC="cd $RDEPLOY && COMPOSE_PROFILES=$PROFILES docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env"
API_REPO="ghcr.io/$GHCR_USER/goods24-api"
WEB_REPO="ghcr.io/$GHCR_USER/goods24-web"

ghcr_login() {
  [[ -r "$SECRETS/ghcr_token" ]] || die "missing $SECRETS/ghcr_token"
  # token travels over the ssh channel on stdin: never in argv, never written on c4 except docker's own login
  rsh "docker login ghcr.io -u '$GHCR_USER' --password-stdin >/dev/null" < "$SECRETS/ghcr_token"
}
ghcr_logout() { rsh "docker logout ghcr.io >/dev/null 2>&1 || true" || true; }

# ------------------------------------------------------------------ sync
cmd_sync() {
  local certs="$SECRETS/prod-certs"
  for f in origin.pem origin.key cf-origin-pull-ca.pem; do
    [[ -r "$certs/$f" ]] || die "missing $certs/$f"
  done
  rsh "mkdir -p $RDEPLOY/certs $REMOTE/backups && chmod 700 $REMOTE/backups"
  # code/config only: no .env, env/, secrets/, certs/ (handled below)
  (cd "$ROOT/deploy" && tar --exclude='./.env' --exclude='./env' --exclude='./secrets' --exclude='./certs' \
      --exclude='./systemd' --exclude='./demo-update.sh' -cf - .) \
    | rsh "tar -xf - -C $RDEPLOY --no-same-owner"
  # TLS material: origin cert/key (Cloudflare Origin CA) + the CA we trust for Authenticated Origin Pulls
  tar -C "$certs" -cf - origin.pem origin.key cf-origin-pull-ca.pem | rsh "tar -xf - -C $RDEPLOY/certs --no-same-owner"
  rsh "chmod 600 $RDEPLOY/certs/origin.key; chmod 644 $RDEPLOY/certs/origin.pem $RDEPLOY/certs/cf-origin-pull-ca.pem; chmod +x $RDEPLOY/bootstrap.sh"
  c_ok "sync ok -> $HOST:$RDEPLOY"
}

# ------------------------------------------------------------------ bootstrap (first run only)
cmd_bootstrap() {
  [[ -r "$SECRETS/zpay.env" ]] || die "missing $SECRETS/zpay.env"
  cmd_sync
  if rsh "test -f $RDEPLOY/.env"; then
    die "c4 is already bootstrapped ($RDEPLOY/.env exists). Use 'deploy'. (Regenerating secrets would orphan the vault keys and DB.)"
  fi
  local rzpay="$REMOTE/zpay.env.tmp"
  trap 'rsh "rm -f '"$rzpay"'" || true; ghcr_logout' EXIT
  rsh "umask 077; cat > $rzpay" < "$SECRETS/zpay.env"
  ghcr_login
  rsh "cd $RDEPLOY && MODE=prod PUBLIC_BASE_URL=https://$DOMAIN ZPAY_ENV_FILE=$rzpay ./bootstrap.sh"
  rsh "rm -f $rzpay"
  ghcr_logout
  trap - EXIT
  umask 077
  rcp_from "$RDEPLOY/secrets/prod-admin.txt" "$SECRETS/prod-admin.txt"
  chmod 600 "$SECRETS/prod-admin.txt"
  c_ok "bootstrap ok. Admin login saved to $SECRETS/prod-admin.txt. Next: scripts/prod.sh deploy"
  c_warn "Back up c4:$RDEPLOY/{secrets,env,.env} now ('scripts/prod.sh backup' does it): the vault private keys cannot be regenerated."
}

# ------------------------------------------------- one build per deploy (version consistency)
# A tag is a moving target: `:main` can change between the pull, the migration and the restart,
# and it can even be STALE (2026-12-11: a failed Trivy job left `:main` three commits behind main,
# so a deploy would silently have gone backwards). So `deploy` resolves the tag to a content
# DIGEST once, checks it, pins it in c4's .env and runs everything from that one build.

# Pull a tag by name. `.env` holds digests after the first pinned deploy, so the services' own
# image reference can no longer be used to fetch a new build.
pull_tag() {
  rsh "docker pull -q '$1:$2' >/dev/null" || die "cannot pull $1:$2 (GHCR login? does the tag exist?)"
}

# "<repo>@<digest> <revision>" for a pulled tag, or "none none".
resolve_image() {
  rsh "bash -s -- '$1' '$2'" <<'EOF'
set -u
repo="$1"; img="$1:$2"
dig=$(docker image inspect "$img" --format '{{range .RepoDigests}}{{println .}}{{end}}' 2>/dev/null \
      | awk -v r="$repo@" 'index($0, r) == 1 { print; exit }')
rev=$(docker image inspect "$img" \
      --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null)
printf '%s %s\n' "${dig:-none}" "${rev:-none}"
EOF
}

# The build's revision, as the running api container reports it (empty when nothing runs).
running_revision() {
  rsh "docker inspect --format '{{ index .Config.Labels \"org.opencontainers.image.revision\" }}' goods24-api-1 2>/dev/null" || true
}

# c4 runs the stack from files `sync` put in $RDEPLOY while the code comes from the image, so the
# two can drift apart: a service, env file, port or route the build expects may be missing (or,
# as on 2026-12-11, a route the build added is missing from the config). Compare the files the
# running stack ACTUALLY uses: the two compose files, plus every host path they bind-mount
# (so the list follows the compose files instead of going stale here). Mounted directories are
# compared file by file; `certs` is TLS material from $SECRETS, not from git, so it is skipped.
MOUNT_SKIP="certs"
deploy_files_used() {
  local rev="$1" mounts
  mounts=$(git -C "$ROOT" show "$rev:deploy/docker-compose.yml" "$rev:deploy/docker-compose.prod.yml" \
             2>/dev/null | grep -oE '\- "?\./[A-Za-z0-9_./-]+' | sed 's/.*\.\///' | sort -u)
  printf 'docker-compose.yml\ndocker-compose.prod.yml\n'
  local m
  for m in $mounts; do
    [[ " $MOUNT_SKIP " == *" $m "* ]] && continue
    # a directory in the tree expands to its files; a single file prints itself
    git -C "$ROOT" ls-tree -r --name-only "$rev" "deploy/$m" | sed 's#^deploy/##'
  done
}

check_deploy_files() {
  local rev="$1" f want have mismatch=0
  git -C "$ROOT" cat-file -e "$rev^{commit}" 2>/dev/null || {
    c_warn "revision ${rev:0:7} is not in this checkout: skipping the deploy-file check ('git fetch origin')"
    return 0
  }
  for f in $(deploy_files_used "$rev"); do
    want=$(git -C "$ROOT" show "$rev:deploy/$f" 2>/dev/null | sha256sum | cut -d' ' -f1) || continue
    have=$(rsh "sha256sum $RDEPLOY/$f 2>/dev/null | cut -d' ' -f1" || true)
    if [[ -z "$have" ]]; then
      c_warn "deploy/$f is missing on c4"
      mismatch=1
    elif [[ "$want" != "$have" ]]; then
      c_warn "deploy/$f on c4 does not match the build ${rev:0:7}"
      mismatch=1
    fi
  done
  (( mismatch == 0 ))
}

# Refuse a deploy that goes BACKWARDS. Both revisions must be in this checkout to judge it.
check_not_a_downgrade() {
  local new="$1" old="$2"
  [[ -n "$old" && "$new" != "$old" ]] || return 0
  git -C "$ROOT" cat-file -e "$new^{commit}" 2>/dev/null || return 0
  git -C "$ROOT" cat-file -e "$old^{commit}" 2>/dev/null || return 0
  if git -C "$ROOT" merge-base --is-ancestor "$new" "$old"; then
    die "that build is OLDER than what production runs (${new:0:7} is an ancestor of ${old:0:7}). A stale tag usually means the newer CI run failed to publish. PROD_ALLOW_DOWNGRADE=1 to deploy it anyway."
  fi
}

# Pin both images to their digests in c4's .env, so every later compose call on the box (ours and
# anyone's) acts on exactly this build. `.env.prev` is the previous file, for a quick rollback.
pin_env_images() {
  rsh "bash -s -- '$RDEPLOY' '$1' '$2'" <<'EOF'
set -eu
cd "$1"
cp -p .env .env.prev
cp -p .env .env.new
grep -vE '^(API_IMAGE|WEB_IMAGE)=' .env.prev > .env.new
printf 'API_IMAGE=%s\nWEB_IMAGE=%s\n' "$2" "$3" >> .env.new
mv .env.new .env
EOF
}

# Every running container built from our images must report the SAME revision. A mixed stack is
# how the procurement drift of 2026-12-11 stayed invisible for hours.
check_one_revision() {
  local want="$1" out
  out=$(rsh "bash -s -- '$want' '$API_REPO' '$WEB_REPO'" <<'EOF'
set -u
for c in $(docker ps --filter label=com.docker.compose.project=goods24 --format '{{.Names}}' | sort); do
  ref=$(docker inspect --format '{{.Config.Image}}' "$c")
  case "$ref" in "$2"*|"$3"*) ;; *) continue ;; esac
  rev=$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$c")
  [ "$rev" = "$1" ] && printf '  ok       %s %s\n' "$c" "${rev:0:7}" \
                    || printf '  MISMATCH %s %s\n' "$c" "${rev:-none}"
done
EOF
) || true
  printf '%s\n' "$out"
  if printf '%s' "$out" | grep -q MISMATCH; then
    return 1
  fi
  [[ -n "$out" ]] || { c_warn "no container runs our images"; return 1; }
  return 0
}

# ------------------------------------------------------------------ deploy
cmd_deploy() {
  local tag="${1:-${PROD_IMAGE_TAG:-main}}" api_dig api_rev web_dig web_rev old_rev
  rsh "test -f $RDEPLOY/.env" || die "not bootstrapped: run 'scripts/prod.sh bootstrap' first"
  trap ghcr_logout EXIT
  ghcr_login
  # remember what ran before, for rollback (docs/production.md)
  record_images pre-deploy || c_warn "image history (pre-deploy) not written"
  # procurement and delivery run the api image, so these two pulls cover all five services
  pull_tag "$API_REPO" "$tag"
  pull_tag "$WEB_REPO" "$tag"
  read -r api_dig api_rev <<<"$(resolve_image "$API_REPO" "$tag")"
  read -r web_dig web_rev <<<"$(resolve_image "$WEB_REPO" "$tag")"
  [[ "$api_dig" == "$API_REPO@sha256:"* ]] || die "no content digest for $API_REPO:$tag"
  [[ "$web_dig" == "$WEB_REPO@sha256:"* ]] || die "no content digest for $WEB_REPO:$tag"
  [[ "$api_rev" =~ ^[0-9a-f]{40}$ ]] || die "$API_REPO:$tag carries no build revision ($api_rev)"
  # api and web are built and pushed by the same CI job: different revisions mean one push failed
  [[ "$api_rev" == "$web_rev" ]] \
    || die "api and web are different builds (api ${api_rev:0:7}, web ${web_rev:0:7}): wait for CI to publish both, or deploy a '<sha>' tag."
  old_rev=$(running_revision)
  printf 'deploying %s -> %s\n  api %s\n  web %s\n' \
    "$tag" "${api_rev:0:7}" "${api_dig#*@}" "${web_dig#*@}"
  [[ "${PROD_ALLOW_DOWNGRADE:-}" == 1 ]] || check_not_a_downgrade "$api_rev" "$old_rev"
  [[ "${PROD_ALLOW_FILE_DRIFT:-}" == 1 ]] || check_deploy_files "$api_rev" \
    || die "the files c4 runs the stack from do not match this build: run 'scripts/prod.sh sync', then deploy again (PROD_ALLOW_FILE_DRIFT=1 to deploy anyway)."
  # from here on every compose call runs this one build, whatever the tag does meanwhile
  pin_env_images "$api_dig" "$web_dig"
  # Migrate FIRST, as a one-off with the new image, while the old release keeps serving: a failed
  # migration aborts here instead of after compose has already removed the running containers
  # (2026-11-10: 0022 failed mid-deploy and the site was down until the rollback).
  if ! rsh "$DC run --rm migrate"; then
    rsh "cd $RDEPLOY && cp -p .env.prev .env" || c_warn "could not restore .env from .env.prev"
    die "migration failed; the running release was NOT touched and .env is back on the old build. Fix forward or see docs/production.md Rollback."
  fi
  if ! rsh "$DC up -d --wait --wait-timeout 300 --remove-orphans"; then
    # .env stays on the new digests on purpose: part of the stack may already run them, so a
    # straight re-run of this deploy is the idempotent fix. Going back needs the old digests.
    record_images up-failed || true
    die "'up' failed. The stack may be half on ${api_rev:0:7}: re-run this deploy, or roll back with the digests in the last 'deployed' block of $REMOTE/image-history.log (c4:$RDEPLOY/.env.prev holds the previous pins). See docs/production.md Rollback."
  fi
  ghcr_logout
  trap - EXIT
  # what runs NOW, with content digests (issue #129: only the pre-deploy ids were kept, so the log
  # never showed which build a deploy put live)
  record_images deployed || c_warn "image history (deployed) not written"
  rsh "docker image prune -f >/dev/null"
  rsh "$DC ps"
  check_one_revision "$api_rev" \
    || die "the stack does not run one build. Re-run the deploy; if a container keeps a different revision, restart that service by name and check its compose profile."
  c_ok "deploy ok: every service on ${api_rev:0:7} ($tag). Run: scripts/prod.sh smoke"
}

# ------------------------------------------------------------------ verify (read-only)
cmd_verify() {
  local tag="${1:-${PROD_IMAGE_TAG:-main}}" rev dig api_rev ok=0
  rev=$(running_revision)
  [[ -n "$rev" ]] || die "nothing running (no goods24-api-1)"
  printf 'running: %s\n' "${rev:0:7}"
  check_one_revision "$rev" || ok=1
  dig=$(rsh "grep -E '^(API_IMAGE|WEB_IMAGE)=' $RDEPLOY/.env" || true)
  printf 'pinned in .env:\n%s\n' "${dig:-  (none)}"
  printf '%s' "$dig" | grep -q '@sha256:' \
    || c_warn ".env still points at a moving tag: the next 'up -d' on the box can change the build"
  if [[ "${PROD_ALLOW_FILE_DRIFT:-}" != 1 ]]; then
    check_deploy_files "$rev" || { c_warn "run 'scripts/prod.sh sync' to put c4 back in step"; ok=1; }
  fi
  api_rev=$(resolve_image "$API_REPO" "$tag" | cut -d' ' -f2)
  if [[ "$api_rev" =~ ^[0-9a-f]{40}$ && "$api_rev" != "$rev" ]]; then
    c_warn "the local $API_REPO:$tag image is ${api_rev:0:7}, not what runs (${rev:0:7})"
  fi
  if (( ok == 0 )); then
    c_ok "verify ok: every service on ${rev:0:7}, and the files c4 runs it from match that build"
  else
    die "verify found a problem"
  fi
}

# One block per call in $REMOTE/image-history.log:
#   <UTC time> <label> api=<git revision> <DEPLOY_NOTE>
#     <container> <image reference> <repo digest (or image id when the image has none)>
# DEPLOY_NOTE (optional, e.g. "#137 held-order exits") is reduced to a safe character set.
record_images() {
  local label="$1" note
  note=$(printf '%s' "${DEPLOY_NOTE:-}" | tr -cd 'A-Za-z0-9 #()+.,:/_-' | cut -c1-120)
  rsh "bash -s -- '$label' '$note' >> $REMOTE/image-history.log" <<'EOF'
set -u
rev=$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' goods24-api-1 2>/dev/null | cut -c1-7)
echo "$(date -u +%FT%TZ) $1 api=${rev:-unknown} $2"
for c in $(docker ps --filter label=com.docker.compose.project=goods24 --format '{{.Names}}' | sort); do
  img=$(docker inspect --format '{{.Image}}' "$c")
  ref=$(docker inspect --format '{{.Config.Image}}' "$c")
  repo=${ref%@*}; repo=${repo%:*} # the reference without tag / digest
  # prefer the digest of the referenced repository (a local rollback tag adds its own entry)
  dig=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$img" | awk -v r="$repo@" 'index($0, r) == 1 { print; exit }')
  [ -n "$dig" ] || dig=$(docker image inspect --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{else}}{{.Id}}{{end}}' "$img")
  echo "  $c $ref $dig"
done
EOF
}
cmd_record_images() { record_images "${1:-manual}"; rsh "tail -n 12 $REMOTE/image-history.log"; }

cmd_status() {
  rsh "$DC ps -a; echo; df -h $REMOTE | tail -1; free -m | head -2; echo; docker inspect --format '{{.Name}} {{.Config.Image}} {{ index .Config.Labels \"org.opencontainers.image.revision\" }}' \$(docker ps -q --filter label=com.docker.compose.project=goods24) 2>/dev/null | sed 's#^/##'"
}
cmd_logs() {
  local svc="${1:-}"; [[ $# -gt 0 ]] && shift
  # shellcheck disable=SC2086
  rsh "$DC logs --tail 200 $* $svc"
}

# ------------------------------------------------------------------ backups
# The remote script is the single source for manual + cron backups.
remote_backup_script() {
  cat "$ROOT/deploy/backup.sh"
}

install_backup_script() {
  # deploy/backup.sh (v2) encrypts with age and refuses to run without both recipient files. The
  # nightly cron calls $REMOTE/backup.sh, so overwriting a working script with one c4 cannot run
  # would stop every nightly backup silently. Check BEFORE replacing anything (issue #164).
  rsh "command -v age >/dev/null && test -s $REMOTE/backup-recipients.txt && test -s $REMOTE/backup-vault-recipients.txt" \
    || die "c4 is not ready for the v2 backup script (needs 'age' plus $REMOTE/backup-recipients.txt and backup-vault-recipients.txt; see #164). Left $REMOTE/backup.sh untouched. For a one-off backup with the installed script run: ssh to c4 and execute $REMOTE/backup.sh"
  remote_backup_script | rsh "cat > $REMOTE/backup.sh && chmod 700 $REMOTE/backup.sh"
}
cmd_backup() {
  rsh "test -f $RDEPLOY/.env" || die "not bootstrapped"
  install_backup_script
  rsh "$REMOTE/backup.sh"
  mkdir -p "$LOCAL_BACKUPS"; chmod 700 "$LOCAL_BACKUPS"; umask 077
  local latest staging
  latest=$(rsh "find $REMOTE/backups -mindepth 2 -maxdepth 2 -name COMPLETE -printf '%h\n' | sort | tail -1" | sed 's#.*/##')
  [[ "$latest" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$ ]] || die "no complete v2 backup found"
  staging=$(mktemp -d "$LOCAL_BACKUPS/.partial-$latest-XXXXXX")
  # Copy one immutable complete directory, then verify locally before publishing a receipt.
  rsh "tar -C $REMOTE/backups -cf - $latest" | tar -xf - -C "$staging" --no-same-owner
  (cd "$staging/$latest" && sha256sum -c MANIFEST.sha256)
  [[ -s "$staging/$latest/COMPLETE" ]] || die "incomplete backup"
  [[ ! -e "$LOCAL_BACKUPS/$latest" ]] || die "backup generation already exists locally"
  mv "$staging/$latest" "$LOCAL_BACKUPS/$latest"
  rmdir "$staging"
  rsh "umask 077; date -u +%FT%TZ > $REMOTE/backups/$latest/OFFSITE_VERIFIED"
  c_ok "encrypted complete set copied and verified: $LOCAL_BACKUPS/$latest"
  c_warn "Retain independently held recovery keys and run an isolated restore test. No automatic pruning."

}
cmd_install_backup_cron() {
  install_backup_script
  rsh "printf '%s\n' 'SHELL=/bin/bash' 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' \
    '30 3 * * * root $REMOTE/backup.sh >> /var/log/kesiv-backup.log 2>&1' > /etc/cron.d/kesiv-backup && chmod 644 /etc/cron.d/kesiv-backup"
  rsh "test -x /usr/sbin/cron -o -x /usr/sbin/crond" || c_warn "cron daemon not found on c4: apt-get install -y cron"
  c_ok "nightly encrypted backup installed (03:30 UTC, no automatic pruning, log /var/log/kesiv-backup.log). Pull copies with 'scripts/prod.sh backup'."
}

# ------------------------------------------------------------------ BEpusdt log trim (issue #129)
cmd_install_log_trim() {
  rsh "cat > $REMOTE/trim-bepusdt-log.sh && chmod 700 $REMOTE/trim-bepusdt-log.sh" < "$ROOT/deploy/trim-bepusdt-log.sh"
  rsh "printf '%s\n' 'SHELL=/bin/bash' 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' \
    '17 * * * * root $REMOTE/trim-bepusdt-log.sh >> /var/log/kesiv-bepusdt-trim.log 2>&1' > /etc/cron.d/kesiv-bepusdt-log && chmod 644 /etc/cron.d/kesiv-bepusdt-log"
  rsh "test -x /usr/sbin/cron -o -x /usr/sbin/crond" || c_warn "cron daemon not found on c4: apt-get install -y cron"
  # first run now: shows the result instead of waiting for the hour
  rsh "$REMOTE/trim-bepusdt-log.sh | tee -a /var/log/kesiv-bepusdt-trim.log"
  c_ok "BEpusdt log trim installed (hourly at :17; log /var/log/kesiv-bepusdt-trim.log)"
}

# ------------------------------------------------------------------ smoke (read-only)
cmd_smoke() {
  local base="https://$DOMAIN" fail=0 tmp
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  ok() { c_ok "PASS $*"; }
  bad() { printf '\033[31mFAIL %s\033[0m\n' "$*" >&2; fail=1; }

  local code
  code=$(curl -sS -m 15 -o "$tmp/site.json" -w '%{http_code}' "$base/api/v1/site" || echo 000)
  if [[ "$code" == 200 ]] && grep -q '"brand" *: *"Kesiv"' "$tmp/site.json"; then ok "/api/v1/site 200, brand Kesiv"
  else bad "/api/v1/site -> $code (expected 200 with brand Kesiv)"; fi
  if grep -qi 'mock data\|demo' "$tmp/site.json"; then bad "/api/v1/site mentions demo/mock text"; else ok "no demo/mock text in /api/v1/site"; fi

  curl -sS -m 15 -D "$tmp/h.txt" -o "$tmp/index.html" "$base/" || true
  for h in strict-transport-security x-content-type-options x-frame-options content-security-policy referrer-policy; do
    grep -qi "^$h:" "$tmp/h.txt" && ok "header $h" || bad "SPA missing header $h"
  done
  grep -qi '^server: *caddy' "$tmp/h.txt" && bad "Server header leaked" || ok "no Server header"
  grep -qi '<div id="app"' "$tmp/index.html" && ok "SPA index served" || bad "SPA index not served"
  # Unknown paths fall through to the SPA index (client-side 404), so check the body, not the status.
  mp=$(curl -sS -m 15 "$base/mockpay/api.php?act=order&out_trade_no=probe" || true)
  if grep -q '<div id="app"' <<<"$mp" || ! grep -qiE 'trade_no|"code"' <<<"$mp"; then
    ok "/mockpay gateway not served (SPA fallback only)"
  else bad "/mockpay gateway is served"; fi

  # The staff gate (ADMIN_ALLOW_IPS) can only be proven closed from a box that is NOT on the list.
  # The dev box 107.173.10.79 was added on 2026-11-19 (owner), so from there the gate must be open.
  local me allow
  me=$(curl -sS -m 10 https://api.ipify.org 2>/dev/null || true)
  allow=$(rsh "grep -E '^ADMIN_ALLOW_IPS=' $RDEPLOY/.env | cut -d= -f2- | tr -d '\"'" 2>/dev/null || true)
  if [[ -n "$me" && " $allow " == *" $me "* ]]; then
    for path in /admin/ /admin/index.html; do
      code=$(curl -sS -m 15 -o /dev/null -w '%{http_code}' "$base$path" || echo 000)
      if [[ "$code" == 200 ]]; then ok "$path -> 200 from this allowlisted box ($me)"
      else bad "$path -> $code (this box $me is in ADMIN_ALLOW_IPS; expected 200)"; fi
    done
    echo "  note: the closed staff gate is not testable from an allowlisted box; check from another network"
  else
    for path in /admin/ /admin/index.html /api/v1/admin/me; do
      code=$(curl -sS -m 15 -o /dev/null -w '%{http_code}' "$base$path" || echo 000)
      if [[ "$code" == 403 ]]; then ok "$path -> 403 from this (non-allowlisted) box"
      else bad "$path -> $code (expected 403; is this box in ADMIN_ALLOW_IPS?)"; fi
    done
  fi

  # direct hit on the origin without the Cloudflare client cert must not complete
  code=$(curl -ksS -m 10 -o /dev/null -w '%{http_code}' "https://$HOST:$ORIGIN_PORT/" 2>/dev/null || true)
  [[ -z "$code" ]] && code=000
  if [[ "$code" == 000 ]]; then ok "origin $HOST:$ORIGIN_PORT rejects clients without the AOP cert"
  else bad "origin $HOST:$ORIGIN_PORT answered HTTP $code without a client cert"; fi
  code=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "http://$HOST:$ORIGIN_PORT/" 2>/dev/null || true)
  [[ -z "$code" || "$code" == 000 || "$code" == 400 ]] && ok "origin plain HTTP not served" || bad "origin plain HTTP answered $code"

  [[ $fail -eq 0 ]] && c_ok "smoke: all checks passed" || die "smoke: FAILURES above"
}

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }

cmd="${1:-}"; [[ $# -gt 0 ]] && shift
case "$cmd" in
  sync) cmd_sync ;;
  bootstrap) cmd_bootstrap ;;
  deploy) cmd_deploy "$@" ;;
  verify) cmd_verify "$@" ;;
  status|ps) cmd_status ;;
  logs) cmd_logs "$@" ;;
  backup) cmd_backup ;;
  install-backup-cron) cmd_install_backup_cron ;;
  smoke) cmd_smoke ;;
  record-images) cmd_record_images "$@" ;;
  install-log-trim) cmd_install_log_trim ;;
  *) usage ;;
esac
