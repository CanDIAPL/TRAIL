"""Publication inference keeps supported science metadata and explicit review gaps."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trail.autofill import AutofillService
from trail.autofill_diagnostics import SuggestionValidationError
from trail.autofill_documents import PublicDocumentReader
from trail.autofill_publication import publication_context, validate_publication
from trail.autofill_sources import AutofillError, SourceRevision
from test_autofill_publication import catalogue, claim, model_result, request
from test_autofill_publication_claims import Source, interface_fixture
from test_autofill_recovery import SequenceProvider


def fits_schema():
    return {"schemaVersion": 1, "format": "fits", "hdus": [
        {"selector": {"name": "SCI"}, "kind": "image", "required": True,
         "data": {"dtype": "float64", "shape": [None, None], "units": "adu"},
         "header": {"type": "object", "properties": {"BUNIT": {"type": "string", "const": "adu"},
                    "BSCALE": {"type": "number", "units": "1", "const": 1}},
                    "required": ["BUNIT"]}},
    ]}


class HeadlessClaimTests(unittest.TestCase):
    def test_capability_is_a_cited_boolean_independent_of_execution(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        for capability in (True, False):
            raw = model_result()
            raw["publication"]["headless"] = claim(capability)
            value, evidence, _, missing, _ = validate_publication(raw, source, catalogue())
            self.assertIs(value["headless"], capability)
            self.assertIn("headless", {row["field"] for row in evidence})
            self.assertNotIn("headless", missing)
            self.assertNotIn("execution", value)
        raw = model_result()
        value, _, _, missing, _ = validate_publication(raw, source, catalogue())
        self.assertNotIn("headless", value)
        self.assertIn("headless", missing)
        raw["publication"]["headless"] = claim("true")
        value, _, warnings, missing, _ = validate_publication(raw, source, catalogue())
        self.assertNotIn("headless", value)
        self.assertIn("headless", missing)
        self.assertTrue(any("headless" in item for item in warnings))

    def test_both_positive_and_negative_capability_claims_require_evidence(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        for capability in (True, False):
            raw = model_result()
            raw["publication"]["headless"] = claim(capability, cited=False)
            with self.subTest(capability=capability), self.assertRaises(SuggestionValidationError) as error:
                validate_publication(raw, source, catalogue())
            self.assertEqual(error.exception.diagnostic["category"], "publication_evidence_required")
            self.assertEqual(error.exception.diagnostic["location"], "publication.headless.evidence")

    def test_provider_context_exposes_units_and_separate_nested_binary_contracts(self):
        context = publication_context(catalogue())
        self.assertEqual(context["numericUnits"]["dimensionless"], "1")
        self.assertIn("never object properties", context["numericUnits"]["inheritance"])
        self.assertEqual(context["fileSchema"]["nestedLocations"], ["fileSchema", "x-trail.fileSchema"])
        self.assertEqual(context["fileSchema"]["limits"], {"bytes": 32768, "members": 64, "axes": 32})
        self.assertIn("headless", context["fields"])
        self.assertTrue(context["headless"]["evidenceRequired"])


class ScientificPublicationDraftTests(unittest.IsolatedAsyncioTestCase):
    def service(self, directory, provider):
        return AutofillService(Path(directory), provider, source_reader=Source(),
            document_reader=PublicDocumentReader(fetch=lambda *args: self.fail("No network")))

    async def test_unknown_units_are_warnings_and_never_erase_valid_draft_or_invent_one(self):
        raw = model_result()
        raw["publication"]["headless"] = claim(True)
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, provider)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(provider.calls, 1)
                self.assertEqual(result["suggestion"]["name"], "Actual package")
                self.assertIs(result["suggestion"]["headless"], True)
                self.assertEqual(len(result["suggestion"]["inputs"]), 1)
                self.assertNotIn("units", result["suggestion"]["inputs"][0])
                self.assertNotIn("units", result["suggestion"]["outputs"][0])
                self.assertTrue(any("units" in message.lower() for message in result["warnings"]))
            finally:
                await service.close()

    async def test_explicit_units_and_structured_fits_output_survive_without_invented_values(self):
        raw = model_result()
        raw["publication"]["headless"] = claim(True)
        raw["inputs"][0]["units"] = "1"
        raw["outputs"] = [{"name": "image", "type": "file", "cardinality": "one", "required": True,
                           "mediaType": "application/fits", "fileSchema": fits_schema()}]
        raw["evidence"][1]["name"] = "image"
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, provider)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(provider.calls, 1)
                self.assertEqual(result["suggestion"]["inputs"][0]["units"], "1")
                self.assertEqual(result["suggestion"]["outputs"][0]["fileSchema"], fits_schema())
                self.assertFalse(any(message.startswith("Review inputs") or message.startswith("Review outputs")
                                     for message in result["warnings"]))
            finally:
                await service.close()

    async def test_unknown_binary_structure_remains_missing_with_a_review_warning(self):
        raw = model_result()
        raw["publication"]["headless"] = claim(True)
        raw["inputs"][0]["units"] = "deg"
        raw["outputs"] = [{"name": "image", "type": "file", "cardinality": "one", "required": True,
                           "mediaType": "application/fits"}]
        raw["evidence"][1]["name"] = "image"
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, provider)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(provider.calls, 1)
                self.assertEqual(result["suggestion"]["name"], "Actual package")
                self.assertNotIn("fileSchema", result["suggestion"]["outputs"][0])
                self.assertTrue(any("file" in message.lower() for message in result["warnings"]))
            finally:
                await service.close()

    async def test_nested_referenced_file_contract_survives_configuration_projection(self):
        raw = interface_fixture("observations", "components")
        raw["publication"]["headless"] = claim(True)
        image = raw["inputs"][0]["nestedSchema"]["properties"]["observations"]["items"]["properties"]["image"]
        image["x-trail"] = {"type": "file", "mediaType": "application/fits", "fileSchema": fits_schema()}
        original = copy.deepcopy(image)
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, provider)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(provider.calls, 1)
                projected = result["suggestion"]["inputs"][0]["nestedSchema"]["items"]["properties"]["image"]
                self.assertEqual(projected, original)
                self.assertEqual(projected["x-trail"]["fileSchema"], fits_schema())
            finally:
                await service.close()

    async def test_nonheadless_claim_does_not_trigger_headless_completeness_gate(self):
        raw = model_result()
        raw["publication"]["headless"] = claim(False)
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory, patch("trail.scientific_contracts.headless_interface_issues", side_effect=AssertionError("Not a headless submission")):
            service = self.service(directory, provider)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertIs(result["suggestion"]["headless"], False)
                self.assertEqual(result["suggestion"]["name"], "Actual package")
                self.assertEqual(provider.calls, 1)
            finally:
                await service.close()

    async def test_malformed_supplied_file_schema_stays_invalid_after_one_correction(self):
        raw = model_result()
        raw["publication"]["headless"] = claim(True)
        raw["outputs"] = [{"name": "image", "type": "file", "cardinality": "one", "required": True,
                           "mediaType": "application/fits", "fileSchema": {"schemaVersion": 1, "format": "fits", "hdus": "not-a-list"}}]
        raw["evidence"][1]["name"] = "image"
        provider = SequenceProvider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, provider)
            try:
                with self.assertRaises(AutofillError) as caught:
                    await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(caught.exception.code, "suggestion_invalid")
                self.assertEqual(provider.calls, 2)
                with service.cache.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 0)
            finally:
                await service.close()


if __name__ == "__main__":
    unittest.main()
