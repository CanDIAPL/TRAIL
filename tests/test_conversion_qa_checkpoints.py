import os
import unittest
from unittest.mock import patch

from trail.integrations.silken import register
from trail.integrations.silken.conversion_qa import checkpoint_fits, checkpoint_hdf5
from trail.metadata import ValidationError
from trail.compiler import compile_graph
from trail.conversions import conversion_offer
from trail.registry import _add_adapter


class ConversionQACheckpointTests(unittest.TestCase):
    def names(self, env):
        with patch.dict(os.environ, env, clear=True):
            integration = register()
            installed = {}
            for adapter in integration.adapters:
                _add_adapter(installed, adapter)
            return {a.id for a in integration.adapters if ".qa." in a.id}

    def test_only_explicit_staging_configuration_exposes_checkpoints(self):
        stage = "https://staging.portal.candiapl.ca/workspace"
        self.assertFalse(self.names({"TRAIL_CALLBACK_URL": stage}))
        self.assertFalse(self.names({"TRAIL_CONVERSION_QA": "1"}))
        self.assertFalse(self.names({"TRAIL_CONVERSION_QA": "1", "TRAIL_CALLBACK_URL": "https://portal.candiapl.ca/workspace"}))
        self.assertEqual(len(self.names({"TRAIL_CONVERSION_QA": "1", "TRAIL_CALLBACK_URL": stage})), 2)

    def test_leaves_exact_file_value_untouched(self):
        for run, path, media in [
            (checkpoint_hdf5, "/arc/home/qa/converted.h5", "application/x-hdf5"),
            (checkpoint_fits, "/arc/home/qa/converted.fits", "application/fits"),
        ]:
            value = {"path": path, "mediaType": media, "name": "converted"}
            self.assertIs(run({}, value)["checkpointFile"], value)

    def test_actual_source_and_checkpoints_compile_to_two_separate_edges(self):
        stage = "https://staging.portal.candiapl.ca/workspace"
        with patch.dict(os.environ, {"TRAIL_CONVERSION_QA": "1", "TRAIL_CALLBACK_URL": stage}, clear=True):
            installed = {a.id: a for a in register().adapters}
        source = installed["candiapl.source.v1"]
        hdf5 = installed["candiapl.qa.checkpoint.hdf5.v1"]
        fits = installed["candiapl.qa.checkpoint.fits.v1"]
        fits_source = {**source.outputs[0], "mediaType": "application/fits", "semanticType": "cube"}
        tasks = [
            {"id": "source", "adapter": source.id, "inputs": [], "outputs": [fits_source]},
            {"id": "hdf5", "adapter": hdf5.id, "inputs": list(hdf5.inputs), "outputs": list(hdf5.outputs)},
            {"id": "fits", "adapter": fits.id, "inputs": list(fits.inputs), "outputs": list(fits.outputs)},
        ]
        connections = [
            {"from": {"task": "source", "output": "value"}, "to": {"task": "hdf5", "input": "file"},
             "conversion": conversion_offer(fits_source, hdf5.inputs[0])["descriptor"]},
            {"from": {"task": "hdf5", "output": "checkpointFile"}, "to": {"task": "fits", "input": "file"},
             "conversion": conversion_offer(hdf5.outputs[0], fits.inputs[0])["descriptor"]},
        ]
        out = compile_graph({"schemaVersion": 1, "pipeline": {"id": "qa_roundtrip", "tasks": tasks, "connections": connections}}, set(installed))
        steps = out["conversionTasks"]
        self.assertEqual(len(steps), 2)
        self.assertEqual(len({s["id"] for s in steps}), 2)

    def test_rejects_wrong_media_and_unconfined_paths(self):
        for val in ("https://remote.test/a.h5", "/tmp/a.h5", "/arc/home/../a.h5",
                    "/arc/home/a.fits", {"path": "/arc/home/a.h5", "mediaType": "application/fits"}):
            with self.subTest(val=val):
                with self.assertRaises(ValidationError):
                    checkpoint_hdf5({}, val)


if __name__ == "__main__":
    unittest.main()
