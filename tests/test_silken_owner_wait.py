"""SILKEN owner readiness uses the existing worker ID and job deadline."""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from trail.integrations.silken import adapters


class SilkenOwnerWaitTests(unittest.TestCase):
    step = "cutout-0123456789ab"
    target = {"id": "target"}
    identity = {"issuer": "https://cadc.example", "subject": "owner"}

    def run_fixture(self, errors, *, deadline="21600", cancel_after=None):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            state = directory / "Cutout.state.json"
            state.write_text(json.dumps({"id": self.step, "status": "running", "adapter": "candiapl.cutout.v1"}))
            clock = [0]
            polls, cleanups = [], []

            def sleep(seconds):
                clock[0] += seconds
                if cancel_after is not None and clock[0] >= cancel_after:
                    (directory / "cancel").touch()

            def upstream(url, path, **kw):
                self.assertEqual(path, "/api/trail/service/steps/" + self.step)
                self.assertEqual(kw.get("method", "GET"), "GET")
                self.assertEqual(kw["owner_headers"], {
                    "x-candiapl-issuer": self.identity["issuer"],
                    "x-candiapl-subject": self.identity["subject"],
                })
                polls.append(clock[0])
                err = next(errors, None)
                if err is not None:
                    raise err
                return {"status": "completed", "outputs": {"cube": {"target": self.target}}, "artifacts": []}

            def cleanup(path, identity, *, status):
                self.assertEqual(path, state)
                self.assertEqual(identity, self.identity)
                cleanups.append(status)
                return False

            with patch.dict(os.environ, {
                "TRAIL_SLICE_DIR": tmp, "TRAIL_CALLBACK_URL": "https://silken.example",
                "TRAIL_CALLBACK_TOKEN": "x" * 40, "TRAIL_STEP_TIMEOUT_SECONDS": deadline,
            }), patch.object(adapters, "time", SimpleNamespace(
                monotonic=lambda: clock[0], time=lambda: clock[0], sleep=sleep
            )), patch.object(adapters, "upstream_json", upstream), patch.object(adapters, "cancel_remote_step", cleanup):
                try:
                    result = adapters.run_cutout({
                        "taskId": "Cutout", "jobId": "job", "sliceId": "slice", "identity": self.identity,
                        "target": self.target, "cutout": {},
                    })
                    self.assertEqual(result["cube"]["stepId"], self.step)
                    self.assertTrue((directory / "Cutout.completed.json").is_file())
                    return "completed", clock[0], polls, cleanups
                except (TimeoutError, urllib.error.HTTPError, adapters.StepCancelled) as e:
                    self.assertFalse((directory / "Cutout.completed.json").exists())
                    return type(e).__name__, clock[0], polls, cleanups

    def http(self, code, message, error="pipeline_unavailable"):
        body = io.BytesIO(json.dumps({"error": error, "message": message}).encode())
        return urllib.error.HTTPError("https://silken.example", code, "test status", None, body)

    def test_temporary_owner_recovery_preserves_existing_worker(self):
        for code, message in (
            (409, "The job owner needs an active SILKEN sign-in to continue this pipeline"),
            (503, "The owner's CANFAR workspace is still starting."),
        ):
            with self.subTest(code=code):
                outcome, elapsed, polls, cleanups = self.run_fixture(self.http(code, message) for _ in range(9))
                self.assertEqual((outcome, elapsed, len(polls), cleanups), ("completed", 270, 10, []))

    def test_other_http_conflict_has_unchanged_retry_and_cleanup(self):
        outcome, elapsed, polls, cleanups = self.run_fixture(
            self.http(409, "Conflicting immutable inputs") for _ in range(9)
        )
        self.assertEqual((outcome, elapsed, len(polls), cleanups), ("HTTPError", 90, 7, ["failed"]))

    def test_earlier_job_deadline_and_owner_wait_limit_bound_wait(self):
        for deadline, expected in (("61", 61), ("21600", 900)):
            with self.subTest(deadline=deadline):
                outcome, elapsed, polls, cleanups = self.run_fixture(
                    (self.http(503, "The owner's CANFAR workspace is still starting.") for _ in range(60)),
                    deadline=deadline,
                )
                self.assertEqual((outcome, elapsed, cleanups), ("TimeoutError", expected, ["failed"]))
                self.assertTrue(all(t <= expected for t in polls))

    def test_owner_cancellation_still_cleans_up_exact_step(self):
        outcome, elapsed, polls, cleanups = self.run_fixture(
            (self.http(409, "The job owner needs an active SILKEN sign-in to continue this pipeline") for _ in range(9)),
            cancel_after=30,
        )
        self.assertEqual((outcome, elapsed, len(polls), cleanups), ("StepCancelled", 30, 1, ["cancelled"]))


if __name__ == "__main__":
    unittest.main()
