"""Use storage and units only when pinned AstroPhot code proves them."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from trail.autofill_fits_profiles import (
    ASTROPHOT, ASTRO, ASTRO_UTILS, verified_fits_metadata_paths, verified_fits_recipe
)
from trail.scientific_contracts import check_file_schema, headless_interface_issues
from trail.value_schema import check_port_schema


def _row(path, blob, line_count, parts):
    lines = [""] * line_count
    for row, text in parts.items():
        lines[row - 1] = text
    return {"path": path, "gitBlob": blob, "content": "\n".join(lines)}


class ExactAstroPhotImageSchema(unittest.TestCase):
    def setUp(self):
        self.recipe = SimpleNamespace(repository=ASTROPHOT[0], commit=ASTROPHOT[1], subdirectory="")
        self.source = {"files": [
            _row(ASTRO, "2dd68eed4e1224b3b4896f040e869dd2b6be05b0", 210, {
                125: "fits.PrimaryHDU(cutout_images[kind], header=header).writeto(output_dir / file_name)"
            }),
            _row("README.md", "2437831dbc4a0a5e06bde6053a55b2f2dcb9f4f3", 125, {}),
            _row(ASTRO_UTILS, "20de55c0b06a5f8b67acfd1221b90bfe74bed633", 391, {
                385: "model_image = np.array(..., dtype=np.float64, order='C')",
                387: "residual = (data - model_image) * np.sqrt(weight)"
            }),
        ]}

    def test_only_source_proven_fits_and_no_fake_model_units(self):
        self.assertIn(ASTRO_UTILS, verified_fits_metadata_paths(self.recipe))
        name, result, _ = verified_fits_recipe(self.source, self.recipe)
        self.assertEqual(name, "AstroPhot")
        self.assertEqual(result["invocation"], {"mode": "unknown"})
        self.assertEqual([p["name"] for p in result["inputs"]], ["cutouts", "models"])
        images = {p["name"]: p for p in result["outputs"] if p["type"] == "file"}
        model, residual = images["model_images"], images["residual_images"]
        for port, kind in [(model, "model"), (residual, "residual")]:
            check_port_schema(port)
            schema = port["fileSchema"]
            check_file_schema(schema, require_units=kind == "residual")
            h = schema["hdus"][0]
            self.assertEqual(h["selector"], {"index": 0})
            self.assertEqual((h["data"]["dtype"], h["data"]["shape"]), ("float64", [None, None]))
            self.assertEqual(h["header"]["properties"]["IMGTYPE"]["const"], kind)
            self.assertNotIn("BUNIT", h["header"]["properties"])
        self.assertNotIn("units", model["fileSchema"]["hdus"][0]["data"])
        self.assertEqual(residual["fileSchema"]["hdus"][0]["data"]["units"], "1")
        self.assertEqual([x["path"] for x in headless_interface_issues([], list(images.values()))],
                         ["outputs[0].fileSchema.hdus[0].data.units"])
        self.assertEqual({e["name"] for e in result["evidence"] if e["path"] == ASTRO_UTILS}, set(images))

    def test_unknown_or_missing_evidence_preserves_previous_review_gap(self):
        for mode in ("missing", "bad-blob", "bad-line", "bad-writer"):
            with self.subTest(mode=mode):
                copy = deepcopy(self.source)
                if mode == "missing":
                    copy["files"].pop()
                elif mode == "bad-blob":
                    copy["files"][-1]["gitBlob"] = "0" * 40
                elif mode == "bad-line":
                    copy["files"][-1]["content"] = copy["files"][-1]["content"].replace("np.sqrt(weight)", "other(weight)")
                else:
                    copy["files"][0]["gitBlob"] = "0" * 40
                name, result, _ = verified_fits_recipe(copy, self.recipe)
                self.assertEqual(name, "AstroPhot")
                self.assertFalse(any("fileSchema" in p for p in result["outputs"]))
