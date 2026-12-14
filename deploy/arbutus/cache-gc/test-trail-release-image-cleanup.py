import pathlib
import json
import io
import re
import stat
import tarfile
import subprocess
import importlib.util
import tempfile
import unittest
from unittest.mock import patch

import trail_release_image_cleanup as cleanup

HERE = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("preview", HERE / "trail-tagged-gc-preview.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

def tag(n):
    return g.TAG + f"{n:040x}"

def image(n):
    return "sha256:" + f"{n:064x}"

def state():
    return dict(current=tag(13), active=image(13), keep={image(n) for n in range(10, 14)},
                refs={image(13)}, free=g.FLOOR + 1024, observed={tag(n):image(n) for n in range(1,14)},
                records={tag(n): dict(id=image(n), only_tag=True, when=n, age=50000) for n in range(1, 14)})

class Retention(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.path = pathlib.Path(self.scratch.name)
        self.calls = []

    def run_case(self, scan, *, current=tag(13), previous="", fail=None, time=lambda: 200, lock=lambda: True):
        def docker(*cmd):
            assert cmd[:2] in (("image", "rm"), ("image", "ls")), cmd
            self.calls.append(cmd)
            if fail == "unknown":
                if cmd[:2] == ("image", "rm"):
                    raise subprocess.TimeoutExpired(cmd, 45)
                return "not-absent"
            if cmd[:2] == ("image", "rm"):
                assert cmd[2] == "--no-prune" and len(cmd) == 4
                scan["records"].pop(cmd[3])
                scan["observed"].pop(cmd[3])
            if fail == "timeout-after-removal" and cmd[:2] == ("image", "rm"):
                raise subprocess.TimeoutExpired(cmd, 45)
            if fail == "present" and cmd[:2] == ("image", "ls"):
                return "not-absent"
            return ""
        with cleanup.Interlock(self.path) as gate:
            return cleanup.run_cleanup(g, lambda: scan, docker, lock, time, gate, current, previous)

    def test_regular_deployment_above_floor_uses_only_exact_images(self):
        self.assertEqual(self.run_case(state())["removed"], [tag(n) for n in range(1,5)])
        self.assertEqual(len(self.calls), 8)
        self.assertFalse(list(self.path.glob("pending*.json")))

    def test_immediate_previous_protected_even_outside_latest_three(self):
        self.assertEqual(self.run_case(state(), previous=tag(1))["removed"], [tag(n) for n in range(2,6)])

    def test_unverified_previous_stops_before_operation(self):
        with self.assertRaisesRegex(cleanup.Hold, "Immediate previous"):
            self.run_case(state(), previous=tag(99))
        self.assertFalse(self.calls)

    def test_initial_same_release_pointer_drift_stops(self):
        with self.assertRaisesRegex(cleanup.Hold, "Current release"):
            self.run_case(state(), current=tag(11))
        self.assertFalse(self.calls)

    def test_floor_does_not_override_critical_pressure(self):
        s = state(); s["free"] = g.CRITICAL - 1
        self.assertEqual(self.run_case(s)["state"], "critical-hold")
        self.assertFalse(self.calls)

    def test_never_act_on_referenced_alias_or_fresh_image(self):
        s = state()
        s["refs"].add(image(1))
        s["records"][tag(2)]["only_tag"] = False
        s["records"][tag(3)]["age"] = g.MIN_AGE - 1
        self.assertEqual(self.run_case(s)["removed"], [tag(n) for n in range(4,8)])

    def test_late_budget_holds_without_docker_or_state_entry(self):
        self.assertEqual(self.run_case(state(), time=lambda: g.POST_RESERVE - 1)["state"], "budget-hold")
        self.assertFalse(self.calls)
        self.assertFalse(list(self.path.glob("pending*.json")))

    def test_lock_loss_stops_before_receipt(self):
        steps = iter([True, True, False])
        with self.assertRaisesRegex(cleanup.Hold, "lock changed"):
            self.run_case(state(), lock=lambda: next(steps))
        self.assertFalse(self.calls)
        self.assertFalse(list(self.path.glob("pending*.json")))

    def receipt_file(self, name, t, img):
        path = self.path / name
        path.write_text(json.dumps({"schema":1,"tag":t,"image":img}))
        path.chmod(0o600)
        return path

    def test_ambiguous_command_is_quarantined_without_blocking_unrelated_releases(self):
        with self.assertRaisesRegex(cleanup.Hold, "Exact absence") as first:
            self.run_case(state(), fail="unknown")
        self.assertEqual(cleanup.hold_report(first.exception)["reason"], "tag-absence-unconfirmed")
        path = self.path / ("pending-"+f"{1:040x}"+".json")
        retained = path.read_bytes()
        after = self.run_case(state())
        self.assertEqual(after["removed"], [tag(n) for n in range(2,6)])
        self.assertEqual(after["quarantinedCount"], 1)
        self.assertEqual(path.read_bytes(), retained)
        self.assertEqual([c[3] for c in self.calls if c[:2] == ("image", "rm")].count(tag(1)), 1)

    def test_legacy_receipt_is_immutable_and_its_image_aliases_are_quarantined(self):
        legacy = self.receipt_file("pending.json",tag(1),image(1))
        retained = legacy.read_bytes()
        s = state()
        s["records"][tag(2)]["id"] = s["observed"][tag(2)] = image(1)
        result = self.run_case(s)
        self.assertEqual(result["removed"], [tag(n) for n in range(3,7)])
        self.assertEqual(result["quarantinedCount"],1)
        self.assertEqual(legacy.read_bytes(),retained)

    def test_absent_quarantine_stays_protected_and_lives_across_deploys(self):
        legacy = self.receipt_file("pending.json",tag(1),image(1))
        s = state(); s["observed"].pop(tag(1)); s["records"].pop(tag(1))
        self.assertEqual(self.run_case(s)["quarantinedCount"],1)
        self.assertTrue(legacy.is_file())

    def test_reassigned_or_untrusted_receipt_fails_closed(self):
        legacy = self.receipt_file("pending.json",tag(1),image(99))
        with self.assertRaisesRegex(cleanup.Hold,"reassigned"):
            self.run_case(state())
        legacy.chmod(0o644)
        with self.assertRaisesRegex(cleanup.Hold,"custody"):
            self.run_case(state())
        self.assertFalse(self.calls)

    def test_incomplete_snapshot_does_not_turn_absent_records_into_removal(self):
        legacy = self.receipt_file("pending.json",tag(1),image(1))
        s=state();s["records"].pop(tag(1))
        s["observed"][tag(1)]=image(99)
        with self.assertRaisesRegex(cleanup.Hold,"reassigned"):
            self.run_case(s)
        self.assertTrue(legacy.is_file())
        self.assertFalse(self.calls)

    def test_timed_out_command_is_not_replayed_when_effect_is_independently_verified(self):
        s = state()
        expected = [tag(n) for n in range(1, 5)]
        result = self.run_case(s, fail="timeout-after-removal")
        self.assertEqual(result["removed"], expected)
        self.assertEqual(result["verifiedAfterUncertainExit"], expected)
        self.assertEqual([c[3] for c in self.calls if c[:2] == ("image", "rm")], expected)
        self.assertFalse(list(self.path.glob("pending*.json")))

    def test_unconfirmed_absence_never_clears_interlock(self):
        with self.assertRaisesRegex(cleanup.Hold, "Exact absence"):
            self.run_case(state(), fail="present")
        self.assertTrue((self.path / ("pending-"+f"{1:040x}"+".json")).exists())
        self.assertEqual(len(self.calls), 2)

class Deadline(unittest.TestCase):
    def test_longer_budget_is_confined_to_exact_single_tag_operation(self):
        with patch.object(cleanup.subprocess, "run") as process:
            process.return_value.returncode = 0
            process.return_value.stdout = ""
            invoke = cleanup.release_docker(g, lambda: 200)
            invoke("image", "rm", "--no-prune", tag(1))
            self.assertEqual(process.call_args.kwargs["timeout"], cleanup.REMOVE_SECONDS)
            invoke("image", "inspect", tag(1))
            self.assertEqual(process.call_args.kwargs["timeout"], g.COMMAND_CAP)
            with self.assertRaises(cleanup.Hold):
                invoke("image", "rm", "--force", tag(1))
            with self.assertRaises(cleanup.Hold):
                invoke("image", "rm", "--no-prune", "other:latest")
            self.assertEqual(process.call_count, 2)
    def test_longer_removal_must_still_leave_the_post_checks_reserve(self):
        with patch.object(cleanup.subprocess, "run") as process:
            invoke = cleanup.release_docker(g, lambda: cleanup.reserved_seconds(g)-1)
            with self.assertRaises(cleanup.Hold):
                invoke("image", "rm", "--no-prune", tag(1))
            process.assert_not_called()

class SafeDiagnostic(unittest.TestCase):
    def test_report_never_echoes_arbitrary_errors(self):
        needle = "private-host token=not-for-logs"
        for error in (OSError(needle), ValueError(needle), KeyError(needle),
                      subprocess.TimeoutExpired(["docker", needle], 45),
                      cleanup.Hold(needle), cleanup.Hold(needle, needle)):
            with self.subTest(error=type(error)):
                result = cleanup.hold_report(error)
                self.assertEqual(result["state"], "hold")
                self.assertEqual(result["reason"], "preflight-or-outcome-unconfirmed")
                self.assertNotIn(needle, repr(result))

    def test_an_allowlisted_reason_does_not_echo_error_message(self):
        error = cleanup.Hold("internal details", cleanup.HoldReason.RECEIPT_CUSTODY)
        result = cleanup.hold_report(error)
        self.assertEqual(result["reason"], "receipt-custody-unconfirmed")
        self.assertNotIn("internal details", repr(result))

class SourceExtraction(unittest.TestCase):
    def test_root_extraction_disallows_archive_group_write(self):
        deploy = HERE.parent / "deploy.sh"
        match = re.search(r"^extract_release_source\(\) \(\n.*?^\)$", deploy.read_text(), re.M | re.S)
        self.assertIsNotNone(match, "Use the production extraction block")
        with tempfile.TemporaryDirectory() as scratch:
            root = pathlib.Path(scratch)
            archive, dest = root / "source.tar", root / "release"
            dest.mkdir()
            with tarfile.open(archive, "w") as stream:
                folder = tarfile.TarInfo("cache-gc")
                folder.type = tarfile.DIRTYPE; folder.mode = 0o775
                stream.addfile(folder)
                for name, mode in (("helper.py", 0o664), ("preview.py", 0o775)):
                    data = b"unchanged source\n"
                    entry = tarfile.TarInfo("cache-gc/" + name)
                    entry.mode = mode; entry.size = len(data)
                    stream.addfile(entry, io.BytesIO(data))
            command = match.group() + '\nextract_release_source "$1" "$2"'
            subprocess.run(["bash", "-euc", command, "archive-test", str(archive), str(dest)], check=True)
            self.assertEqual(stat.S_IMODE((dest / "cache-gc").stat().st_mode), 0o755)
            for name, mode in (("helper.py", 0o644), ("preview.py", 0o755)):
                path = dest / "cache-gc" / name
                self.assertEqual(path.read_bytes(), b"unchanged source\n")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

if __name__ == "__main__":
    unittest.main()
