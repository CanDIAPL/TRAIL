#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
here="$(cd -- "$(dirname -- "$0")" && pwd)"
source "$here/candiapl-trail-cache-gc"
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT

digest=0123456789012345678901234567890123456789
mkdir -p "$scratch/stage/releases/$digest"
ln -s "$scratch/stage/releases/$digest" "$scratch/stage/current"
printf '%s\n' "$digest" > "$scratch/stage/releases/$digest/.source-complete"
has_staging_release "$scratch/stage"
printf '%s\n' bad > "$scratch/stage/releases/$digest/.source-complete"
! has_staging_release "$scratch/stage"
rm "$scratch/stage/releases/$digest/.source-complete"
printf '%s\n' "$digest" > "$scratch/wrong-marker"
ln -s "$scratch/wrong-marker" "$scratch/stage/releases/$digest/.source-complete"
! has_staging_release "$scratch/stage"

verified_stage_host() { [[ "$host" == staging && "$invalid_during_lock" == no ]]; }
take_deployment_lock() {
  printf '%s\n' lock >> "$scratch/steps"
  [[ "$locked" == no ]] || return 1
  if [[ "$replace_release" == yes ]]; then invalid_during_lock=yes; fi
  if [[ "$recover_disk" == yes ]]; then disk=6144; fi
}
docker() {
  printf '%s\n' "$*" >> "$scratch/docker"
  case "$*" in
    'context inspect default --format {{.Endpoints.docker.Host}}') printf '%s\n' "${mock_endpoint}" ;;
    '--context default info --format {{.DockerRootDir}}') printf '%s\n' "$engine_root" ;;
    '--context default buildx inspect default') printf 'Name: default\nDriver: %s\n' "$driver" ;;
    '--context default buildx --builder default prune --force --filter until=24h --filter type!=exec.cachemount --min-free-space 7gb --reserved-space 2gb'|'--context default buildx --builder default prune --force --filter until=6h --filter type!=exec.cachemount --min-free-space 7gb --reserved-space 2gb')
      [[ "$prune_fail" == no ]] || return 77
      printf '%s\n' "$7" >> "$scratch/pruned"
      printf '%s\n' "$after_prune" > "$scratch/post-disk"
      printf '%s\n' 'Total: 3GB'
      ;;
    *) echo "Unexpected Docker operation: $*" >&2; return 88 ;;
  esac
}
# The real collector is piped through tail, so mirror external disk state explicitly.
free_mib() { if [[ -f "$scratch/post-disk" ]]; then cat "$scratch/post-disk"; else printf '%s\n' "$disk"; fi; }
defaults() {
  host=staging locked=no invalid_during_lock=no replace_release=no recover_disk=no
  mock_endpoint=unix:///var/run/docker.sock engine_root=/var/lib/docker driver=docker prune_fail=no
  disk=3000 after_prune=7000
  rm -f -- "$scratch/steps" "$scratch/docker" "$scratch/pruned" "$scratch/post-disk"
}
run() {
  local expected="$1" code=0; shift
  main "$@" > "$scratch/log" 2>&1 || code=$?
  [[ "$code" == "$expected" ]] || { cat "$scratch/log"; printf 'Expected %s, got %s\n' "$expected" "$code" >&2; return 1; }
}
not_pruned() { ! grep -q ' buildx --builder .* prune ' "$scratch/docker" 2>/dev/null; }

defaults; host=wrong; run 1; test ! -e "$scratch/steps"; test ! -e "$scratch/docker"
defaults; run 64 bogus; test ! -e "$scratch/steps"; test ! -e "$scratch/docker"
defaults; disk=6144; run 0; test ! -e "$scratch/steps"; test ! -e "$scratch/docker"
defaults; locked=yes; run 0; grep -q 'holds its lock' "$scratch/log"; test ! -e "$scratch/docker"
defaults; replace_release=yes; run 1; grep -q 'release changed' "$scratch/log"; test ! -e "$scratch/docker"
defaults; recover_disk=yes; run 0; test -e "$scratch/steps"; test ! -e "$scratch/docker"
defaults; disk='unknown'; run 1; test ! -e "$scratch/steps"; test ! -e "$scratch/docker"
defaults; mock_endpoint=tcp://remote.invalid; run 1; not_pruned
defaults; engine_root=/unexpected; run 1; not_pruned
defaults; driver=docker-container; run 1; not_pruned
defaults; run 0; grep -q 'until=24h' "$scratch/docker"; grep -q '3000 -> 7000' "$scratch/log"
defaults; disk=1769; run 0; grep -q 'until=6h' "$scratch/docker"; grep -q '1769 -> 7000' "$scratch/log"
defaults; disk=1200; after_prune=1800; run 2; grep -q 'below 2 GiB' "$scratch/log"
defaults; prune_fail=yes; run 1; grep -q 'no broader cleanup attempted' "$scratch/log"
test "$(grep -c 'buildx --builder default prune' "$scratch/docker")" -eq 1
printf '%s\n' 'Seventeen TRAIL staging cache-GC safety scenarios passed (including release marker checks).'
