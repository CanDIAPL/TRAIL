#!/usr/bin/env bash
# Activate an exact source archive on the dedicated staging instance only.
set -euo pipefail
[[ "$(id -u)" = 0 ]] || { echo 'Run through the operator sudo path.' >&2; exit 1; }
sha="${1:?full source SHA required}"
archive="${2:?source archive required}"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
root=/opt/trail-staging
[[ "$(hostname -s)" = trail-staging ]] || { echo 'Wrong deployment host.' >&2; exit 2; }
exec 9>/var/lock/candiapl-trail-staging.lock
flock -w 60 9
release="$root/releases/$sha"
image="local/candiapl-trail:sha-$sha"
install -d -m 0755 "$root/releases" "$release"
install -d -m 0700 -o 65532 -g 65532 "$root/state"
test -s "$root/secrets/trail.env"
extract_release_source() (
  # GNU tar run by root would otherwise restore the archive's group-write bits.
  umask 022
  tar -xf "$1" --directory "$2" --no-same-owner --no-same-permissions
)
if [ ! -f "$release/.source-complete" ]; then
  extract_release_source "$archive" "$release"
  test -f "$release/Dockerfile"
  test -f "$release/deploy/arbutus/compose.yaml"
  printf '%s\n' "$sha" > "$release/.source-complete"
fi
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker build --pull --build-arg "BUILD_COMMIT=$sha" \
    --label "org.opencontainers.image.revision=$sha" \
    --label 'org.opencontainers.image.source=https://github.com/CanDIAPL/TRAIL' \
    --label 'ca.candiapl.environment=staging' \
    --tag "$image" "$release"
fi
id=$(docker image inspect --format '{{.Id}}' "$image")
revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$id")
environment=$(docker image inspect --format '{{index .Config.Labels "ca.candiapl.environment"}}' "$id")
[[ "$revision" = "$sha" && "$environment" = staging && "$id" =~ ^sha256:[a-f0-9]{64}$ ]] || exit 3
printf 'TRAIL_STAGING_IMAGE=%s\n' "$id" > "$release/.deployment.env"
chmod 0600 "$release/.deployment.env"
previous=''
if [ -L "$root/current" ]; then previous=$(readlink -f "$root/current"); fi
compose=(docker compose --project-name candiapl-trail-staging --env-file "$release/.deployment.env" -f "$release/deploy/arbutus/compose.yaml")
"${compose[@]}" config --quiet
restore_previous() {
  if [ -n "$previous" ]; then
    docker compose --project-name candiapl-trail-staging --env-file "$previous/.deployment.env" -f "$previous/deploy/arbutus/compose.yaml" up -d --no-build --pull never
  else
    "${compose[@]}" down
  fi
}
if ! "${compose[@]}" up -d --no-build --pull never; then
  restore_previous
  echo 'Staging activation failed; previous release restored when available.' >&2
  exit 4
fi
healthy=false
for attempt in $(seq 1 60); do
  if curl --fail --silent --max-time 3 http://127.0.0.1:8000/healthz > "$release/health.pending.json"; then
    if python3 - "$sha" "$release/health.pending.json" <<'PY'
import json,sys
payload=json.load(open(sys.argv[2]))
assert payload.get('build_commit') == sys.argv[1], payload
assert payload.get('status') == 'ok',payload
assert payload.get('pipetaskAvailable') is True,payload
assert payload.get('callbacksConfigured') is True,payload
PY
    then healthy=true; break; fi
  fi
  sleep 2
done
if [ "$healthy" != true ]; then
  restore_previous
  echo 'Staging health proof failed; previous release restored when available.' >&2
  exit 4
fi
mv "$release/health.pending.json" "$release/health.json"
ln -sfn "$release" "$root/current.pending"
mv -Tf "$root/current.pending" "$root/current"
printf 'Activated staging TRAIL source %s as %s\n' "$sha" "$id"
cat "$release/health.json"

# Separate post-activation custody: the cleanup must take the same lock itself.
flock -u 9
exec 9>&-
previous_sha="${previous##*/}"
if [[ -n "$previous" && ( "$previous" != "$root/releases/$previous_sha" || ! "$previous_sha" =~ ^[0-9a-f]{40}$ ) ]]; then
  echo 'TRAIL release-image cleanup held: unexpected previous release path.' >&2
elif ! systemd-run --wait --pipe --collect --unit="candiapl-trail-release-gc-$sha-$$" \
    --property=Type=exec --property=RuntimeMaxSec=240s --property=TimeoutStopSec=5s \
    --property=NoNewPrivileges=yes --property=ProtectSystem=strict \
    --property=StateDirectory=candiapl-trail-tagged-gc --property=StateDirectoryMode=0700 \
    --property=RestrictAddressFamilies=AF_UNIX \
    /usr/bin/python3 -I -B "$release/deploy/arbutus/cache-gc/trail_release_image_cleanup.py" \
    --current "$sha" --previous "$previous_sha"; then
  echo 'TRAIL release-image cleanup held or interrupted; the verified deployment remains active.' >&2
fi
