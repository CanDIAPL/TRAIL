"""Confirm the authored calibration dot is one reviewed per-slice step."""
import copy
import unittest

from trail.compiler import compile_graph
from trail.integrations.silken import register
from trail.integrations.silken.preparation_contract import PREPARATION_OUTPUTS
from trail.registry import Adapter, port
from trail.validation import validate_pipeline


class InlineAstroCalibrationTest(unittest.TestCase):
    def setUp(self):
        self.entries = {entry.id: entry for entry in register().adapters}
        source_id = "candiapl.cutout.v1"
        target_id = "mmp.5334d965-7286-465b-ad58-161bc0a598c1.fc4eee91-4dfc-45b1-bd5c-cdb446e6af69"
        def fit(*, parameters, cutouts, models):
            raise AssertionError("Graph validation must not execute any tool")
        self.entries[target_id] = Adapter(target_id, fit, "Published AstroPhot", PREPARATION_OUTPUTS, (port("results"),))
        tasks = [{"id": task_id, "adapter": adapter_id, "inputs": copy.deepcopy(list(self.entries[adapter_id].inputs)),
                  "outputs": copy.deepcopy(list(self.entries[adapter_id].outputs))}
                 for task_id, adapter_id in (("orchard", source_id), ("fit", target_id))]
        edge = {"from": {"task": "orchard", "output": "cube"}, "to": {"task": "fit", "input": "cutouts"},
                "conversion": {"kind": "astrophot-calibration", "execution": "per-slice", "version": 1,
                               "settings": {"mode": "estimated", "psf_fwhm_arcsec": 4, "acknowledged": True}}}
        self.payload = {"schemaVersion": 1, "pipeline": {"id": "inline_fit", "tasks": tasks, "connections": [edge],
                                                         "externalInputs": [{"task": "fit", "input": "models"}]}}

    def test_one_reviewed_estimated_converter_with_separate_models(self):
        checked = validate_pipeline(self.payload, self.entries)
        self.assertTrue(checked["runnable"], checked["errors"])
        compiled = compile_graph(self.payload, set(self.entries))
        self.assertEqual(len(compiled["manifest"]["tasks"]), 2)
        self.assertEqual(len(compiled["conversionTasks"]), 1)
        self.assertEqual(compiled["manifest"]["externalInputs"], [{"task": "fit", "input": "models"}])

    def test_raw_cube_and_invalid_converter_are_never_runnable(self):
        for case in ("raw", "models", "inline", "unconfirmed"):
            with self.subTest(case=case):
                payload = copy.deepcopy(self.payload)
                edge = payload["pipeline"]["connections"][0]
                if case == "raw":
                    del edge["conversion"]
                elif case == "models":
                    edge["to"]["input"] = "models"
                elif case == "inline":
                    edge["conversion"]["execution"] = "inline"
                else:
                    edge["conversion"]["settings"]["acknowledged"] = False
                checked = validate_pipeline(payload, self.entries)
                self.assertFalse(checked["runnable"])
                self.assertFalse(checked["connections"][0]["compatible"])
                if case == "raw":
                    self.assertTrue(checked["connections"][0]["offer"]["available"])
