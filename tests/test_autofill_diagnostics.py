"""Finite diagnostics must identify a rejected claim without retaining source data."""
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from trail.autofill import AutofillService
from trail.autofill_diagnostics import SuggestionValidationError, safe_diagnostic, safe_error_code, safe_provider_observation
from trail.autofill_documents import PublicDocumentReader
from trail.autofill_publication import validate_publication
from trail.autofill_sources import SourceRevision
from trail.service import create_app
from test_autofill_publication import catalogue, claim, model_result, request
from test_autofill_publication_claims import Provider, Source, interface_fixture, project


class FiniteDiagnosticTests(unittest.TestCase):
    def test_untrusted_diagnostic_values_cannot_be_reflected_or_logged(self):
        for value in (None, "Bearer private-secret", [], {"stage": "private-secret"},
                      {"stage": "validation", "category": "private-secret", "location": "private/source.py"},
                      {"stage": "validation", "category": ["private-secret"], "location": {"secret": "private-secret"}},
                      {"stage": "helper", "category": "private-secret", "phase": "private-secret"}):
            result = safe_diagnostic(value)
            self.assertNotIn("private", json.dumps(result))
            self.assertIn(result["stage"], {"validation", "helper", "service"})
        self.assertEqual(safe_error_code("Bearer private-secret"), "autofill_failed")
        self.assertEqual(safe_error_code(["private-secret"]), "autofill_failed")

    def test_provider_observation_retains_only_bounded_transport_facts(self):
        raw = {
            "requestContext": {"sha256": "a" * 64, "bytes": 240, "sourceFiles": 2,
                "sourceBytes": True, "publicationContractPresent": True,
                "transformedObserved": True, "originalPromptMatched": True,
                "transformedContainsOriginal": True, "transformedBytes": 300,
                "transformedSha256": "b" * 64, "prompt": "private-source-secret"},
            "advertisedLimits": {"maxPromptTokens": 128000, "model": "private-source-secret"},
            "usage": {"inputTokens": 12, "outputTokens": -1, "finishReason": "stop",
                "content": "private-source-secret"},
            "contextUsage": {"totalTokens": 20, "limit": 1_000_000_001},
            "truncation": {"events": 0, "tokensRemoved": 0, "performedBy": "private-source-secret"},
            "reply": "private-source-secret",
        }
        observed = safe_provider_observation(raw)
        self.assertNotIn("private", json.dumps(observed))
        self.assertEqual(observed["requestContext"]["sha256"], "a" * 64)
        self.assertNotIn("sourceBytes", observed["requestContext"])
        self.assertEqual(observed["usage"], {"inputTokens": 12, "finishReason": "stop"})
        self.assertEqual(observed["contextUsage"], {"totalTokens": 20})
        self.assertEqual(observed["truncation"], {"events": 0, "tokensRemoved": 0})
        for finish in (["private-source-secret"], {"secret": True}, "private-source-secret", None):
            raw["usage"]["finishReason"] = finish
            self.assertNotIn("finishReason", safe_provider_observation(raw)["usage"])
        for invalid in (None, [], {}, {"requestContext": {"sha256": "private-source-secret"}},
                        {"requestContext": {"sha256": ["a" * 64]}}):
            self.assertIsNone(safe_provider_observation(invalid))

    def test_cited_claim_failure_has_the_actual_field_and_row(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        raw = model_result()
        raw["publication"]["name"]["evidence"][0]["path"] = "private-source-secret.py"
        with self.assertRaises(SuggestionValidationError) as caught:
            validate_publication(raw, source, catalogue())
        self.assertEqual(caught.exception.diagnostic, {
            "stage": "validation", "category": "publication_evidence_reference",
            "location": "publication.name.evidence[0]",
        })
        self.assertNotIn("private-source-secret", json.dumps(caught.exception.diagnostic))

    def test_missing_claim_evidence_is_distinct_from_malformed_claim(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        for value, category in ((claim("Documented", cited=False), "publication_evidence_required"),
                                ("private-source-secret", "publication_claim_shape")):
            raw = model_result()
            raw["publication"]["name"] = value
            with self.assertRaises(SuggestionValidationError) as caught:
                validate_publication(raw, source, catalogue())
            self.assertEqual(caught.exception.diagnostic["category"], category)

    def test_projection_rejections_remain_strict_and_point_to_the_failed_rule(self):
        cases = [
            (lambda raw: raw["inputs"][0].update(type="file"), "publication_configuration_type"),
            (lambda raw: raw["inputs"][0].update(cardinality="many"), "publication_configuration_cardinality"),
            (lambda raw: raw["inputs"][0]["nestedSchema"].update(oneOf=[{"required": ["cutouts"]}]),
             "publication_configuration_schema_fields"),
            (lambda raw: raw["inputs"][0]["nestedSchema"].update(additionalProperties={"type": "integer"}),
             "publication_configuration_additional_properties"),
            (lambda raw: raw["inputs"][0].update(nullable=True), "publication_configuration_nullable"),
            (lambda raw: raw["inputs"][0].update(defaultValue={}), "publication_configuration_default"),
            (lambda raw: raw["inputs"][0]["nestedSchema"]["properties"]["models"].update(
                **{"$ref": "#/private-source-secret"}), "publication_configuration_references"),
            (lambda raw: raw["inputs"][0]["nestedSchema"]["properties"].update(
                private_source_secret={"type": ["integer", "string"]}), "publication_configuration_field_type"),
        ]
        for mutate, category in cases:
            raw = interface_fixture()
            mutate(raw)
            with self.subTest(category=category), self.assertRaises(SuggestionValidationError) as caught:
                project(raw)
            self.assertEqual(caught.exception.diagnostic["category"], category)
            self.assertNotIn("private", json.dumps(caught.exception.diagnostic))

    def test_unknown_field_names_and_invalid_selection_never_enter_a_location(self):
        source = Source().read(SourceRevision("owner/repo", "a" * 40))
        raw = model_result()
        raw["publication"]["private-source-secret"] = claim("secret")
        with self.assertRaises(SuggestionValidationError) as caught:
            validate_publication(raw, source, catalogue())
        self.assertEqual(caught.exception.diagnostic["location"], "publication")
        raw = interface_fixture()
        raw["dataInterface"]["configurationPort"] = "private-source-secret"
        with self.assertRaises(SuggestionValidationError) as caught:
            project(raw)
        self.assertEqual(caught.exception.diagnostic["location"], "dataInterface.configurationPort")


class FailureReferenceHttpTests(unittest.TestCase):
    def test_actual_validation_failure_has_matching_safe_log_and_response_reference(self):
        raw = interface_fixture()
        raw["publication"]["name"]["evidence"][0]["path"] = "private-source-secret.py"
        provider = Provider(raw)
        with tempfile.TemporaryDirectory() as directory:
            service = AutofillService(Path(directory), provider, source_reader=Source(),
                document_reader=PublicDocumentReader(fetch=lambda *args: self.fail("No network")))
            app = create_app(root=Path(directory), token="a" * 40, start_workers=False, autofill=service)
            headers = {"Authorization": "Bearer " + "a" * 40, "x-candiapl-issuer": "issuer",
                       "x-candiapl-subject": "owner", "x-candiapl-repository": "owner/repo"}
            with TestClient(app) as client, self.assertLogs("trail.autofill", level="WARNING") as captured:
                first = client.post("/api/autofill", json=request(), headers=headers)
                second = client.post("/api/autofill", json=request(), headers=headers)
            references = []
            for response in (first, second):
                self.assertEqual(response.status_code, 502)
                payload = response.json()
                self.assertEqual(payload["code"], "suggestion_invalid")
                self.assertRegex(payload["requestId"], r"^[a-f0-9]{32}$")
                self.assertEqual(payload["diagnostic"], {"stage": "validation",
                    "category": "publication_evidence_reference", "location": "publication.name.evidence[0]"})
                references.append(payload["requestId"])
                self.assertNotIn("private-source-secret", response.text)
            self.assertNotEqual(*references)
            logs = "\n".join(captured.output)
            self.assertTrue(all(reference in logs for reference in references))
            self.assertNotIn("private-source-secret", logs)
            self.assertNotIn("Bearer", logs)
            self.assertNotIn("def example", logs)
            # Two explicit HTTP analyses, each with one bounded correction.
            self.assertEqual(provider.calls, 4)
            with service.cache.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
