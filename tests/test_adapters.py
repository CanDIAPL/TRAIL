import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from trail.adapters import StepCancelled
from trail.integrations.silken.adapters import run_astrophot, run_cutout
from trail.metadata import ValidationError


class AdapterTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "silken"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_cancelled_slice_does_not_launch_the_next_step(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "cancel").touch()
            parameters = {"identity": {"issuer": "cadc", "subject": "mike"}, "jobId": "job", "sliceId": "slice", "target": {"id": "one"}, "cutout": {}, "astrophot": {}}
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": temp, "TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json") as upstream:
                with self.assertRaises(StepCancelled):
                    run_astrophot(parameters, {"target": parameters["target"], "step_id": "cutout_done"})
                upstream.assert_not_called()

    def test_cancellation_reaches_active_remote_step(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            calls = []
            def upstream(url, path, **options):
                calls.append(options.get("method", "GET"))
                if options.get("method") == "POST":
                    (directory / "cancel").touch()
                    return {"id": "owned-step", "status": "pending"}
                return {"id": "owned-step", "status": "cancelled"}
            parameters = {"identity": {"issuer": "cadc", "subject": "mike"}, "jobId": "job", "sliceId": "slice", "target": {"id": "one"}, "cutout": {}, "astrophot": {}}
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": temp, "TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json", side_effect=upstream):
                with self.assertRaises(StepCancelled):
                    run_cutout(parameters)
            self.assertEqual(calls, ["POST", "DELETE"])
            self.assertEqual(json.loads((directory / "cutout.state.json").read_text())["status"], "cancelled")

    def test_terminal_poll_failure_attempts_remote_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def upstream(url, path, **options):
                method = options.get("method", "GET")
                calls.append(method)
                if method == "POST":
                    return {"id": "owned-step", "status": "pending"}
                if method == "DELETE":
                    return {"id": "owned-step", "status": "cancelled"}
                raise urllib.error.URLError("Temporary outage")
            parameters = {"identity": {"issuer": "cadc", "subject": "mike"}, "jobId": "job", "sliceId": "slice", "target": {"id": "one"}, "cutout": {}, "astrophot": {}}
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": temp, "TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json", side_effect=upstream), patch("trail.integrations.silken.adapters.time.sleep"):
                with self.assertRaises(urllib.error.URLError):
                    run_cutout(parameters)
            self.assertEqual(calls[-1], "DELETE")
            state = json.loads((Path(temp) / "cutout.state.json").read_text())
            self.assertEqual(state["remoteCleanup"], "confirmed")
            self.assertEqual(state["id"], "owned-step")

    def test_timeout_preserves_unconfirmed_cleanup_and_remote_id(self):
        with tempfile.TemporaryDirectory() as temp:
            parameters = {"identity": {"issuer": "cadc", "subject": "mike"}, "jobId": "job", "sliceId": "slice", "target": {"id": "one"}, "cutout": {}, "astrophot": {}}
            def upstream(url, path, **options):
                if options.get("method") == "DELETE":
                    raise urllib.error.URLError("Offline")
                return {"id": "owned-step", "status": "pending"}
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": temp, "TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json", side_effect=upstream) as cleanup, patch("trail.integrations.silken.adapters.time.monotonic", side_effect=[0, 21601]):
                with self.assertRaises(TimeoutError):
                    run_cutout(parameters)
            self.assertEqual(cleanup.call_args.kwargs["method"], "DELETE")
            state = json.loads((Path(temp) / "cutout.state.json").read_text())
            self.assertEqual(state["remoteCleanup"], "unconfirmed")
            self.assertEqual(state["id"], "owned-step")
            self.assertIn("could not be confirmed", state["cleanupError"])

    def test_cross_slice_cube_is_rejected_before_remote_request(self):
        with patch("trail.integrations.silken.adapters.upstream_json") as upstream:
            with self.assertRaises(ValidationError):
                run_astrophot({"target": {"id": "wanted"}}, {"target": {"id": "different"}})
            upstream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
