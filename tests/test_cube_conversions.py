"""Image roundtrips, declared policies, execution boundaries, and file confinement."""

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import h5py
import numpy as np
from astropy.io import fits

from trail.adapters import dispatch_conversion, wrap_value
from trail.compiler import compile_graph
from trail.conversions import connection_diagnostics, conversion_execution, conversion_offer, convert_value
from trail.cube_formats import CubeConversionError, convert_cube
from trail.metadata import ValidationError, variable


def port(media="application/fits", **fields):
    return variable({"name": "fileValue", "type": "file", "mediaType": media, "semanticType": "cube", **fields}, "File test")


def pipeline(source, target, descriptor):
    return {"schemaVersion": 1, "pipeline": {"id": "converted_pipeline", "tasks": [
        {"id": "producer", "adapter": "test.producer", "outputs": [{**source, "name": "result"}]},
        {"id": "consumer", "adapter": "test.consumer", "inputs": [{**target, "name": "item"}], "outputs": [{"name": "result", "type": "object"}]},
    ], "connections": [{"from": {"task": "producer", "output": "result"}, "to": {"task": "consumer", "input": "item"}, "conversion": descriptor}]}}


class CubeRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def roundtrip(self, source, stem):
        intermediate, result = self.root / (stem + ".h5"), self.root / (stem + "-roundtrip.fits")
        convert_cube(source, intermediate, source_format="fits", target_format="hdf5")
        convert_cube(intermediate, result, source_format="hdf5", target_format="fits")
        return intermediate, result

    def test_numeric_dtypes_preserve_shape_and_exact_large_integer_values(self):
        for dtype in ("int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64", "float32", "float64"):
            with self.subTest(dtype=dtype):
                values = np.arange(60, dtype=dtype).reshape(3, 4, 5)
                if dtype == "uint64":
                    values.flat[:4] = [2**53 + 1, 2**63 + 19, 2**64 - 1, 0]
                if dtype == "int64":
                    values.flat[:4] = [-2**63, 2**63 - 1, 2**53 + 7, -2**60 + 11]
                source = self.root / (dtype + ".fits")
                fits.PrimaryHDU(values).writeto(source)
                intermediate, result = self.roundtrip(source, dtype)
                with h5py.File(intermediate) as handle, fits.open(result) as hdus:
                    np.testing.assert_array_equal(handle["data"][:], values)
                    np.testing.assert_array_equal(hdus[0].data, values)
                    self.assertEqual(hdus[0].data.dtype.kind, values.dtype.kind)
                    self.assertEqual(hdus[0].data.dtype.itemsize, values.dtype.itemsize)
                    hdus.verify("exception")

    def test_all_image_hdus_wcs_comments_and_nonfinite_pixels_survive(self):
        cube = np.arange(120, dtype=np.float64).reshape(3, 5, 8)
        cube[0, 0, :3] = np.nan, np.inf, -np.inf
        header = fits.Header()
        for name, value in {"CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN", "CTYPE3": "FREQ", "CRVAL1": 150.25, "CDELT1": -0.0001, "CRPIX1": 4, "BUNIT": "Jy/beam"}.items():
            header[name] = value
        header.add_comment("one")
        header.add_comment("two")
        header.add_history("first")
        header.add_history("second")
        source = self.root / "multi.fits"
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(cube, header=header, name="SCI"),
                      fits.ImageHDU(np.arange(12, dtype=np.uint16).reshape(3, 4), name="MASK")]).writeto(source)
        intermediate, result = self.roundtrip(source, "multi")
        with h5py.File(intermediate) as handle, fits.open(result) as restored:
            self.assertEqual(len(restored), 3)
            self.assertIsNone(restored[0].data)
            self.assertEqual(handle["data"].id, handle["hdus/0001/data"].id)
            np.testing.assert_equal(restored[1].data, cube)
            self.assertEqual(restored[1].header["CTYPE3"], "FREQ")
            self.assertEqual(restored[1].header["CDELT1"], -0.0001)
            self.assertEqual(restored[1].header["BUNIT"], "Jy/beam")
            self.assertEqual(list(restored[1].header["HISTORY"]), ["first", "second"])
            self.assertEqual(list(restored[1].header["COMMENT"]), ["one", "two"])
            restored.verify("exception")

    def test_scaled_and_compressed_images_preserve_physical_values(self):
        source = self.root / "scaled.fits"
        hdu = fits.PrimaryHDU(np.arange(12, dtype=np.int16).reshape(3, 4))
        hdu.header["BSCALE"], hdu.header["BZERO"], hdu.header["BLANK"] = 2.5, 10, 0
        hdu.writeto(source)
        _, result = self.roundtrip(source, "scaled")
        with fits.open(source) as original, fits.open(result) as restored:
            np.testing.assert_equal(restored[0].data, original[0].data)
            self.assertNotIn("BSCALE", restored[0].header)
            self.assertNotIn("BLANK", restored[0].header)
        compressed = self.root / "compressed.fits"
        data = np.arange(60, dtype=np.int32).reshape(3, 4, 5)
        fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(data)]).writeto(compressed)
        _, result = self.roundtrip(compressed, "compressed")
        with fits.open(result) as restored:
            np.testing.assert_array_equal(restored[1].data, data)

    def test_generic_hdf5_requires_explicit_selection_when_ambiguous(self):
        source = self.root / "ambiguous.h5"
        with h5py.File(source, "w") as handle:
            handle["science"] = np.arange(24, dtype=np.float32).reshape(2, 3, 4)
            handle["other"] = np.ones((2, 2), dtype=np.uint8)
            handle["science"].attrs["CTYPE1"] = "RA---TAN"
        result = self.root / "selected.fits"
        with self.assertRaisesRegex(CubeConversionError, "choose the dataset"):
            convert_cube(source, result, source_format="hdf5", target_format="fits")
        self.assertFalse(result.exists())
        convert_cube(source, result, source_format="hdf5", target_format="fits", hdf5_dataset="/science")
        with fits.open(result) as restored:
            self.assertEqual(restored[0].shape, (2, 3, 4))
            self.assertEqual(restored[0].header["CTYPE1"], "RA---TAN")

    def test_selecting_preserved_hdu_or_data_alias_retains_its_header(self):
        source = self.root / "selected-source.fits"
        image = fits.ImageHDU(np.ones((2, 3, 4), dtype=np.float32))
        image.header["CRVAL1"] = 123.45
        image.header.add_history("preserved")
        fits.HDUList([fits.PrimaryHDU(), image]).writeto(source)
        intermediate = self.root / "preserved.h5"
        convert_cube(source, intermediate, source_format="fits", target_format="hdf5")
        for index, selection in enumerate(("/data", "/hdus/0001/data")):
            destination = self.root / f"selected-{index}.fits"
            convert_cube(intermediate, destination, source_format="hdf5", target_format="fits", hdf5_dataset=selection)
            with fits.open(destination) as hdus:
                self.assertEqual(len(hdus), 1)
                self.assertEqual(hdus[0].header["CRVAL1"], 123.45)
                self.assertEqual(list(hdus[0].header["HISTORY"]), ["preserved"])

    def test_generic_ancestor_metadata_survives_and_conflicts_fail(self):
        source = self.root / "metadata.h5"
        with h5py.File(source, "w") as handle:
            handle.attrs["observer"] = "Example"
            handle.attrs["CRVAL1"] = 15.5
            group = handle.create_group("cube")
            group.attrs["CTYPE1"] = "RA---TAN"
            group["data"] = np.ones((2, 3, 4), dtype=np.float32)
            handle["alias"] = group["data"]
        result = self.root / "metadata.fits"
        convert_cube(source, result, source_format="hdf5", target_format="fits", hdf5_dataset="/cube/data")
        with fits.open(result) as hdus:
            self.assertEqual(hdus[0].header["CRVAL1"], 15.5)
            self.assertEqual(hdus[0].header["CTYPE1"], "RA---TAN")
            self.assertEqual(hdus[0].header["HDF5.observer"], "Example")
        with h5py.File(source, "a") as handle:
            handle["cube/data"].attrs["CRVAL1"] = 99.0
        with self.assertRaisesRegex(CubeConversionError, "conflicts"):
            convert_cube(source, self.root / "conflict.fits", source_format="hdf5", target_format="fits", hdf5_dataset="/cube/data")

    def test_tables_unsupported_metadata_and_links_fail_without_partial_output(self):
        table = self.root / "table.fits"
        fits.HDUList([fits.PrimaryHDU(), fits.BinTableHDU.from_columns([fits.Column(name="x", array=[1, 2], format="J")])]).writeto(table)
        with self.assertRaisesRegex(CubeConversionError, "table HDUs"):
            convert_cube(table, self.root / "no.h5", source_format="fits", target_format="hdf5")
        for mode in ("soft", "external", "attribute", "virtual", "storage"):
            source = self.root / (mode + ".h5")
            with h5py.File(source, "w") as handle:
                if mode == "soft":
                    handle["data"] = h5py.SoftLink("/missing")
                elif mode == "external":
                    handle["data"] = h5py.ExternalLink("outside.h5", "/data")
                elif mode == "virtual":
                    layout = h5py.VirtualLayout(shape=(2, 2), dtype="float32")
                    layout[:] = h5py.VirtualSource("outside.h5", "data", shape=(2, 2))
                    handle.create_virtual_dataset("data", layout)
                elif mode == "storage":
                    handle.create_dataset("data", shape=(2, 2), dtype="float32", external=[("outside.raw", 0, h5py.h5f.UNLIMITED)])
                else:
                    data = handle.create_dataset("data", data=np.ones((2, 2)))
                    data.attrs["unsupported"] = [1, 2]
            with self.subTest(mode=mode), self.assertRaises(CubeConversionError):
                convert_cube(source, self.root / (mode + ".fits"), source_format="hdf5", target_format="fits")
        self.assertFalse(list(self.root.glob(".*.tmp")))

    def test_cancel_and_no_overwrite_and_small_tiles(self):
        source = self.root / "data.fits"
        data = np.arange(1000, dtype=np.float64).reshape(10, 10, 10)
        fits.PrimaryHDU(data).writeto(source)
        destination = self.root / "data.h5"
        calls = 0
        def cancelled():
            nonlocal calls
            calls += 1
            return calls > 4
        with patch("trail.cube_formats.BLOCK_BYTES", 32), self.assertRaisesRegex(CubeConversionError, "cancelled"):
            convert_cube(source, destination, source_format="fits", target_format="hdf5", cancelled=cancelled)
        self.assertFalse(destination.exists())
        self.assertFalse(list(self.root.glob(".*.tmp")))
        with patch("trail.cube_formats.BLOCK_BYTES", 32):
            convert_cube(source, destination, source_format="fits", target_format="hdf5")
        original = destination.read_bytes()
        with self.assertRaisesRegex(CubeConversionError, "new file"):
            convert_cube(source, destination, source_format="fits", target_format="hdf5")
        self.assertEqual(destination.read_bytes(), original)
        with h5py.File(destination) as handle:
            np.testing.assert_array_equal(handle["data"][:], data)


class FilePolicyTests(unittest.TestCase):
    def test_mime_declarations_and_modes_are_sufficient_without_reading_files(self):
        source, target = port(), port("application/x-hdf5")
        offer = conversion_offer(source, target)
        self.assertEqual(offer["descriptor"], {"kind": "file-format", "version": 1, "execution": "per-slice"})
        for descriptor in (offer["descriptor"], {"kind": "file-format", "version": 1}, {**offer["descriptor"], "execution": "inline"}):
            self.assertTrue(connection_diagnostics(source, target, {"conversion": descriptor})["compatible"])
        for bad in ({**offer["descriptor"], "execution": "all"}, {**offer["descriptor"], "hdf5Dataset": "/data"},
                    {**offer["descriptor"], "execution": {}}, {**offer["descriptor"], "execution": []},
                    {**offer["descriptor"], "path": "/private"}, {**offer["descriptor"], "version": True}):
            self.assertFalse(connection_diagnostics(source, target, {"conversion": bad})["compatible"])
        for selection in ("/data", "/cube/slice"):
            self.assertTrue(connection_diagnostics(target, source, {"conversion": {**offer["descriptor"], "hdf5Dataset": selection}})["compatible"])
        for selection in ("", "/", "data", "/../data", "/a//b", "/a\\b"):
            self.assertFalse(connection_diagnostics(target, source, {"conversion": {**offer["descriptor"], "hdf5Dataset": selection}})["compatible"])

    def test_other_contract_constraints_are_never_bypassed(self):
        source, target = port(), port("application/x-hdf5")
        for left, right in (({**source, "semanticType": "catalogue"}, target), ({**source, "units": "Jy"}, {**target, "units": "m"}),
                            ({**source, "nullable": True}, target), ({**source, "cardinality": "many"}, target)):
            self.assertFalse(conversion_offer(left, right)["available"])
        source["nestedSchema"] = {"type": "string", "x-trail": {"type": "file", "mediaType": "application/fits"}}
        target["nestedSchema"] = {"type": "string", "x-trail": {"type": "file", "mediaType": "application/x-hdf5"}}
        self.assertTrue(conversion_offer(source, target)["available"])
        self.assertEqual(source["nestedSchema"]["x-trail"]["mediaType"], "application/fits")

    def test_per_slice_adds_a_real_generated_task_and_inline_does_not(self):
        source, target = port(), port("application/x-hdf5")
        request = pipeline(source, target, conversion_offer(source, target)["descriptor"])
        compiled = compile_graph(request, {"test.producer", "test.consumer"})
        self.assertEqual(len(compiled["manifest"]["tasks"]), 2)
        self.assertEqual(len(json.loads(compiled["pipelineYaml"])["tasks"]), 3)
        converter = compiled["conversionTasks"][0]
        self.assertIn("dispatch_conversion", compiled["source"])
        self.assertEqual(compiled["manifest"]["tasks"][1]["inputs"][0]["dataset"], converter["output"]["dataset"])
        self.assertIn("producer_result", compiled["source"])
        self.assertEqual(compiled, compile_graph(request, {"test.producer", "test.consumer"}))
        # Saving the normalized graph must not duplicate generated steps.
        saved = compile_graph({"schemaVersion": 1, "pipeline": compiled["manifest"]}, {"test.producer", "test.consumer"})
        self.assertEqual(compiled, saved)
        request["pipeline"]["connections"][0]["conversion"]["execution"] = "inline"
        inline = compile_graph(request, {"test.producer", "test.consumer"})
        self.assertEqual(len(json.loads(inline["pipelineYaml"])["tasks"]), 2)
        self.assertEqual(inline["conversionTasks"], [])

    def test_scalar_casts_can_be_separate_tasks_without_changing_legacy_default(self):
        source, target = variable({"name": "a", "type": "string"}, "source"), variable({"name": "b", "type": "integer"}, "target")
        descriptor = conversion_offer(source, target)["descriptor"]
        self.assertEqual(conversion_execution(descriptor), "inline")
        separate = {**descriptor, "execution": "per-slice"}
        compiled = compile_graph(pipeline(source, target, separate), {"test.producer", "test.consumer"})
        converter = compiled["conversionTasks"][0]
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"TRAIL_SLICE_DIR": temporary}):
            binding = {"port": converter["output"], "connection": "sourceValue", "path": [], "source": "producer.result",
                       "projection": source, "conversion": separate, "conversionId": converter["id"]}
            result = dispatch_conversion({"taskId": converter["id"]}, wrap_value("42"), binding)
            self.assertEqual(result, 42)
            state = json.loads((Path(temporary) / (converter["id"] + ".state.json")).read_text())
            self.assertEqual(state["status"], "completed")
            with self.assertRaises(ValidationError):
                dispatch_conversion({"taskId": converter["id"]}, wrap_value("invalid"), binding)
            state = json.loads((Path(temporary) / (converter["id"] + ".state.json")).read_text())
            self.assertEqual(state["status"], "failed")

    def test_local_conversion_confines_files_and_preserves_descriptor_shape(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as outside:
            directory = Path(temporary)
            source_file = directory / "input.fits"
            fits.PrimaryHDU(np.arange(24, dtype=np.float32).reshape(2, 3, 4)).writeto(source_file)
            source, target = port(), port("application/x-hdf5")
            descriptor = conversion_offer(source, target)["descriptor"]
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": temporary, "TRAIL_FILE_ROOTS": "[]"}), patch("trail.registry.enabled_integrations", return_value=()):
                value = {"path": str(source_file), "name": "input.fits", "id": "old", "mime_type": "application/fits", "custom": {"keep": True}}
                converted = convert_value(value, source, target, descriptor, context={"conversionId": "oneCube"})
                self.assertEqual(set(converted), set(value))
                self.assertEqual(converted["custom"], value["custom"])
                self.assertNotEqual(converted["id"], "old")
                self.assertEqual(converted["mime_type"], "application/x-hdf5")
                self.assertTrue(Path(converted["path"]).is_relative_to(directory / "conversions"))
                unauthorized = Path(outside) / "private.fits"
                fits.PrimaryHDU(np.ones((2, 2))).writeto(unauthorized)
                with self.assertRaisesRegex(ValidationError, "outside"):
                    convert_value(str(unauthorized), source, target, descriptor)
                with self.assertRaises(ValidationError):
                    convert_value("../private.fits", source, target, descriptor)


if __name__ == "__main__":
    unittest.main()
