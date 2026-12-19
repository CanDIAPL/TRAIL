"""Run the staging selector against inert commands, never a Docker service."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


DEPLOY = Path(__file__).resolve().parents[1] / "deploy/arbutus/deploy.sh"
SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64
OTHER = "sha256:" + "c" * 64
DIFFS = ["sha256:" + x * 64 for x in ("d", "e")]
CHAIN = "sha256:" + hashlib.sha256(" ".join(DIFFS).encode("ascii")).hexdigest()
BASH = (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe") if os.name == "nt" else shutil.which("bash")
FAKE_COMMANDS = r"""
TRAIL_RESIDENT_FIXTURE=inert
id() { [[ "$*" == '-u' ]] && printf '0\n'; }
hostname() { [[ "$*" == '-s' ]] && printf 'trail-staging\n'; }
flock() { [[ "$*" == '-w 60 9' ]] && : > "$FIXTURE_ROOT/locked"; }
install() { [[ -f "$FIXTURE_ROOT/locked" ]] && [[ "$*" == *"$FIXTURE_ROOT/"* ]]; }
python3() { "$FIXTURE_PYTHON" "$@"; }

timeout() {
  if [[ "$1 $2" == '--kill-after=5s 550s' ]]; then
    printf 'build %s\n' "$*" >> "$FIXTURE_ROOT/calls"
    return 43
  fi
  [[ "$1 $2" == '--kill-after=2s 10s' ]] || return 64
  shift 2
  "$@"
}
docker() {
  [[ -f "$FIXTURE_ROOT/locked" ]] || return 90
  if [[ "$FIXTURE_CASE" == default ]]; then
    [[ "$*" == "image inspect local/candiapl-trail:sha-$FIXTURE_SHA" ]] || return 91
    return 1
  fi
  [[ "$1 $2" == '--host unix:///var/run/docker.sock' && -z "${DOCKER_HOST+x}${DOCKER_CONTEXT+x}${DOCKER_DEFAULT_PLATFORM+x}${TRAIL_STAGING_IMAGE+x}" ]] || return 92
  shift 2
  local output="$FIXTURE_IMAGE" target="$FIXTURE_SHA"
  case "$1" in
    info)
      [[ "$*" == *'.Containerd.Address'* && "$*" == *'.Containerd.Namespaces.Containers'* ]] || return 91
      if [[ "$FIXTURE_CASE" == wrong-store ]]; then
        printf '/var/lib/docker|overlayfs|linux|x86_64|/run/private/containerd.sock|other\n'
      else
        printf '/var/lib/docker|overlayfs|linux|x86_64|/run/containerd/containerd.sock|moby\n'
      fi ;;
    image)
      [[ "$2 $3" == 'inspect --format' && "$5" == "local/candiapl-trail:sha-$FIXTURE_SHA" ]] || return 91
      if [[ "$FIXTURE_CASE" == missing ]]; then return 1; fi
      if [[ "$FIXTURE_CASE" == mismatched ]]; then output="$FIXTURE_OTHER"; fi
      if [[ "$FIXTURE_CASE" == wrong-revision ]]; then target="${FIXTURE_SHA/a/f}"; fi
      if [[ "$4" == '{{.Id}}' ]]; then
        if [[ "$FIXTURE_CASE" == raced ]]; then output="$FIXTURE_OTHER"; fi
        printf '%s\n' "$output"
      else
        [[ "$4" == *'.RootFS.Layers'* ]] || return 91
        printf '%s|linux|amd64|%s|staging|%s\n' "$output" "$target" "$FIXTURE_DIFFS"
      fi ;;
    compose)
      printf 'compose %s\n' "$*" >> "$FIXTURE_ROOT/calls"
      [[ "$*" == *" config --quiet" ]] || return 91
      [[ "$(cat "$FIXTURE_ROOT/releases/$FIXTURE_SHA/.deployment.env")" == "TRAIL_STAGING_IMAGE=$FIXTURE_IMAGE" ]] || return 92
      # Stop at the first safe Compose precheck, before any up/down.
      return 42 ;;
    *) return 91 ;;
  esac
}

ctr() {
  [[ -f "$FIXTURE_ROOT/locked" ]] || return 90
  local options='--address /run/containerd/containerd.sock --namespace moby --timeout 10s --connect-timeout 2s'
  if [[ "$*" == "$options images check --snapshotter overlayfs name==docker.io/local/candiapl-trail:sha-$FIXTURE_SHA" ]]; then
    printf 'native check\n' >>"$FIXTURE_ROOT/calls"
    printf 'REF TYPE DIGEST STATUS SIZE UNPACKED\n'
    if [[ "$FIXTURE_CASE" == empty ]]; then return 0; fi
    local result=complete count='(13/13)' id="$FIXTURE_IMAGE" unpacked=true
    if [[ "$FIXTURE_CASE" == incomplete ]]; then result=incomplete; count='(12/13)'; fi
    if [[ "$FIXTURE_CASE" == wrong-native-index ]]; then id="$FIXTURE_OTHER"; fi
    if [[ "$FIXTURE_CASE" == packed ]]; then unpacked=false; fi
    printf '%s application/vnd.oci.image.index.v1+json %s %s %s 250.0 MiB/250.0 MiB %s\n' \
      "docker.io/local/candiapl-trail:sha-$FIXTURE_SHA" "$id" "$result" "$count" "$unpacked"
  elif [[ "$*" == "$options snapshots --snapshotter overlayfs info $FIXTURE_CHAIN" ]]; then
    printf 'native snapshot\n' >>"$FIXTURE_ROOT/calls"
    local parent="$FIXTURE_PARENT" kind='"Committed"'
    if [[ "$FIXTURE_CASE" == wrong-parent ]]; then parent="$FIXTURE_OTHER"; fi
    if [[ "$FIXTURE_CASE" == active-snapshot ]]; then kind='"Active"'; fi
    printf '{"Kind":%s,"Name":"%s","Parent":"%s"}\n' "$kind" "$FIXTURE_CHAIN" "$parent"
  else return 91
  fi
}
"""


@unittest.skipUnless(BASH and Path(BASH).is_file(), "A native or Git Bash shell is needed for the inert staging fixture.")
class ResidentImageTests(unittest.TestCase):
    def run_deploy(self, case, option=IMAGE):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            release = root / "releases" / SHA
            release.mkdir(parents=True)
            (release / ".source-complete").write_text(SHA + "\n")
            (root / "secrets").mkdir()
            (root / "secrets/trail.env").write_text("OFFLINE_FIXTURE=1\n")
            fixture_path = root.as_posix()
            source = DEPLOY.read_text(encoding="utf-8")
            self.assertEqual(source.count("root=/opt/trail-staging"), 1)
            self.assertEqual(source.count("exec 9>/var/lock/candiapl-trail-staging.lock"), 1)
            source = source.replace("root=/opt/trail-staging", f'root="{fixture_path}"').replace(
                "exec 9>/var/lock/candiapl-trail-staging.lock", f'exec 9>"{fixture_path}/deploy.lock"')
            source = source.replace("set -euo pipefail\n", 'set -euo pipefail\n[[ "${TRAIL_RESIDENT_FIXTURE:-}" == inert ]] || exit 98\n', 1)
            script = root / "deploy-fixture.sh"
            script.write_bytes(source.encode("utf-8"))
            mocks = root / "commands.sh"
            mocks.write_bytes(FAKE_COMMANDS.encode("utf-8"))
            argv = [str(BASH), str(script), SHA, "unused.tar"]
            if option is not None:
                argv += ["--resident-image", option]
            res = subprocess.run(argv, cwd=root, text=True, capture_output=True, timeout=15, env=dict(
                os.environ, BASH_ENV=mocks.as_posix(), FIXTURE_ROOT=fixture_path, FIXTURE_CASE=case,
                FIXTURE_PYTHON=Path(sys.executable).as_posix(), FIXTURE_IMAGE=IMAGE, FIXTURE_OTHER=OTHER,
                FIXTURE_SHA=SHA, FIXTURE_DIFFS=json.dumps(DIFFS), FIXTURE_PARENT=DIFFS[0], FIXTURE_CHAIN=CHAIN,
                DOCKER_HOST="unix:///irrelevant.sock", DOCKER_CONTEXT="irrelevant", DOCKER_DEFAULT_PLATFORM="linux/arm64",
                TRAIL_STAGING_IMAGE=OTHER))
            calls = (root / "calls").read_text() if (root / "calls").is_file() else ""
            selection = release / ".deployment.env"
            return res, calls, selection.read_text() if selection.is_file() else None

    def test_exact_prequalified_image_reaches_compose_by_id_without_building(self):
        result, calls, env = self.run_deploy("ready")
        self.assertEqual(result.returncode, 42, (result.stdout, result.stderr))
        self.assertIn("no build.", result.stdout)
        self.assertEqual(env, f"TRAIL_STAGING_IMAGE={IMAGE}\n")
        self.assertEqual([row.split()[0] for row in calls.splitlines()], ["native", "native", "compose"])

    def test_unverified_resident_image_never_builds_or_reaches_compose(self):
        for case in ("missing", "mismatched", "wrong-revision", "wrong-store", "empty", "incomplete",
                     "wrong-native-index", "packed", "wrong-parent", "active-snapshot", "raced"):
            with self.subTest(case=case):
                result, calls, selected = self.run_deploy(case)
                self.assertEqual(result.returncode, 3, (result.stdout, result.stderr))
                self.assertNotRegex(calls, r"(?m)^(compose|build)\b")
                self.assertIsNone(selected)

    def test_ordinary_cold_path_is_unchanged_and_invalid_option_stops(self):
        result, calls, selection = self.run_deploy("default", None)
        self.assertEqual(result.returncode, 43, (result.stdout, result.stderr))
        self.assertIn("550s docker build --pull --progress=plain", calls)
        self.assertIsNone(selection)
        invalid, calls, selection = self.run_deploy("missing", "sha256:short")
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(calls, "")
        self.assertIsNone(selection)


if __name__ == "__main__":
    unittest.main()
