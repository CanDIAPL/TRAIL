#!/usr/bin/env bash
# Activate an exact source archive on the dedicated staging instance only.
set -euo pipefail
[[ "$(id -u)" = 0 ]] || { echo 'Run through the operator sudo path.' >&2; exit 1; }
sha="${1:?full source SHA required}"
archive="${2:?source archive required}"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
resident_image=''
if [[ $# == 4 && "$3" == --resident-image && "$4" =~ ^sha256:[0-9a-f]{64}$ ]]; then
  resident_image="$4"
elif [[ $# != 2 ]]; then
  echo 'Expected SHA ARCHIVE [--resident-image sha256:<exact local OCI index>].' >&2
  exit 2
fi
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
docker_cli=(docker)

verify_resident_image() {
  local expected_ref="docker.io/$image" info metadata layers chain_ids chain parent ready snapshot
  local root_dir driver os arch address namespace
  local ctr_cli=(ctr --address /run/containerd/containerd.sock --namespace moby --timeout 10s --connect-timeout 2s)
  # Verify native readiness in the same local engine used to perform Compose.
  info="$(timeout --kill-after=2s 10s "${docker_cli[@]}" info --format '{{.DockerRootDir}}|{{.Driver}}|{{.OSType}}|{{.Architecture}}|{{.Containerd.Address}}|{{.Containerd.Namespaces.Containers}}')" || return 1
  [[ "$info" != *$'\n'* ]] || return 1
  IFS='|' read -r root_dir driver os arch address namespace <<<"$info"
  [[ "$root_dir|$driver|$os|$namespace" == '/var/lib/docker|overlayfs|linux|moby' &&
     ( "$arch" == x86_64 || "$arch" == amd64 ) ]] || return 1
  if [[ "$address" == /var/run/containerd/containerd.sock ]]; then
    address="$(readlink -f -- "$address")" || return 1
  fi
  [[ "$address" == /run/containerd/containerd.sock ]] || return 1
  metadata="$(timeout --kill-after=2s 10s "${docker_cli[@]}" image inspect --format '{{.Id}}|{{.Os}}|{{.Architecture}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "ca.candiapl.environment"}}|{{json .RootFS.Layers}}' "$image")" || return 1
  [[ "${metadata%|*}" == "$resident_image|linux|amd64|$sha|staging" ]] || return 1
  layers="${metadata##*|}"
  chain_ids="$(python3 -I -B -c '
import hashlib, json, re, sys
diffs = json.loads(sys.argv[1])
if not isinstance(diffs, list) or not diffs or any(not isinstance(d, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", d) for d in diffs):
    raise SystemExit(1)
chain = parent = ""
for diff in diffs:
    parent, chain = chain, ("sha256:" + hashlib.sha256(f"{chain} {diff}".encode("ascii")).hexdigest() if chain else diff)
print(chain, parent)
' "$layers")" || return 1
  read -r chain parent <<<"$chain_ids"

  # A single native row must bind the full ref, exact index, complete content
  # and unpack readiness. A successful command with no match is not proof.
  ready="$("${ctr_cli[@]}" images check --snapshotter overlayfs "name==$expected_ref")" || return 1
  LC_ALL=C awk -v ref="$expected_ref" -v digest="$resident_image" '
    NR==1 { header=($1=="REF" && $2=="TYPE" && $3=="DIGEST" && $4=="STATUS" && $5=="SIZE" && $6=="UNPACKED" && NF==6) }
    NR==2 { split($5, counts, /[()\/]/); ready=($1==ref && $2=="application/vnd.oci.image.index.v1+json" && $3==digest &&
      $4=="complete" && $5 ~ /^\([1-9][0-9]*\/[1-9][0-9]*\)$/ && counts[2]==counts[3] && $NF=="true") }
    END { exit !(NR==2 && header && ready) }
  ' <<<"$ready" || return 1
  snapshot="$("${ctr_cli[@]}" snapshots --snapshotter overlayfs info "$chain")" || return 1
  python3 -I -B -c '
import json, sys
s = json.load(sys.stdin)
if not isinstance(s, dict) or (s.get("Name"), s.get("Parent", "")) != tuple(sys.argv[1:]) or s.get("Kind") not in (3, "Committed"):
    raise SystemExit(1)
' "$chain" "$parent" <<<"$snapshot"
}

if [[ -n "$resident_image" ]]; then
  # A caller's platform, context or environment cannot replace the selected
  # image or override the existing rollback env file in this mode.
  unset DOCKER_HOST DOCKER_CONTEXT DOCKER_CONFIG DOCKER_TLS_VERIFY DOCKER_CERT_PATH DOCKER_API_VERSION DOCKER_DEFAULT_PLATFORM TRAIL_STAGING_IMAGE
  docker_cli=(docker --host unix:///var/run/docker.sock)
  if ! verify_resident_image; then
    echo 'TRAIL staging resident image refused: exact revision and committed local OCI layers could not be verified. No build or activation attempted.' >&2
    exit 3
  fi
fi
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
if [[ -n "$resident_image" ]]; then
  echo 'TRAIL staging: reusing the verified resident staging image; no build.'
elif ! docker image inspect "$image" >/dev/null 2>&1; then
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
if [[ -n "$resident_image" ]]; then
  # Refuse a post-check retag without selecting its replacement; Compose
  # receives the exact immutable ID rather than the mutable staging tag.
  current_image="$(timeout --kill-after=2s 10s "${docker_cli[@]}" image inspect --format '{{.Id}}' "$image")" || exit 3
  [[ "$current_image" == "$resident_image" ]] || exit 3
  id="$resident_image"
else
  id=$(docker image inspect --format '{{.Id}}' "$image")
  revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$id")
  environment=$(docker image inspect --format '{{index .Config.Labels "ca.candiapl.environment"}}' "$id")
  [[ "$revision" = "$sha" && "$environment" = staging && "$id" =~ ^sha256:[a-f0-9]{64}$ ]] || exit 3
fi
printf 'TRAIL_STAGING_IMAGE=%s\n' "$id" > "$release/.deployment.env"
chmod 0600 "$release/.deployment.env"
previous=''
if [ -L "$root/current" ]; then previous=$(readlink -f "$root/current"); fi
compose=("${docker_cli[@]}" compose --project-name candiapl-trail-staging --env-file "$release/.deployment.env" -f "$release/deploy/arbutus/compose.yaml")
"${compose[@]}" config --quiet
restore_previous() {
  if [ -n "$previous" ]; then
    "${docker_cli[@]}" compose --project-name candiapl-trail-staging --env-file "$previous/.deployment.env" -f "$previous/deploy/arbutus/compose.yaml" up -d --no-build --pull never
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
