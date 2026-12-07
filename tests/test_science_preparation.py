import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from trail.adapters import StepCancelled, dispatch
from trail.compiler import compile_graph
from trail.integrations.silken import register
from trail.integrations.silken.preparation import ADAPTER_ID, run_preparation
from trail.integrations.silken.preparation_contract import PREPARATION_OUTPUTS
from trail.metadata import ValidationError
from trail.registry import Adapter, port
from trail.workflows import validate_registered_contracts, validate_value


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {"TRAIL_SLICE_DIR": str(self.root), "TRAIL_CALLBACK_URL": "https://silken.example",
                                                  "TRAIL_CALLBACK_TOKEN": "x" * 40})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.parameters = {"taskId": "prepare", "jobId": "job", "sliceId": "slice", "identity": {"issuer": "cadc", "subject": "owner"},
                           "calibration": {"mode": "estimated", "acknowledged": True, "psf_fwhm_arcsec": 2},
                           "models": [{"name": "source", "type": "point model", "params": {"sampling_mode": "midpoint"}}]}
        self.cube = {"step_id": "cutout-" + "a" * 12, "target": {"id": "one"}, "files": [{"path": "/arc/home/owner/image.fits"}]}
        self.output = {"cutouts": [{"name": "image", **{key: {"path": "/arc/home/owner/prepared/" + key + ".fits", "hdu": 0}
                                                       for key in ("image", "variance", "mask", "psf")}}],
                       "models": [{"name": "source", "type": "point model", "ra": 150.0, "dec": 2.0, "params": {"sampling_mode": "midpoint"}}],
                       "provenance": {"calibration": "estimated", "images": [{"estimated": True}]}}
        self.step_id = "prepare-" + "b" * 12

    def response(self, **changes):
        return {"id": self.step_id, "status": "completed", "target": self.cube["target"], "outputs": copy.deepcopy(self.output), **changes}

    def test_owner_bound_preparation_replays_completed_values_without_another_post(self):
        with patch("trail.integrations.silken.preparation.upstream_json", side_effect=[{"id": self.step_id}, self.response()]) as upstream:
            self.assertEqual(run_preparation(parameters=self.parameters, cube=self.cube), self.output)
            self.assertEqual(run_preparation(parameters=self.parameters, cube=self.cube), self.output)
            self.assertEqual(upstream.call_count, 2)
            body = upstream.call_args_list[0].kwargs["body"]
            self.assertEqual(body["adapter"], ADAPTER_ID)
            self.assertEqual(body["calibration"], self.parameters["calibration"])
            self.assertEqual(body["models"], self.parameters["models"])
            self.assertEqual(upstream.call_args_list[0].kwargs["owner_headers"], {"x-candiapl-issuer": "cadc", "x-candiapl-subject": "owner"})
            self.assertNotIn("image", body)
            self.assertNotIn("command", body)
            changed = copy.deepcopy(self.parameters)
            changed["models"][0]["params"]["sampling_mode"] = "auto"
            with self.assertRaisesRegex(ValidationError, "different inputs"):
                run_preparation(parameters=changed, cube=self.cube)
            self.assertEqual(upstream.call_count, 2)
        state = json.loads((self.root / "prepare.state.json").read_text())
        self.assertEqual(state["id"], self.step_id)
        self.assertEqual(state["status"], "completed")
        self.assertNotIn("token", state)
        for field in PREPARATION_OUTPUTS:
            validate_value(self.output[field["name"]], field)

    def test_cancelled_dependency_never_submits_preparation(self):
        (self.root / "cancel").touch()
        with patch("trail.integrations.silken.preparation.upstream_json") as upstream, self.assertRaises(StepCancelled):
            run_preparation(parameters=self.parameters, cube=self.cube)
        upstream.assert_not_called()

    def test_changed_request_after_uncertain_post_cannot_reuse_the_reservation(self):
        with patch("trail.integrations.silken.preparation.upstream_json", side_effect=TimeoutError("unavailable")):
            with self.assertRaises(TimeoutError):
                run_preparation(parameters=self.parameters, cube=self.cube)
        self.parameters["calibration"]["psf_fwhm_arcsec"] = 3
        with patch("trail.integrations.silken.preparation.upstream_json") as upstream, self.assertRaisesRegex(ValidationError, "different inputs"):
            run_preparation(parameters=self.parameters, cube=self.cube)
        upstream.assert_not_called()

    def test_foreign_identity_target_and_missing_calibrated_values_are_rejected(self):
        for value in (self.response(id="prepare-" + "c" * 12), self.response(target={"id": "foreign"}),
                      self.response(outputs={"cutouts": [], "models": []})):
            with self.subTest(value=value):
                for path in self.root.iterdir():
                    path.unlink()
                with patch("trail.integrations.silken.preparation.upstream_json", side_effect=[{"id": self.step_id}, value]), self.assertRaises(ValidationError):
                    run_preparation(parameters=self.parameters, cube=self.cube)
                self.assertFalse((self.root / "prepare.completed.json").exists())

    def test_explicit_three_task_graph_compiles_with_exact_registered_ports(self):
        entries = {entry.id: entry for entry in register().adapters}
        def published(*, parameters, cutouts, models):
            return {"results": {}}
        published_id = "mmp.5334d965-7286-465b-ad58-161bc0a598c1.fc4eee91-4dfc-45b1-bd5c-cdb446e6af69"
        entries[published_id] = Adapter(published_id, published, "Reviewed AstroPhot", PREPARATION_OUTPUTS, (port("results"),))
        tasks = [{"id": name, "adapter": identifier, "inputs": list(entries[identifier].inputs), "outputs": list(entries[identifier].outputs)}
                 for name, identifier in (("cutout", "candiapl.cutout.v1"), ("prepare", ADAPTER_ID), ("astrophot", published_id))]
        graph = {"id": "authored", "tasks": tasks, "connections": [
            {"from": {"task": "cutout", "output": "cube"}, "to": {"task": "prepare", "input": "cube"}},
            {"from": {"task": "prepare", "output": "cutouts"}, "to": {"task": "astrophot", "input": "cutouts"}},
            {"from": {"task": "prepare", "output": "models"}, "to": {"task": "astrophot", "input": "models"}},
        ], "externalInputs": []}
        compiled = compile_graph({"schemaVersion": 1, "pipeline": graph}, set(entries))
        validate_registered_contracts(compiled["manifest"], entries)
        self.assertEqual(len(compiled["manifest"]["connections"]), 3)
        self.assertNotIn("astrophot.joint.v1", compiled["source"])
        invalid = copy.deepcopy(graph)
        invalid["connections"][1]["from"] = {"task": "cutout", "output": "cube"}
        with self.assertRaises(ValidationError):
            compile_graph({"schemaVersion": 1, "pipeline": invalid}, set(entries))

    def test_registered_dispatch_rejects_missing_file_members_before_consumption(self):
        entry = next(item for item in register().adapters if item.id == ADAPTER_ID)
        output = copy.deepcopy(self.output)
        del output["cutouts"][0]["variance"]
        from dataclasses import replace
        def malformed(*, parameters, cube):
            return output
        with patch("trail.registry.catalog", return_value={entry.id: replace(entry, callable=malformed)}), self.assertRaises(ValidationError):
            dispatch(entry.id, self.parameters, {"cube": self.cube})
