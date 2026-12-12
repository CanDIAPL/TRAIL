#!/usr/bin/env bash
# Activate an exact source archive on the dedicated staging instance only.
set -euo pipefail
[[ "$(id -u)" = 0 ]] || { echo 'Run through the operator sudo path.' >&2; exit 1; }
sha="${1:?full source SHA required}"
archive="${2:?source archive required}"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
root=/opt/trail-staging
[[ "$(hostname -s)" = trail-staging ]] || { echo 'Wrong deployment host.' >&2; exit 2; }
# A hung build can be stopped before Compose is touched; do not time out activation.
report_phase() {
  printf 'TRAIL staging %s: %ss\n' "$1" "$((SECONDS - $2))"
}
deployment_started=$SECONDS
trap 'report_phase total-host "$deployment_started"' EXIT
phase_started=$SECONDS
exec 9>/var/lock/candiapl-trail-staging.lock
if ! flock -w 60 9; then
  echo 'TRAIL staging lock did not become available within 60s.' >&2
  exit 5
fi
report_phase lock "$phase_started"
phase_started=$SECONDS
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
report_phase prepare "$phase_started"
phase_started=$SECONDS
if ! docker image inspect "$image" >/dev/null 2>&1; then
  echo 'TRAIL staging: building exact revision with the host BuildKit cache.'
  build_rc=0
  timeout --kill-after=5s 550s docker build --pull --progress=plain --build-arg "BUILD_COMMIT=$sha" \
    --label "org.opencontainers.image.revision=$sha" \
    --label 'org.opencontainers.image.source=https://github.com/CanDIAPL/TRAIL' \
    --label 'ca.candiapl.environment=staging' \
    --tag "$image" "$release" || build_rc=$?
  if (( build_rc )); then
    report_phase build "$phase_started"
    if (( build_rc == 124 || build_rc == 137 )); then
      echo 'TRAIL staging build timed out or was killed before activation; active release left unchanged.' >&2
    fi
    exit "$build_rc"
  fi
else
  echo 'TRAIL staging: reusing the exact revision image.'
fi
report_phase build "$phase_started"
phase_started=$SECONDS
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
health_deadline=$((SECONDS + 65))
until (( SECONDS >= health_deadline )); do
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
report_phase activation-and-health "$phase_started"
phase_started=$SECONDS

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

report_phase release-image-cleanup "$phase_started"
# The same pressure-aware service remains on its timer as a fallback. No build
# or deploy should wait on optional reclaim. The service takes the deploy lock,
# retains hot layers and cache mounts, and only reclaims old, unused records.
if ! systemctl start --no-block candiapl-trail-cache-gc.service; then
  echo 'TRAIL staging cache check could not be queued; investigate the cache GC service.' >&2
fi
