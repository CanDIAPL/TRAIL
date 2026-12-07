"""Regression coverage for cited publication claims and semantic configuration data.

Only deterministic model/source fixtures are used; these tests perform no model,
GitHub, documentation-network, publication, or execution calls.
"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trail.autofill import AutofillService, validate_suggestion
from trail.autofill_documents import PublicDocumentReader
from trail.autofill_interface import publication_interface
from trail.autofill_publication import PUBLICATION_PROMPT_VERSION, publication_context, validate_publication
from trail.autofill_sources import AutofillError, SourceRevision
from trail.metadata import ValidationError
from test_autofill import ProviderFixture, SourceFixture
from test_autofill_publication import catalogue, claim, model_result, request


class Source(SourceFixture):
    def read(self, revision, authorization=None, publication=False):
        return super().read(revision, authorization)


class Provider(ProviderFixture):
    def __init__(self, value):
        super().__init__()
        self.value = value
    async def suggest(self, context):
        self.calls += 1
        self.context = context
        return copy.deepcopy(self.value)


def interface_fixture(first="cutouts", second="models"):
    """The config-envelope shape observed in the UI failure, with arbitrary names too."""
    raw = model_result()
    schema = {"type": "object", "required": [first, second], "additionalProperties": False,
              "properties": {
                  first: {"type": "array", "items": {"type": "object", "required": ["name", "image"],
                      "properties": {"name": {"type": "string"},
                                     "image": {"type": "object", "required": ["path"],
                                         "properties": {"path": {"type": "string"},
                                                        "hdu": {"type": ["integer", "string"]}}}}}},
                  second: {"type": "array", "items": {"type": "object", "required": ["name", "type"],
                      "properties": {"name": {"type": "string"}, "type": {"type": "string"},
                                     "params": {"type": "object"}}}},
              }}
    raw["inputs"] = [
        {"name": "config_file", "type": "object", "cardinality": "one", "required": True,
         "mediaType": "application/json", "description": "Documented JSON passed through --config.",
         "nestedSchema": schema},
        {"name": "output_dir", "type": "directory", "cardinality": "one", "required": True,
         "description": "Output location."},
    ]
    raw["outputs"] = [
        {"name": "results", "type": "object", "cardinality": "one", "required": True,
         "description": "Documented result object.", "nestedSchema": {"type": "object"}},
        {"name": "model_images", "type": "file", "cardinality": "many", "required": True,
         "description": "One model FITS image per observation.", "mediaType": "application/fits"},
        {"name": "residual_images", "type": "file", "cardinality": "many", "required": True,
         "description": "One residual FITS image per observation.", "mediaType": "application/fits"},
    ]
    raw["evidence"] = [
        {"direction": direction[:-1], "name": port["name"], "path": "main.py",
         "lineStart": 1, "lineEnd": 1, "confidence": "high"}
        for direction in ("inputs", "outputs") for port in raw[direction]
    ]
    raw["dataInterface"] = {"kind": "json-configuration", "configurationPort": "config_file",
                            "transportInputs": ["output_dir"]}
    return raw


def project(raw):
    source = Source().read(SourceRevision("owner/repo", "a" * 40))
    ports = validate_suggestion({key: raw[key] for key in ("inputs", "outputs", "invocation", "evidence", "warnings")}, source)
    return publication_interface(ports, raw["dataInterface"])


class CoupledClaimTests(unittest.TestCase):
    def test_each_claim_needs_its_own_citation_even_when_same_source_supports_names(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        raw = model_result()
        raw["publication"]["fullName"] = claim("Actual package", cited=False)
        with self.assertRaisesRegex(ValidationError, "require inspected-source evidence"):
            validate_publication(raw, source, catalogue())
        raw["publication"]["fullName"] = claim("Actual package")
        raw["publication"]["shortName"] = claim("Actual package")
        value, citations, _, _, _ = validate_publication(raw, source, catalogue())
        self.assertEqual(value["fullName"], value["name"])
        self.assertTrue({"name", "fullName", "shortName", "summary"} <= {row["field"] for row in citations})

    def test_old_parallel_plain_claims_cannot_become_successful_empty_metadata(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        raw = model_result()
        raw["publication"] = {"name": "Actual package", "summary": "Fits images.", "logoIcon": "stars"}
        raw["publicationEvidence"] = [{"field": "name", "path": "main.py", "lineStart": 1,
                                      "lineEnd": 1, "confidence": "high"}]
        with self.assertRaises(ValidationError):
            validate_publication(raw, source, catalogue())

    def test_credit_values_and_urls_are_bounded_without_account_or_role_fields(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        raw = model_result()
        raw["publication"]["authors"] = claim([{"name": "Documented Author",
            "url": "https://example.org/author", "affiliations": ["Documented Institute"]}])
        raw["publication"]["affiliations"] = claim([{"name": "Documented Institute",
            "url": "https://example.org/institute"}])
        value, evidence, _, _, _ = validate_publication(raw, source, catalogue())
        self.assertEqual(value["authors"][0]["name"], "Documented Author")
        self.assertTrue({"authors", "affiliations"} <= {row["field"] for row in evidence})
        for bad in ([{"name": "Author", "role": "maintainer"}], [{"name": "Author", "profileId": "123"}],
                    [{"name": "Author", "url": "https://127.0.0.1/private"}], [{"name": "x" * 161}],
                    [{"name": "Author"}] * 21):
            raw["publication"]["authors"] = claim(bad)
            with self.subTest(bad=bad):
                value, _, warnings, _, _ = validate_publication(raw, source, catalogue())
                self.assertNotIn("authors", value)
                self.assertTrue(any("Review authors:" in row for row in warnings))

    def test_context_explains_actual_claim_shape_and_asthetics_only_exception(self):
        context = publication_context(catalogue())
        self.assertEqual(context["claimFormat"]["required"], ["value", "evidence"])
        self.assertEqual(context["factualClaimEvidenceMinimum"], 1)
        self.assertEqual(context["aestheticFieldsWithoutEvidence"], ["logoIcon", "bannerId"])
        self.assertIn("authors", context["fields"])
        self.assertNotIn("people", context["fields"])


class ConfigurationInterfaceTests(unittest.TestCase):
    def test_configuration_fields_become_typed_data_without_transport_or_coercion(self):
        for first, second in (("cutouts", "models"), ("observations", "components")):
            with self.subTest(names=(first, second)):
                raw = interface_fixture(first, second)
                original = copy.deepcopy(raw)
                result = project(raw)
                self.assertEqual(raw, original)
                self.assertEqual([p["name"] for p in result["inputs"]], [first, second])
                self.assertEqual([p["type"] for p in result["inputs"]], ["array", "array"])
                self.assertTrue(all(p["cardinality"] == "one" and p["required"] for p in result["inputs"]))
                for port in result["inputs"]:
                    self.assertEqual(port["nestedSchema"], raw["inputs"][0]["nestedSchema"]["properties"][port["name"]])
                self.assertEqual([p["name"] for p in result["outputs"]], ["results", "model_images", "residual_images"])
                self.assertEqual(result["outputs"][1]["cardinality"], "many")
                self.assertEqual({r["name"] for r in result["evidence"]},
                                 {first, second, "results", "model_images", "residual_images"})
                self.assertTrue(all(r["path"] == "main.py" and r["lineStart"] == 1 and r["lineEnd"] == 1
                                    for r in result["evidence"]))
                self.assertEqual(result["invocation"], {"mode": "json"})
                self.assertIn("executable bindings still require manual review", " ".join(result["warnings"]))

    def test_scalar_defaults_nullable_and_independent_inputs_are_preserved(self):
        raw = interface_fixture()
        schema = raw["inputs"][0]["nestedSchema"]
        schema["properties"]["iterations"] = {"type": "integer", "minimum": 1, "default": 12}
        schema["properties"]["optional_scale"] = {"type": ["number", "null"], "default": None}
        extra = {"name": "seed", "type": "integer", "required": False, "cardinality": "one", "description": "Independent seed."}
        raw["inputs"].append(extra)
        raw["evidence"].append({"direction": "input", "name": "seed", "path": "main.py",
                                "lineStart": 1, "lineEnd": 1, "confidence": "high"})
        result = project(raw)
        ports = {p["name"]: p for p in result["inputs"]}
        self.assertEqual(ports["iterations"]["defaultValue"], 12)
        self.assertFalse(ports["iterations"]["required"])
        self.assertTrue(ports["optional_scale"]["nullable"])
        self.assertIsNone(ports["optional_scale"]["defaultValue"])
        self.assertEqual(ports["seed"]["description"], extra["description"])

    def test_rejects_cross_field_constraints_and_nonphysical_unions(self):
        for change in ({"oneOf": [{"required": ["cutouts"]}, {"required": ["models"]}]},
                       {"minProperties": 1}, {"dependentRequired": {"cutouts": ["models"]}}):
            raw = interface_fixture()
            raw["inputs"][0]["nestedSchema"].update(change)
            with self.subTest(change=change), self.assertRaises(ValidationError):
                project(raw)
        raw = interface_fixture()
        raw["inputs"][0]["nestedSchema"]["properties"]["choice"] = {"type": ["string", "integer"]}
        with self.assertRaises(ValidationError):
            project(raw)

    def test_rejects_parent_only_constraints_and_moved_reference_scopes(self):
        changes = [
            {"enum": [{"cutouts": [], "models": []}]},
            {"const": {"cutouts": [], "models": []}},
            {"patternProperties": {"^extra": {"type": "integer"}}},
            {"propertyNames": {"pattern": "^[a-z]+$"}},
            {"dependencies": {"cutouts": ["models"]}},
            {"$dynamicRef": "#root"},
            {"$defs": {"bound": {"type": "integer"}}},
            {"additionalProperties": {"type": "integer"}},
            {"default": {"cutouts": [], "models": []}},
        ]
        for change in changes:
            raw = interface_fixture()
            raw["inputs"][0]["nestedSchema"].update(change)
            with self.subTest(change=change), self.assertRaises(ValidationError):
                project(raw)
        for scoped in ("$ref", "$dynamicRef", "$recursiveRef", "$id", "$anchor"):
            raw = interface_fixture()
            raw["inputs"][0]["nestedSchema"]["properties"]["models"]["items"]["properties"]["name"][scoped] = "#/properties/cutouts"
            with self.subTest(scoped=scoped), self.assertRaises(ValidationError):
                project(raw)
        for change in ({"nullable": True}, {"defaultValue": {"cutouts": [], "models": []}}):
            raw = interface_fixture()
            raw["inputs"][0].update(change)
            with self.subTest(container=change), self.assertRaises(ValidationError):
                project(raw)

    def test_rejects_missing_citations_unsafe_selection_and_collisions(self):
        for mutation in ("uncited_output", "uncited_config", "missing_config", "unknown_transport",
                         "self_transport", "duplicate_transport", "output_collision", "reserved_name"):
            raw = interface_fixture()
            if mutation == "uncited_output":
                raw["evidence"] = [r for r in raw["evidence"] if r["name"] != "results"]
            elif mutation == "uncited_config":
                raw["evidence"] = [r for r in raw["evidence"] if r["name"] != "config_file"]
            elif mutation == "missing_config":
                raw["dataInterface"]["configurationPort"] = "missing"
            elif mutation == "unknown_transport":
                raw["dataInterface"]["transportInputs"] = ["not_an_input"]
            elif mutation == "self_transport":
                raw["dataInterface"]["transportInputs"] = ["config_file"]
            elif mutation == "duplicate_transport":
                raw["dataInterface"]["transportInputs"] = ["output_dir", "output_dir"]
            else:
                name = "results" if mutation == "output_collision" else "config"
                raw["inputs"][0]["nestedSchema"]["properties"][name] = {"type": "string"}
            with self.subTest(mutation=mutation), self.assertRaises(ValidationError):
                project(raw)

    def test_direct_cited_ports_remain_and_unknown_interface_must_be_empty(self):
        raw = model_result()
        result = project(raw)
        self.assertEqual([p["name"] for p in result["inputs"]], ["value"])
        raw["dataInterface"] = {"kind": "unknown"}
        with self.assertRaises(ValidationError):
            project(raw)
        raw.update(inputs=[], outputs=[], evidence=[])
        self.assertEqual(project(raw)["inputs"], [])


class PublicationContractServiceTests(unittest.IsolatedAsyncioTestCase):
    def service(self, directory, value):
        provider = Provider(value)
        service = AutofillService(Path(directory), provider, source_reader=Source(),
            document_reader=PublicDocumentReader(fetch=lambda *args: self.fail("No linked docs in fixture")))
        return service, provider

    async def test_old_malformed_response_is_an_error_and_is_never_cached(self):
        raw = model_result()
        raw["publication"] = {"name": "Actual package", "summary": "Fits images."}
        raw["publicationEvidence"] = []
        raw.pop("dataInterface")
        with tempfile.TemporaryDirectory() as directory:
            service, provider = self.service(directory, raw)
            try:
                for _ in range(2):
                    with self.assertRaises(AutofillError) as caught:
                        await service.analyze("owner", request(), "owner/repo")
                    self.assertEqual(caught.exception.code, "suggestion_invalid")
                self.assertEqual(provider.calls, 2)
                with service.cache.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 0)
            finally:
                await service.close()

    async def test_truthful_partial_without_identity_is_returned_but_never_cached(self):
        raw = model_result()
        raw["publication"] = {"logoIcon": claim("stars", cited=False), "bannerId": claim("tool-astrophot", cited=False)}
        with tempfile.TemporaryDirectory() as directory:
            service, provider = self.service(directory, raw)
            try:
                first = await service.analyze("owner", request(), "owner/repo")
                second = await service.analyze("owner", request(), "owner/repo")
                self.assertFalse(first["cached"])
                self.assertFalse(second["cached"])
                self.assertEqual(provider.calls, 2)
                self.assertNotIn("name", first["suggestion"])
                self.assertIn("name", first["missingFields"])
                self.assertIn("not cached", first["warnings"][0])
                with service.cache.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 0)
            finally:
                await service.close()

    async def test_versioned_cache_does_not_reuse_old_publication_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            service, provider = self.service(directory, model_result())
            try:
                with patch("trail.autofill.PUBLICATION_PROMPT_VERSION", "trail-publication-autofill-source-docs-v1"):
                    old = await service.analyze("owner", request(), "owner/repo")
                current = await service.analyze("owner", request(), "owner/repo")
                repeat = await service.analyze("owner", request(), "owner/repo")
                self.assertNotEqual(old["inferenceContract"], current["inferenceContract"])
                self.assertEqual(current["inferenceContract"], PUBLICATION_PROMPT_VERSION)
                self.assertFalse(current["cached"])
                self.assertTrue(repeat["cached"])
                self.assertEqual(provider.calls, 2)
            finally:
                await service.close()

    async def test_complete_projection_and_documented_credits_stay_review_only(self):
        raw = interface_fixture()
        raw["publication"].update({
            "fullName": claim("Actual package"), "shortName": claim("Actual"),
            "description": claim("Uses documented observations and models to fit images."),
            "language": claim("Python"), "license": claim("MIT"), "category": claim("analysis"),
            "documentationUrl": claim("https://docs.example.org/tool"),
            "runtime": claim({"mode": "batch"}), "tags": claim(["images"]),
            "useCases": claim(["Fit observations"]),
            "authors": claim([{"name": "Documented Author", "affiliations": ["Institute"]}]),
            "affiliations": claim([{"name": "Institute", "url": "https://example.org/institute"}]),
        })
        with tempfile.TemporaryDirectory() as directory:
            service, _ = self.service(directory, raw)
            try:
                result = await service.analyze("owner", request(), "owner/repo")
                self.assertEqual(result["suggestion"]["name"], "Actual package")
                self.assertEqual([p["name"] for p in result["suggestion"]["inputs"]], ["cutouts", "models"])
                self.assertEqual(result["creditSuggestions"]["authors"][0]["name"], "Documented Author")
                for field in ("authors", "affiliations", "people", "execution", "roles", "version"):
                    self.assertNotIn(field, result["suggestion"])
                self.assertIn("version", result["missingFields"])
                fields = {row.get("field") for row in result["evidence"]}
                self.assertTrue({"name", "fullName", "summary", "authors", "affiliations"} <= fields)
            finally:
                await service.close()


if __name__ == "__main__":
    unittest.main()
