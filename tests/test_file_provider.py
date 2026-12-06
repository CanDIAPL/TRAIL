"""The optional file provider keeps bytes and owner authorization at SILKEN."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from trail.adapters import StepCancelled
from trail.conversions import conversion_offer, convert_value
from trail.integrations.silken import register
from trail.integrations.silken.conversions import convert_file
from trail.metadata import ValidationError
from test_cube_conversions import port


class RemoteFileProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []
        self.responses = {}
        self.source, self.target = port(), port("application/x-hdf5")
        self.descriptor = conversion_offer(self.source, self.target)["descriptor"]
        self.context = {"identity": {"issuer": "test-issuer", "subject": "owner"},
                        "jobId": "job-one", "sliceId": "slice-00000", "taskId": "destination", "conversionId": "testConverter"}
        self.env = patch.dict(os.environ, {"TRAIL_SLICE_DIR": str(self.root), "TRAIL_CALLBACK_URL": "https://fixed.example.invalid",
                                           "TRAIL_CALLBACK_TOKEN": "x" * 40, "TRAIL_POLL_SECONDS": "0.05"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def upstream(self, url, path, **kwargs):
        self.calls.append((url, path, kwargs))
        self.assertEqual(kwargs["owner_headers"], {"x-candiapl-subject": "owner", "x-candiapl-issuer": "test-issuer"})
        if kwargs.get("method") == "POST":
            body = kwargs["body"]
            step_id = "convert-" + str(len(self.responses))
            raw = body["inputs"]["file"]
            output_path = "/arc/owner/" + step_id + ".h5"
            value = output_path if isinstance(raw, str) else {**raw, "path": output_path}
            self.responses[step_id] = {"status": "completed", "outputs": {"file": value}, "artifacts": []}
            return {"id": step_id, "status": "pending"}
        return self.responses[path.rsplit("/", 1)[-1]]

    def test_remote_conversion_forwards_only_refs_and_reuses_completed_item(self):
        with patch("trail.integrations.silken.conversions.upstream_json", side_effect=self.upstream):
            converted = convert_file(parameters=self.context, value="/arc/owner/input.fits", source=self.source, target=self.target, descriptor=self.descriptor)
            self.assertEqual(converted, "/arc/owner/convert-0.h5")
            repeated = convert_file(parameters=self.context, value="/arc/owner/input.fits", source=self.source, target=self.target, descriptor=self.descriptor)
            self.assertEqual(repeated, converted)
            self.assertEqual(len(self.calls), 2)
            body = self.calls[0][2]["body"]
            self.assertEqual(body["adapter"], "candiapl.file.convert.v1")
            self.assertEqual(body["sourceMediaType"], "application/fits")
            self.assertEqual(body["targetMediaType"], "application/x-hdf5")
            self.assertEqual(body["conversion"], self.descriptor)
            self.assertEqual(body["inputs"], {"file": "/arc/owner/input.fits"})
            self.assertNotIn("target", body)
            with self.assertRaisesRegex(ValidationError, "does not match"):
                convert_file(parameters=self.context, value="/arc/owner/changed.fits", source=self.source, target=self.target, descriptor=self.descriptor)

    def test_both_modes_and_multiple_files_dispatch_with_independent_idempotency(self):
        self.source["cardinality"] = self.target["cardinality"] = "many"
        for mode in ("inline", "per-slice"):
            with self.subTest(mode=mode), patch("trail.registry.enabled_integrations", return_value=(register(),)), patch("trail.integrations.silken.conversions.upstream_json", side_effect=self.upstream):
                context = {**self.context, "conversionId": "convert" + mode.replace("-", "")}
                result = convert_value(["/arc/owner/a.fits", "/arc/owner/b.fits"], self.source, self.target,
                                       {**self.descriptor, "execution": mode}, context=context)
                self.assertEqual(len(result), 2)
                self.assertNotEqual(result[0], result[1])
        posts = [kwargs["body"] for _, _, kwargs in self.calls if kwargs.get("method") == "POST"]
        self.assertEqual(len({body["idempotencyKey"] for body in posts}), 4)

    def test_cancel_before_submission_and_remote_failure_are_ordinary_errors(self):
        (self.root / "cancel").touch()
        with patch("trail.integrations.silken.conversions.upstream_json") as upstream, self.assertRaises(StepCancelled):
            convert_file(parameters=self.context, value="/arc/owner/a.fits", source=self.source, target=self.target, descriptor=self.descriptor)
        upstream.assert_not_called()
        (self.root / "cancel").unlink()
        with patch("trail.integrations.silken.conversions.upstream_json", side_effect=[{"id": "convert-one"}, {"status": "failed"}]), self.assertRaisesRegex(ValidationError, "layout"):
            convert_file(parameters=self.context, value="/arc/owner/a.fits", source=self.source, target=self.target, descriptor=self.descriptor)
        state = json.loads((self.root / "testConverter.state.json").read_text())
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["id"], "convert-one")

    def test_provider_never_claims_other_paths_or_accepts_traversal(self):
        with patch("trail.integrations.silken.conversions.upstream_json") as upstream:
            self.assertIs(convert_file(parameters=self.context, value="/other/input.fits", source=self.source, target=self.target, descriptor=self.descriptor), NotImplemented)
            with self.assertRaises(ValidationError):
                convert_file(parameters=self.context, value="/arc/../private", source=self.source, target=self.target, descriptor=self.descriptor)
            upstream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
