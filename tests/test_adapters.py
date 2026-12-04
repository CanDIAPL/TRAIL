import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipetask_auto.adapters import StepCancelled, run_astrophot, run_cutout
from pipetask_auto.metadata import ValidationError


class AdapterTests(unittest.TestCase):
    def test_cancelled_slice_does_not_launch_the_next_step(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "cancel").touch()
            parameters = {"identity": {"issuer": "cadc", "subject": "mike"}, "jobId": "job", "sliceId": "slice", "target": {"id": "one"}, "cutout": {}, "astrophot": {}}
            with patch.dict(os.environ, {"PIPETASK_SLICE_DIR": temp, "PIPETASK_CALLBACK_URL": "https://silken.example", "PIPETASK_CALLBACK_TOKEN": "x" * 40}), patch("pipetask_auto.adapters.upstream_json") as upstream:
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
            with patch.dict(os.environ, {"PIPETASK_SLICE_DIR": temp, "PIPETASK_CALLBACK_URL": "https://silken.example", "PIPETASK_CALLBACK_TOKEN": "x" * 40}), patch("pipetask_auto.adapters.upstream_json", side_effect=upstream):
                with self.assertRaises(StepCancelled):
                    run_cutout(parameters)
            self.assertEqual(calls, ["POST", "DELETE"])
            self.assertEqual(json.loads((directory / "cutout.state.json").read_text())["status"], "cancelled")

    def test_cross_slice_cube_is_rejected_before_remote_request(self):
        with patch("pipetask_auto.adapters.upstream_json") as upstream:
            with self.assertRaises(ValidationError):
                run_astrophot({"target": {"id": "wanted"}}, {"target": {"id": "different"}})
            upstream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
