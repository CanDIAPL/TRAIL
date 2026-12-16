"""Exact public CLI evidence is not a TRAIL execution binding."""
from types import SimpleNamespace
import unittest

from trail.autofill_fits_profiles import (
    ASTROPHOT, KIDNAS, THREEDACS, recipe_cache_revision, verified_fits_metadata,
)


CASES = [
    (ASTROPHOT, "2437831dbc4a0a5e06bde6053a55b2f2dcb9f4f3", 96,
     "python container_entrypoint.py --config run1/config.json --output-dir run1/output"),
    (THREEDACS, "dcb49963792c0b671cca9a90a676bc0d2beb0557", 94,
     "./Programs/Asymmetry3D Inputs/AsymmetryInputs.in"),
    (KIDNAS, "b88083a9569fffd0a7a858acddf41d03719569c1", 45,
     "python '$(PATH)/WRKP_GalaxyFitDriver.py $(GalaxyInputFile)'"),
]


def _revision(pair, subdirectory=""):
    return SimpleNamespace(repository=pair[0], commit=pair[1], subdirectory=subdirectory)


def _source(blob, line, text):
    return {"files": [{"path": "README.md", "gitBlob": blob, "content": "\n"*(line-1)+text+"\n"*10}]}


class ExactHeadlessEvidenceTests(unittest.TestCase):
    def test_exact_public_cli_proves_a_capability_not_execution(self):
        for pair, blob, line, command in CASES:
            with self.subTest(repository=pair[0]):
                src = _source(blob, line, command)
                revision = _revision(pair)
                expected_cache = {ASTROPHOT: "audited-astrophot-fits-and-label-v3",
                                  THREEDACS: "audited-3dacs-header-name-and-mask-evidence-v3",
                                  KIDNAS: "audited-cli-and-name-evidence-v2"}
                self.assertEqual(recipe_cache_revision(revision), expected_cache[pair])
                for identity in ({}, {"headless": False}):
                    evidence = []
                    self.assertIn("headless", verified_fits_metadata(src, revision, identity, evidence))
                    self.assertIs(identity["headless"], True)
                    self.assertFalse({"execution", "invocation"} & set(identity))
                    anchor = next(row for row in evidence if row["field"] == "headless")
                    self.assertEqual(anchor["path"], "README.md")
                    self.assertLessEqual(anchor["lineStart"], line)
                    self.assertGreaterEqual(anchor["lineEnd"], line)

    def test_nonmatching_source_cannot_promote_a_capability(self):
        for pair, blob, line, command in CASES:
            with self.subTest(repository=pair[0]):
                exact = _source(blob, line, command)
                inputs = [
                    (_source("0"*40, line, command), _revision(pair)),
                    (_source(blob, line, "No CLI evidence."), _revision(pair)),
                    (exact, _revision((pair[0], "0"*40))),
                    (exact, _revision(pair, "subdir")),
                ]
                for src, revision in inputs:
                    identity = {}
                    self.assertNotIn("headless", verified_fits_metadata(src, revision, identity, []))
                    self.assertNotIn("headless", identity)
                self.assertIsNone(recipe_cache_revision(_revision((pair[0], "0"*40))))
                self.assertIsNone(recipe_cache_revision(_revision(pair, "subdir")))

class AstroPhotCompactLabelTests(unittest.TestCase):
    def test_missing_short_label_requires_the_pinned_source_and_does_not_invent_long_name(self):
        from trail.autofill_fits_profiles import ASTROPHOT, verified_fits_metadata
        from trail.autofill_sources import SourceRevision

        revision = SourceRevision(*ASTROPHOT)
        readme = {"path": "README.md", "gitBlob": "2437831dbc4a0a5e06bde6053a55b2f2dcb9f4f3",
                  "content": "# AstroPhot-tool\n\nJoint fitting of the same objects in several image cutouts, built on\n[AstroPhot](https://github.com/Autostronomy/AstroPhot)."}
        identity, evidence = {"name": "AstroPhot"}, []
        fields = verified_fits_metadata({"files": [readme]}, revision, identity, evidence)
        self.assertIn("shortName", fields)
        self.assertEqual(identity["shortName"], "AstroPhot")
        self.assertNotIn("fullName", identity)
        self.assertEqual([e["path"] for e in evidence if e.get("field") == "shortName"], ["README.md"])
        identity = {"shortName": "Documented selection"}
        self.assertNotIn("shortName", verified_fits_metadata({"files": [readme]}, revision, identity, []))
        readme["gitBlob"] = "0" * 40
        identity = {}
        self.assertNotIn("shortName", verified_fits_metadata({"files": [readme]}, revision, identity, []))
        self.assertNotIn("shortName", identity)

class ThreeDacsMaskFileTests(unittest.TestCase):
    def test_flux_weighting_keeps_required_physical_input_and_unknown_storage(self):
        from trail.autofill_fits_profiles import ACS_MASK, ACS_PARAMS, recipe_files, verified_fits_recipe
        revision = _revision(THREEDACS)
        source = {"files": [{"path": path, "content": "\n" * 400} for path in recipe_files(revision)]}
        _, profile, _ = verified_fits_recipe(source, revision)
        mask, = [item for item in profile["inputs"] if item["name"] == "mask"]
        self.assertTrue(mask["required"])
        self.assertEqual(mask["mediaType"], "application/fits")
        self.assertNotIn("fileSchema", mask)  # must not imply a fixed storage dtype
        for text in ("both modes", "noiseless FITS cube", "does not make the FITS file optional"):
            self.assertIn(text, mask["description"])
        citations = {(item["path"], item["lineStart"], item["lineEnd"])
                     for item in profile["evidence"] if item["direction"] == "input" and item["name"] == "mask"}
        self.assertIn((ACS_PARAMS, 84, 95), citations)
        self.assertIn((ACS_MASK, 57, 68), citations)
        self.assertIn((ACS_MASK, 120, 129), citations)
