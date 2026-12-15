import base64
import copy
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.metadata import ValidationError
from trail.pipeline_library import (
    PipelineLibrary, PipelineLibraryError, public_document, trusted_profile,
    verify_library_origin,
)
from trail.registry import Adapter
from trail.service import create_app


OWNER = "a" * 64
OTHER = "b" * 64
PROFILE = {"authorLabel": "A scientist", "canPublishCanDIAPL": False}
CURATOR = {"authorLabel": "A curator", "canPublishCanDIAPL": True}


def source_document():
    return {"schemaVersion": 1, "pipeline": {
        "id": "reusable_input", "description": "An input template",
        "tasks": [{"id": "Science_data", "adapter": "candiapl.source.v1", "description": "Science image",
                   "inputs": [], "outputs": [{"name": "value", "dataset": "science", "type": "file",
                    "required": True, "cardinality": "one", "semanticType": "image", "mediaType": "application/fits"}]}],
        "connections": [], "externalInputs": []},
        "layout": {"nodes": {"Science_data": {"x": 30, "y": 40}}},
        "configuration": {"parameters": {"Science_data": {"sourceId": "owned-opaque-source"}}, "inputs": {}},
        "samples": {"Science_data": {"sourceId": "owned-opaque-test", "label": "My test"}}}


def science_document():
    document = {"schemaVersion": 1, "pipeline": {"id": "science_template", "description": "Scientific template",
        "tasks": [
            {"id": "Cutout", "adapter": "candiapl.cutout.v1", "description": "Cutout", "inputs": [],
             "outputs": [{"name": "cube", "type": "object", "required": True, "cardinality": "one"}]},
            {"id": "Prepare_AstroPhot_inputs", "adapter": "candiapl.astrophot.prepare.v1", "description": "Preparation",
             "inputs": [{"name": "cube", "type": "object", "required": True, "cardinality": "one"}],
             "outputs": [{"name": "cutouts", "type": "array", "required": True, "cardinality": "one",
                          "nestedSchema": {"type": "array", "items": {"type": "object"}}}]}
        ], "connections": [{"from": {"task": "Cutout", "output": "cube"}, "to": {"task": "Prepare_AstroPhot_inputs", "input": "cube"}}],
        "externalInputs": []}, "layout": {}, "configuration": {"parameters": {
            "Cutout": {"target": {"id": "private-test-target", "ra": 150, "dec": 2, "width_arcsec": 6.6, "height_arcsec": 6.6},
                       "cutout": {"pixels": 256, "images": [{"id": "image_1", "type": "fits",
                                   "path": "/arc/home/private/science.fits", "hdu": "SCI"}]}},
            "Prepare_AstroPhot_inputs": {"calibration": {"mode": "provided", "per_image": {"image_1": {
                "variance": {"path": "/arc/home/private/var.fits", "hdu": "VAR"},
                "psf": {"path": "/arc/home/private/psf.fits", "hdu": "PSF"},
                "mask": {"path": "/arc/home/private/mask.fits", "hdu": "MASK"}}}},
                "models": [{"name": "point_source", "type": "point model", "params": {"sampling_mode": "midpoint"},
                            "offset_ra_arcsec": 0, "offset_dec_arcsec": 0}]}
        }, "inputs": {}}}
    return document


def scalar_document():
    return {"schemaVersion": 1, "pipeline": {"id": "science_gain", "description": "A reusable calculation",
        "tasks": [{"id": "Processor", "adapter": "test.echo", "description": "", "inputs": [
            {"name": "value", "type": "number", "units": "1", "required": True, "cardinality": "one"}],
            "outputs": [{"name": "result", "type": "number", "units": "1", "required": True, "cardinality": "one"}]}],
        "connections": [], "externalInputs": [{"task": "Processor", "input": "value"}]},
        "layout": {}, "configuration": {"parameters": {"Processor": {"gain": 2, "mode": "fit"}},
                                       "inputs": {"Processor": {"value": 1}}}}


def scalar_entries():
    task = scalar_document()["pipeline"]["tasks"][0]
    return {"test.echo": Adapter("test.echo", lambda parameters, value: {"result": value}, "",
                                 tuple(task["inputs"]), tuple(task["outputs"]))}


def scalar_binding():
    return {"key": "gain", "label": "Gain", "type": "number", "required": True, "units": "1",
            "binding": {"kind": "configuration", "taskId": "Processor", "parameterPath": ["gain"]}}


def payload(document=None, **fields):
    return {"name": "Science pipeline", "description": "A reusable graph",
            "document": document or source_document(), **fields}


class PipelineLibraryStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = PipelineLibrary(Path(self.temp.name), validate_public=lambda _document: None)

    def create(self, **fields):
        return self.library.create(OWNER, PROFILE, payload(**fields))

    def assertCode(self, code, function):
        with self.assertRaises(PipelineLibraryError) as caught:
            function()
        self.assertEqual(caught.exception.code, code)

    def test_private_by_default_owner_scoped_and_persistent(self):
        record = self.create()
        self.assertEqual(record["collection"], "private")
        self.assertEqual(record["visibility"], "private")
        self.assertEqual(record["revision"], 1)
        self.assertTrue(record["owned"])
        self.assertIsNone(record["publication"])
        self.assertEqual(self.library.list(OTHER, PROFILE)["pipelines"], [])
        self.assertCode("pipeline_not_found", lambda: self.library.get(OTHER, record["id"]))
        self.assertCode("pipeline_not_found", lambda: self.library.get(OTHER, record["id"], 1))
        self.assertCode("pipeline_not_found", lambda: self.library.update(OTHER, PROFILE, record["id"], payload(expectedRevision=1)))
        self.assertCode("pipeline_not_found", lambda: self.library.delete(OTHER, record["id"], {"expectedRevision": 1}))
        reopened = PipelineLibrary(Path(self.temp.name), validate_public=lambda _document: None)
        self.assertEqual(reopened.get(OWNER, record["id"]), record)
        self.assertEqual(record["document"]["samples"]["Science_data"]["sourceId"], "owned-opaque-test")
        if os.name != "nt":
            self.assertEqual(self.library.path.stat().st_mode & 0o777, 0o600)

    def test_payload_cannot_claim_role_author_or_public_visibility(self):
        for key, value in (("collection", "candiapl"), ("visibility", "public"), ("authorLabel", "An admin"),
                           ("canPublishCanDIAPL", True), ("provenance", {"approved": True})):
            self.assertCode("pipeline_invalid", lambda: self.create(**{key: value}))
        self.assertEqual(self.library.list(OWNER, PROFILE)["pipelines"], [])

    def test_stale_and_concurrent_updates_do_not_overwrite(self):
        original = self.create()
        def save(name):
            try:
                return self.library.update(OWNER, PROFILE, original["id"], {**payload(), "name": name, "expectedRevision": 1})
            except PipelineLibraryError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(save, ["First edit", "Second edit"]))
        self.assertEqual(sum(isinstance(item, dict) for item in outcomes), 1)
        self.assertIn("pipeline_revision_conflict", outcomes)
        self.assertEqual(self.library.get(OWNER, original["id"], 1)["document"], original["document"])
        self.assertEqual(self.library.get(OWNER, original["id"])["revision"], 2)

    def test_explicit_publish_curator_boundary_and_immutable_public_revisions(self):
        original = self.create()
        self.assertCode("pipeline_forbidden", lambda: self.library.publish(OWNER, PROFILE, original["id"],
            {"expectedRevision": 1, "collection": "candiapl"}))
        published = self.library.publish(OWNER, PROFILE, original["id"], {"expectedRevision": 1, "collection": "community"})
        self.assertEqual(published["revision"], 2)
        self.assertEqual(published["privateRevision"], 2)
        self.assertNotEqual(published["contentHash"], original["contentHash"])
        self.assertNotIn("samples", published["document"])
        self.assertNotIn("Science_data", published["document"]["configuration"]["parameters"])
        self.assertEqual(published["authorLabel"], PROFILE["authorLabel"])
        other = self.library.get_public(OTHER, published["id"], 2)
        self.assertFalse(other["owned"])
        self.assertEqual(other["document"], published["document"])
        edited = self.library.update(OWNER, PROFILE, original["id"], {**payload(), "name": "Edited private", "expectedRevision": 2})
        self.assertEqual(edited["revision"], 3)
        self.assertEqual(self.library.get_public(OTHER, original["id"], 2)["name"], original["name"])
        self.assertEqual(edited["publication"]["revision"], 2)
        curated = self.library.publish(OWNER, CURATOR, original["id"], {"expectedRevision": 3, "collection": "candiapl"})
        self.assertEqual(curated["revision"], 4)
        self.assertEqual(self.library.list(OTHER, PROFILE, "community")["pipelines"], [])
        self.assertEqual(self.library.list(OTHER, PROFILE, "candiapl")["pipelines"][0]["revision"], 4)
        self.assertEqual(self.library.get_public(OTHER, original["id"], 2)["collection"], "community")

    def test_unpublish_and_delete_remove_discovery_but_preserve_exact_history(self):
        original = self.create()
        self.library.publish(OWNER, PROFILE, original["id"], {"expectedRevision": 1, "collection": "community"})
        self.assertCode("pipeline_revision_conflict", lambda: self.library.unpublish(OWNER, original["id"], {"expectedRevision": 1}))
        unpublished = self.library.unpublish(OWNER, original["id"], {"expectedRevision": 2})
        self.assertEqual(unpublished["revision"], 3)
        self.assertIsNone(unpublished["publication"])
        self.assertEqual(self.library.list(OTHER, PROFILE)["pipelines"], [])
        self.assertEqual(self.library.get_public(OTHER, original["id"], 2)["revision"], 2)
        self.library.publish(OWNER, PROFILE, original["id"], {"expectedRevision": 3, "collection": "community"})
        deleted = self.library.delete(OWNER, original["id"], {"expectedRevision": 4})
        self.assertEqual(deleted["revision"], 5)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.library.list(OWNER, PROFILE)["pipelines"], [])
        self.assertCode("pipeline_not_found", lambda: self.library.get(OWNER, original["id"]))
        self.assertEqual(self.library.get_public(OTHER, original["id"], 4)["revision"], 4)
        self.assertEqual(self.library.get(OWNER, original["id"], 1)["revision"], 1)

    def test_fork_exact_public_revision_creates_new_private_copy(self):
        original = self.create()
        published = self.library.publish(OWNER, PROFILE, original["id"], {"expectedRevision": 1, "collection": "community"})
        forked = self.library.fork(OTHER, PROFILE, original["id"], 2, {"name": "My own copy"})
        self.assertNotEqual(forked["id"], original["id"])
        self.assertEqual(forked["revision"], 1)
        self.assertEqual(forked["visibility"], "private")
        self.assertEqual(forked["contentHash"], published["contentHash"])
        self.assertEqual(forked["provenance"]["forkedFrom"], {key: published[key] for key in ("id", "revision", "contentHash", "collection")})
        self.assertCode("pipeline_not_found", lambda: self.library.get(OWNER, forked["id"]))

    def test_edited_public_fork_saves_one_private_revision_and_preserves_bindings(self):
        custom = scalar_binding()
        custom.update(label="Measured gain", nestedSchema={"type": "number", "units": "1", "minimum": 0.1, "maximum": 9})
        private = self.create(document=scalar_document(), inputs=[custom])
        public = self.library.publish(OWNER, PROFILE, private["id"], {"expectedRevision": 1, "collection": "community"})
        changed = copy.deepcopy(public["document"])
        changed["pipeline"]["description"] = "Edited in the private fork"
        saved = self.library.fork(OTHER, PROFILE, public["id"], public["revision"], {"name": "First saved copy", "document": changed})
        self.assertEqual(saved["revision"], 1)
        self.assertEqual(saved["document"]["pipeline"]["description"], "Edited in the private fork")
        self.assertEqual({item["key"]: item for item in saved["inputs"]}, {item["key"]: item for item in public["inputs"]})
        self.assertEqual(saved["provenance"]["forkedFrom"]["contentHash"], public["contentHash"])
        self.assertEqual(saved["visibility"], "private")
        self.assertIsNone(saved["publication"])
        self.assertCode("pipeline_not_found", lambda: self.library.get(OWNER, saved["id"]))
        unchanged = self.library.get_public(OWNER, public["id"], public["revision"])
        self.assertEqual(unchanged["contentHash"], public["contentHash"])
        self.assertEqual(unchanged["document"], public["document"])
        self.assertEqual(unchanged["inputs"], public["inputs"])

    def test_retrying_an_edited_fork_after_lost_acknowledgement_is_owner_scoped(self):
        import uuid

        original = self.create()
        public = self.library.publish(OWNER, PROFILE, original["id"], {"expectedRevision": 1, "collection": "community"})
        document = source_document()
        attempt = {"document": document, "saveAttemptId": str(uuid.uuid4())}

        def save(owner=OTHER, body=attempt):
            return self.library.fork(owner, PROFILE, public["id"], public["revision"], body)

        initial = save()
        with ThreadPoolExecutor(max_workers=6) as attempts:
            repeated = list(attempts.map(lambda _: save(), range(6)))
        self.assertTrue(all(item["id"] == initial["id"] and item["revision"] == 1 for item in repeated))
        with self.library.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pipelines WHERE owner=? AND deleted=0", (OTHER,)).fetchone()[0], 1)
        altered = copy.deepcopy(attempt)
        altered["document"]["layout"]["nodes"]["Science_data"]["x"] += 1
        self.assertCode("pipeline_fork_attempt_conflict", lambda: save(body=altered))
        self.assertNotEqual(save(owner=OWNER)["id"], initial["id"])
        self.assertNotEqual(save(body={**attempt, "saveAttemptId": str(uuid.uuid4())})["id"], initial["id"])
        self.library.delete(OTHER, initial["id"], {"expectedRevision": 1})
        self.assertCode("pipeline_fork_attempt_conflict", save)

    def test_invalid_edited_fork_leaves_no_owner_record(self):
        private = self.create()
        public = self.library.publish(OWNER, PROFILE, private["id"], {"expectedRevision": 1, "collection": "community"})
        for document in (None, [], {"schemaVersion": 999}):
            self.assertCode("pipeline_invalid", lambda: self.library.fork(
                OTHER, PROFILE, public["id"], public["revision"], {"name": "Bad attempt", "document": document}))
        self.assertEqual(self.library.list(OTHER, PROFILE, "mine")["pipelines"], [])

    def test_export_is_nonmutating_and_publication_checks_same_snapshot(self):
        record = self.create()
        exported = self.library.export(OWNER, record["id"], {"expectedRevision": 1})
        self.assertNotIn("samples", exported["document"])
        self.assertTrue(exported["reviewWarnings"])
        self.assertEqual(self.library.get(OWNER, record["id"])["revision"], 1)
        self.assertCode("pipeline_revision_conflict", lambda: self.library.export(OWNER, record["id"], {"expectedRevision": 2}))
        published = self.library.publish(OWNER, PROFILE, record["id"], {"expectedRevision": 1, "collection": "community"})
        self.assertEqual(exported["document"], published["document"])
        self.assertEqual(exported["reviewWarnings"], published["reviewWarnings"])

    def test_list_filters_capabilities_and_pagination(self):
        a, b = self.create(), self.create()
        self.library.publish(OWNER, PROFILE, a["id"], {"expectedRevision": 1, "collection": "community"})
        self.library.publish(OWNER, CURATOR, b["id"], {"expectedRevision": 1, "collection": "candiapl"})
        all_ = self.library.list(OWNER, CURATOR)
        self.assertEqual(len(all_["pipelines"]), 4)
        self.assertEqual(all_["capabilities"], {"canPublishCanDIAPL": True})
        first = self.library.list(OWNER, PROFILE, limit=2)
        second = self.library.list(OWNER, PROFILE, offset=first["nextOffset"], limit=2)
        self.assertEqual(first["pipelines"] + second["pipelines"], all_["pipelines"])
        self.assertIsNone(second["nextOffset"])
        self.assertEqual(len(self.library.list(OWNER, PROFILE, "mine")["pipelines"]), 2)
        self.assertEqual(len(self.library.list(OTHER, PROFILE)["pipelines"]), 2)
        for kwargs in ({"collection": "all"}, {"limit": 0}, {"offset": -1}, {"limit": True}):
            self.assertCode("pipeline_invalid", lambda: self.library.list(OWNER, PROFILE, **kwargs))

    def test_invalid_public_graph_does_not_advance_revision_or_listing(self):
        record = self.create()
        def invalid(_document):
            raise PipelineLibraryError()
        self.library.validate_public = invalid
        self.assertCode("pipeline_invalid", lambda: self.library.publish(OWNER, PROFILE, record["id"], {"expectedRevision": 1, "collection": "community"}))
        self.assertEqual(self.library.get(OWNER, record["id"])["revision"], 1)
        self.assertEqual(self.library.list(OTHER, PROFILE)["pipelines"], [])

    def test_omitted_update_inputs_preserve_custom_configuration_after_public_fork(self):
        custom = scalar_binding()
        custom.update(label="Measured gain", nestedSchema={"type": "number", "units": "1", "minimum": 0.1, "maximum": 9})
        private = self.create(document=scalar_document(), inputs=[custom])
        public = self.library.publish(OWNER, PROFILE, private["id"], {"expectedRevision": 1, "collection": "community"})
        forked = self.library.fork(OTHER, PROFILE, public["id"], public["revision"], {})
        changed = copy.deepcopy(forked["document"])
        changed["pipeline"]["description"] = "My edited fork"
        updated = self.library.update(OTHER, PROFILE, forked["id"],
            {"name": "Edited fork", "document": changed, "expectedRevision": 1})
        carried = next(item for item in updated["inputs"] if item["binding"]["kind"] == "configuration")
        original = next(item for item in forked["inputs"] if item["binding"]["kind"] == "configuration")
        self.assertEqual(carried, original)
        self.assertEqual(updated["reviewWarnings"], [])
        self.assertEqual(self.library.get_public(OWNER, public["id"], public["revision"])["inputs"], public["inputs"])

    def test_omitted_update_rederives_changed_ports_and_reconciles_added_removed_tasks(self):
        document = scalar_document()
        document["pipeline"]["tasks"].extend(source_document()["pipeline"]["tasks"])
        document["configuration"]["parameters"]["Science_data"] = {"sourceId": "owned-opaque-source"}
        record = self.create(document=document, inputs=[scalar_binding()])
        changed = copy.deepcopy(document)
        source = next(task for task in changed["pipeline"]["tasks"] if task["id"] == "Science_data")
        source["outputs"][0] = {"name": "value", "type": "number", "required": True, "cardinality": "one", "units": "Jy"}
        changed["pipeline"]["tasks"].append(science_document()["pipeline"]["tasks"][0])
        updated = self.library.update(OWNER, PROFILE, record["id"], payload(changed, expectedRevision=1))
        derived = next(item for item in updated["inputs"] if item["binding"]["kind"] == "source")
        self.assertEqual((derived["type"], derived["units"]), ("number", "Jy"))
        self.assertNotIn("mediaType", derived)
        self.assertIn("gain", {item["key"] for item in updated["inputs"]})
        self.assertTrue({"target", "cutout"} <= {item["key"] for item in updated["inputs"]})
        self.assertTrue(any("changed graph port" in warning for warning in updated["reviewWarnings"]))
        removed = copy.deepcopy(changed)
        removed["pipeline"]["tasks"] = [task for task in removed["pipeline"]["tasks"] if task["id"] != "Processor"]
        removed["pipeline"]["externalInputs"] = []
        removed["configuration"]["parameters"].pop("Processor")
        removed["configuration"]["inputs"].pop("Processor")
        revised = self.library.update(OWNER, PROFILE, record["id"], payload(removed, expectedRevision=2))
        self.assertNotIn("gain", {item["key"] for item in revised["inputs"]})
        self.assertTrue(any("gain" in warning and "Processor" in warning for warning in revised["reviewWarnings"]))

    def test_source_binding_cannot_persist_reserved_execution_contract_or_paths(self):
        for extra in ({"sourcePort": {"type": "file"}}, {"identity": {"owner": "someone"}}, {"sourceId": "/arc/private"}):
            document = source_document()
            document["configuration"]["parameters"]["Science_data"].update(extra)
            self.assertCode("pipeline_invalid", lambda: self.create(document=document))

    def test_builtin_science_descriptors_and_public_placeholders_preserve_science(self):
        record = self.create(document=science_document())
        self.assertEqual({item["key"] for item in record["inputs"]}, {"target", "cutout", "calibration", "models"})
        paths = {item["key"]: item["binding"]["parameterPath"] for item in record["inputs"]}
        self.assertEqual(paths, {"target": ["target"], "cutout": ["cutout"], "calibration": ["calibration"], "models": ["models"]})
        exported = self.library.export(OWNER, record["id"], {})
        encoded = json.dumps(exported)
        self.assertNotIn("/arc/", encoded)
        self.assertNotIn("private-test-target", encoded)
        parameters = exported["document"]["configuration"]["parameters"]
        self.assertIsNone(parameters["Cutout"]["target"]["ra"])
        self.assertIsNone(parameters["Cutout"]["target"]["dec"])
        self.assertEqual(parameters["Cutout"]["cutout"]["pixels"], 256)
        self.assertEqual(parameters["Cutout"]["cutout"]["images"][0], {"id": "image_1", "type": "fits", "path": "", "hdu": "SCI"})
        prepare = parameters["Prepare_AstroPhot_inputs"]
        self.assertEqual(prepare["calibration"]["mode"], "provided")
        self.assertEqual(prepare["calibration"]["per_image"]["image_1"]["variance"], {"path": "", "hdu": "VAR"})
        self.assertEqual(prepare["models"], record["document"]["configuration"]["parameters"]["Prepare_AstroPhot_inputs"]["models"])
        self.assertEqual(record["inputs"][0]["nestedSchema"]["properties"]["ra"]["units"], "deg")

    def test_public_export_removes_credentials_paths_and_file_defaults_but_not_scientific_file_paths(self):
        document = scalar_document()
        document["configuration"]["parameters"]["Processor"].update({
            "token": "a-secret", "private_config": {"value": "hidden"},
            "headers": {"Authorization": "Bearer test-token"},
            "path": "relative-private.fits", "url": "https://example.test/download?token=hidden",
            "documentation": "https://example.test/docs"})
        output = document["pipeline"]["tasks"][0]["outputs"][0]
        output["type"] = "file"
        output.pop("units")
        output["defaultValue"] = "private-default.h5"
        output["fileSchema"] = {"schemaVersion": 1, "format": "hdf5", "datasets": [{
            "path": "/science/image", "required": True, "data": {"dtype": "float32", "shape": [10, 12], "units": "Jy"}}]}
        record = self.create(document=document)
        exported = self.library.export(OWNER, record["id"], {})
        encoded = json.dumps(exported)
        for secret in ("a-secret", "hidden", "test-token", "relative-private.fits", "private-default.h5"):
            self.assertNotIn(secret, encoded)
        parameters = exported["document"]["configuration"]["parameters"]["Processor"]
        self.assertEqual(parameters["gain"], 2)
        self.assertEqual(parameters["mode"], "fit")
        self.assertEqual(parameters["documentation"], "https://example.test/docs")
        file_schema = exported["document"]["pipeline"]["tasks"][0]["outputs"][0]["fileSchema"]
        self.assertEqual(file_schema["datasets"][0]["path"], "/science/image")
        self.assertEqual(file_schema["datasets"][0]["data"]["units"], "Jy")

    def test_public_export_does_not_silently_weaken_private_scientific_constant(self):
        document = scalar_document()
        document["pipeline"]["tasks"][0]["outputs"][0]["nestedSchema"] = {"type": "number", "units": "1",
            "description": "No private values", "const": 4}
        record = self.create(document=document)
        exported = self.library.export(OWNER, record["id"], {})
        self.assertEqual(exported["document"]["pipeline"]["tasks"][0]["outputs"][0]["nestedSchema"]["const"], 4)
        document["pipeline"]["tasks"][0]["outputs"][0].update(type="string", nestedSchema={"type": "string", "const": "/arc/private/value"})
        document["pipeline"]["tasks"][0]["outputs"][0].pop("units")
        private = self.create(document=document)
        self.assertCode("pipeline_invalid", lambda: self.library.export(OWNER, private["id"], {}))

    def test_configuration_bindings_cannot_overlap_or_claim_source_override(self):
        document = scalar_document()
        first = scalar_binding()
        parent = {**first, "key": "duplicate", "binding": {**first["binding"], "parameterPath": ["gain", "nested"]}}
        self.assertCode("pipeline_invalid", lambda: self.create(document=document, inputs=[first, parent]))
        invalid = {**first, "binding": {**first["binding"], "parameterPath": ["sourcePort"]}}
        self.assertCode("pipeline_invalid", lambda: self.create(document=document, inputs=[invalid]))


class PipelineLibraryOriginTests(unittest.TestCase):
    assertCode = PipelineLibraryStorageTests.assertCode

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = PipelineLibrary(Path(self.temp.name), validate_public=lambda _document: None)
        self.document = scalar_document()
        self.record = self.library.create(OWNER, PROFILE, payload(self.document, inputs=[scalar_binding()]))
        self.entries = scalar_entries()

    def request(self):
        return {"schemaVersion": 1, "name": "A science run", "pipeline": copy.deepcopy(self.document["pipeline"]),
                "slices": [{"id": "target-1", **copy.deepcopy(self.document["configuration"])}],
                "pipelineLibrary": {key: self.record[key] for key in ("id", "revision", "contentHash", "collection")}}

    def test_verified_origin_allows_only_declared_input_and_configuration_changes(self):
        request = self.request()
        request["slices"][0]["parameters"]["Processor"]["gain"] = 8
        request["slices"][0]["inputs"]["Processor"]["value"] = 17
        verify_library_origin(self.library, OWNER, request, self.entries)
        request["slices"][0]["parameters"]["Processor"]["mode"] = "changed"
        self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OWNER, request, self.entries))

    def test_origin_rejects_changed_graph_hash_ownership_and_undeclared_parameters(self):
        alterations = [
            lambda r: r["pipeline"]["tasks"][0]["outputs"][0].update(units="Jy"),
            lambda r: r["pipelineLibrary"].update(contentHash="0" * 64),
            lambda r: r["pipelineLibrary"].update(collection="community"),
            lambda r: r["slices"][0]["parameters"]["Processor"].update(unapproved=1),
            lambda r: r["slices"][0]["parameters"]["Processor"].update(gain="not numeric"),
        ]
        for change in alterations:
            request = self.request()
            change(request)
            with self.assertRaises(PipelineLibraryError):
                verify_library_origin(self.library, OWNER, request, self.entries)
        self.assertCode("pipeline_not_found", lambda: verify_library_origin(self.library, OTHER, self.request(), self.entries))

    def test_public_immutable_revision_can_be_used_after_unpublish_but_requires_rebound_inputs(self):
        public = self.library.publish(OWNER, PROFILE, self.record["id"], {"expectedRevision": 1, "collection": "community"})
        self.library.unpublish(OWNER, self.record["id"], {"expectedRevision": 2})
        request = self.request()
        request["pipeline"] = public["document"]["pipeline"]
        request["pipelineLibrary"] = {key: public[key] for key in ("id", "revision", "contentHash", "collection")}
        verify_library_origin(self.library, OTHER, request, self.entries)
        del request["slices"][0]["inputs"]["Processor"]["value"]
        self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OTHER, request, self.entries))

    def test_checked_origin_distinguishes_boolean_and_numeric_fixed_settings(self):
        document = scalar_document()
        document["configuration"]["parameters"]["Processor"]["enabled"] = True
        record = self.library.create(OWNER, PROFILE, payload(document, inputs=[scalar_binding()]))
        request = self.request()
        request["slices"][0]["parameters"]["Processor"]["enabled"] = 1
        request["pipelineLibrary"] = {key: record[key] for key in ("id", "revision", "contentHash", "collection")}
        self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OWNER, request, self.entries))

    def test_provided_calibration_accepts_absent_input_mask_but_validates_every_supplied_mask(self):
        document = science_document()
        del document["configuration"]["parameters"]["Prepare_AstroPhot_inputs"]["calibration"]["per_image"]["image_1"]["mask"]
        entries = {task["adapter"]: Adapter(task["adapter"], lambda **kwargs: {}, "", tuple(task["inputs"]), tuple(task["outputs"]))
                   for task in document["pipeline"]["tasks"]}
        record = self.library.create(OWNER, PROFILE, payload(document))
        public = self.library.publish(OWNER, PROFILE, record["id"], {"expectedRevision": 1, "collection": "community"})
        descriptor = next(item for item in public["inputs"] if item["key"] == "calibration")
        self.assertEqual(descriptor["nestedSchema"]["properties"]["per_image"]["additionalProperties"]["required"], ["variance", "psf"])
        request = {"schemaVersion": 1, "pipeline": public["document"]["pipeline"],
                   "pipelineLibrary": {key: public[key] for key in ("id", "revision", "contentHash", "collection")},
                   "slices": [{"id": "new-target", **copy.deepcopy(document["configuration"])}]}
        verify_library_origin(self.library, OTHER, request, entries)
        for mask in (None, {}, {"path": ""}, {"path": 17}, {"path": "mask.fits", "hdu": False}):
            with self.subTest(mask=mask):
                changed = copy.deepcopy(request)
                changed["slices"][0]["parameters"]["Prepare_AstroPhot_inputs"]["calibration"]["per_image"]["image_1"]["mask"] = mask
                self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OTHER, changed, entries))
        request["slices"][0]["parameters"]["Prepare_AstroPhot_inputs"]["calibration"]["per_image"]["image_1"]["mask"] = {"path": "mask.fits", "hdu": "MASK"}
        verify_library_origin(self.library, OTHER, request, entries)

    def test_builtin_science_origin_accepts_selected_data_and_rejects_unbound_or_unacknowledged_values(self):
        document = science_document()
        entries = {task["adapter"]: Adapter(task["adapter"], lambda **kwargs: {}, "", tuple(task["inputs"]), tuple(task["outputs"]))
                   for task in document["pipeline"]["tasks"]}
        record = self.library.create(OWNER, PROFILE, payload(document))
        public = self.library.publish(OWNER, PROFILE, record["id"], {"expectedRevision": 1, "collection": "community"})
        request = {"schemaVersion": 1, "pipeline": public["document"]["pipeline"],
                   "pipelineLibrary": {key: public[key] for key in ("id", "revision", "contentHash", "collection")},
                   "slices": [{"id": "new-target", **copy.deepcopy(document["configuration"])}]}
        request["slices"][0]["parameters"]["Cutout"]["target"].update(id="new-target", ra=153, dec=-3)
        verify_library_origin(self.library, OTHER, request, entries)
        for change in (
            lambda p: p["Cutout"]["cutout"]["images"][0].update(path=""),
            lambda p: p["Prepare_AstroPhot_inputs"]["calibration"].update(per_image={}),
            lambda p: p["Prepare_AstroPhot_inputs"]["calibration"]["per_image"]["image_1"].pop("psf"),
            lambda p: p["Prepare_AstroPhot_inputs"].update(calibration={"mode": "estimated", "psf_fwhm_arcsec": 1.2, "acknowledged": False}),
        ):
            changed = copy.deepcopy(request)
            change(changed["slices"][0]["parameters"])
            self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OTHER, changed, entries))


    def test_saved_cutout_origin_accepts_the_public_hips_url_from_the_editor(self):
        document = science_document()
        entries = {task["adapter"]: Adapter(task["adapter"], lambda **kwargs: {}, "", tuple(task["inputs"]), tuple(task["outputs"]))
                   for task in document["pipeline"]["tasks"]}
        document["configuration"]["parameters"]["Cutout"]["cutout"]["images"] = [
            {"id": "image_1", "type": "hips", "url": "https://alasky.cds.unistra.fr/DSS/DSS2-red"}]
        record = self.library.create(OWNER, PROFILE, payload(document))
        request = {"schemaVersion": 1, "pipeline": record["document"]["pipeline"],
                   "pipelineLibrary": {key: record[key] for key in ("id", "revision", "contentHash", "collection")},
                   "slices": [{"id": "m51", **copy.deepcopy(document["configuration"])}]}
        verify_library_origin(self.library, OWNER, request, entries)
        image = request["slices"][0]["parameters"]["Cutout"]["cutout"]["images"][0]
        canonical = {"id": "image_1", "type": "hips", "hips_id": "CDS/P/DSS2/red"}
        image.clear(); image.update(canonical)
        verify_library_origin(self.library, OWNER, request, entries)
        for bad in ("", "http://alasky.cds.unistra.fr/DSS/DSS2-red", "https://user@example.test/data", "https:///no-host"):
            image.clear(); image.update(id="image_1", type="hips", url=bad)
            self.assertCode("pipeline_origin_mismatch", lambda: verify_library_origin(self.library, OWNER, request, entries))


class PipelineLibraryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.environment = patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "silken"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.token = "test-internal-token-" + "x" * 40
        self.headers = {"Authorization": "Bearer " + self.token, "x-candiapl-issuer": "cadc",
                        "x-candiapl-subject": "owner",
                        "x-candiapl-author-name": base64.urlsafe_b64encode("Astronome Étoile".encode()).decode().rstrip("=")}
        self.app = create_app(root=Path(self.temp.name), token=self.token, start_workers=False)
        self.app.state.pipelines.validate_public = lambda _document: None
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_api_private_default_curator_headers_and_useful_conflicts(self):
        self.assertEqual(self.client.get("/api/pipelines").status_code, 401)
        spoof = {"x-candiapl-issuer": "cadc", "x-candiapl-subject": "owner", "x-candiapl-pipeline-curator": "1"}
        self.assertEqual(self.client.get("/api/pipelines", headers=spoof).status_code, 401)
        created = self.client.post("/api/pipelines", headers=self.headers, json=payload())
        self.assertEqual(created.status_code, 201, created.text)
        record = created.json()["pipeline"]
        self.assertEqual(record["authorLabel"], "Astronome Étoile")
        path = "/api/pipelines/" + record["id"]
        other = {**self.headers, "x-candiapl-subject": "other"}
        self.assertEqual(self.client.get(path, headers=other).status_code, 404)
        denied = self.client.post(path + "/publish", headers=self.headers, json={"expectedRevision": 1, "collection": "candiapl"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"], "pipeline_forbidden")
        trusted = {**self.headers, "x-candiapl-pipeline-curator": "1"}
        published = self.client.post(path + "/publish", headers=trusted, json={"expectedRevision": 1, "collection": "candiapl"})
        self.assertEqual(published.status_code, 201, published.text)
        conflict = self.client.put(path, headers=self.headers, json=payload(expectedRevision=1))
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"], "pipeline_revision_conflict")
        self.assertEqual(self.client.get("/api/pipelines", headers=trusted).json()["capabilities"], {"canPublishCanDIAPL": True})
        exact = self.client.get(f"/api/pipelines/public/{record['id']}/revisions/2", headers=other)
        self.assertEqual(exact.status_code, 200)
        self.assertEqual(exact.json()["pipeline"]["revision"], 2)
        self.assertEqual(self.client.get(f"/api/pipelines/public/{record['id']}/revisions/2").status_code, 401)

    def test_http_community_publish_and_unpublish_updates_discovery(self):
        from trail.pipeline_library import _validate_public

        # Exercise real catalog validation while confining every write to the
        # test app's temporary store. The viewer has a distinct test identity.
        self.app.state.pipelines.validate_public = _validate_public
        viewer = {**self.headers, "x-candiapl-subject": "community-test-viewer"}
        listing = "/api/pipelines?collection=community"
        created = self.client.post("/api/pipelines", headers=self.headers, json=payload())
        self.assertEqual(created.status_code, 201, created.text)
        record = created.json()["pipeline"]
        base = "/api/pipelines/" + record["id"]
        self.assertEqual((record["visibility"], record["revision"]), ("private", 1))
        self.assertEqual(self.client.get(listing, headers=viewer).json()["pipelines"], [])

        published = self.client.post(base + "/publish", headers=self.headers,
                                     json={"expectedRevision": 1, "collection": "community"})
        self.assertEqual(published.status_code, 201, published.text)
        public = published.json()["pipeline"]
        self.assertEqual((public["visibility"], public["revision"]), ("public", 2))
        visible = self.client.get(listing, headers=viewer).json()["pipelines"]
        self.assertEqual([(row["id"], row["revision"]) for row in visible], [(record["id"], 2)])
        version = f"/api/pipelines/public/{record['id']}/revisions/2"
        before = self.client.get(version, headers=viewer)
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()["pipeline"]["contentHash"], public["contentHash"])
        self.assertNotIn("owned-opaque-source", before.text)
        self.assertNotIn("owned-opaque-test", before.text)

        hidden = self.client.post(base + "/unpublish", headers=self.headers,
                                  json={"expectedRevision": 2})
        self.assertEqual(hidden.status_code, 200, hidden.text)
        self.assertEqual((hidden.json()["pipeline"]["visibility"], hidden.json()["pipeline"]["revision"]),
                         ("private", 3))
        self.assertEqual(self.client.get(listing, headers=viewer).json()["pipelines"], [])
        after = self.client.get(version, headers=viewer)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json()["pipeline"]["contentHash"], public["contentHash"])
        private = self.client.get(base, headers=self.headers)
        self.assertEqual(private.status_code, 200, private.text)
        self.assertEqual(private.json()["pipeline"]["revision"], 3)

    def test_http_fork_saves_the_edited_draft_privately_in_one_revision(self):
        source = self.client.post("/api/pipelines", headers=self.headers, json=payload()).json()["pipeline"]
        public = self.client.post("/api/pipelines/" + source["id"] + "/publish", headers=self.headers,
                                  json={"expectedRevision": 1, "collection": "community"}).json()["pipeline"]
        editor = {**self.headers, "x-candiapl-subject": "other"}
        fork_url = f"/api/pipelines/public/{public['id']}/revisions/{public['revision']}/fork"
        rejected = self.client.post(fork_url, headers=editor, json={"document": {"schemaVersion": 999}})
        self.assertEqual(rejected.json()["error"], "pipeline_invalid")
        self.assertEqual(self.client.get("/api/pipelines?collection=mine", headers=editor).json()["pipelines"], [])
        edited = copy.deepcopy(public["document"])
        edited["pipeline"]["description"] = "An edit that is private from revision one"
        response = self.client.post(fork_url, headers=editor, json={"name": "My edited copy", "document": edited})
        self.assertEqual(response.status_code, 201, response.text)
        saved = response.json()["pipeline"]
        self.assertEqual((saved["name"], saved["revision"], saved["visibility"]), ("My edited copy", 1, "private"))
        self.assertEqual(saved["document"]["pipeline"]["description"], edited["pipeline"]["description"])
        self.assertEqual(saved["provenance"]["forkedFrom"]["contentHash"], public["contentHash"])
        private_url = "/api/pipelines/" + saved["id"]
        self.assertEqual(self.client.get(private_url, headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(private_url, headers=editor).json()["pipeline"]["contentHash"], saved["contentHash"])

    def test_library_operations_never_submit_execute_or_infer(self):
        with patch.object(self.app.state.store, "create") as submit, patch.object(self.app.state.autofill, "analyze") as infer:
            record = self.client.post("/api/pipelines", headers=self.headers, json=payload()).json()["pipeline"]
            path = "/api/pipelines/" + record["id"]
            self.assertEqual(self.client.post(path + "/export", headers=self.headers, json={}).status_code, 200)
            self.assertEqual(self.client.post(path + "/publish", headers=self.headers, json={"expectedRevision": 1, "collection": "community"}).status_code, 201)
            self.assertEqual(self.client.post(path + "/unpublish", headers=self.headers, json={"expectedRevision": 2}).status_code, 200)
            self.assertEqual(self.client.request("DELETE", path, headers=self.headers, json={"expectedRevision": 3}).status_code, 200)
            submit.assert_not_called()
            infer.assert_not_called()

    def test_service_checks_origin_before_any_job_creation(self):
        record = self.client.post("/api/pipelines", headers=self.headers,
            json=payload(scalar_document(), inputs=[scalar_binding()])).json()["pipeline"]
        request = {"schemaVersion": 1, "pipeline": scalar_document()["pipeline"],
            "slices": [{"id": "source-1", **scalar_document()["configuration"]}],
            "pipelineLibrary": {key: record[key] for key in ("id", "revision", "contentHash", "collection")}}
        with patch("trail.service.catalog", return_value=scalar_entries()), patch.object(self.app.state.store, "create", return_value={"id": "accepted"}) as submit:
            wrong = copy.deepcopy(request)
            wrong["slices"][0]["parameters"]["Processor"]["mode"] = "altered"
            result = self.client.post("/api/jobs", headers=self.headers, json=wrong)
            self.assertEqual(result.status_code, 400, result.text)
            self.assertEqual(result.json()["error"], "pipeline_origin_mismatch")
            submit.assert_not_called()
            self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=request).status_code, 202)
            submit.assert_called_once()

    def test_verified_origin_survives_owner_job_status_events_and_list(self):
        record = self.client.post("/api/pipelines", headers=self.headers,
            json=payload(scalar_document(), inputs=[scalar_binding()])).json()["pipeline"]
        origin = {key: record[key] for key in ("id", "revision", "contentHash", "collection")}
        request = {"schemaVersion": 1, "pipeline": scalar_document()["pipeline"],
            "slices": [{"id": "source-1", **scalar_document()["configuration"]}], "pipelineLibrary": origin}
        with patch("trail.service.catalog", return_value=scalar_entries()), patch("trail.workflows.catalog", return_value=scalar_entries()):
            created = self.client.post("/api/jobs", headers=self.headers, json=request)
            self.assertEqual(created.status_code, 202, created.text)
            job_id = created.json()["id"]
            self.assertEqual(created.json()["pipelineLibrary"], origin)
            for suffix in ("", "/events"):
                snapshot = self.client.get("/api/jobs/" + job_id + suffix, headers=self.headers)
                self.assertEqual(snapshot.status_code, 200, snapshot.text)
                self.assertEqual(snapshot.json()["pipelineLibrary"], origin)
            listed = self.client.get("/api/jobs", headers=self.headers).json()["jobs"]
            self.assertEqual(listed[0]["pipelineLibrary"], origin)
            legacy = copy.deepcopy(request)
            del legacy["pipelineLibrary"]
            legacy_result = self.client.post("/api/jobs", headers=self.headers, json=legacy)
            self.assertEqual(legacy_result.status_code, 202, legacy_result.text)
            self.assertNotIn("pipelineLibrary", legacy_result.json())

    def test_profile_header_validation_does_not_grant_payload_privilege(self):
        self.assertFalse(trusted_profile({})["canPublishCanDIAPL"])
        for headers in ({"x-candiapl-pipeline-curator": "admin"}, {"x-candiapl-author-name": "***"},
                        {"x-candiapl-author-name": base64.urlsafe_b64encode(b"owner\nadmin").decode().rstrip("=")}):
            with self.assertRaises(PipelineLibraryError):
                trusted_profile(headers)


if __name__ == "__main__":
    unittest.main()


class NestedLibraryDestinationTest(unittest.TestCase):
    def test_exact_nested_destination_can_be_saved(self):
        from trail.pipeline_library import _document
        document = science_document()
        endpoint = document["pipeline"]["connections"][0]["to"]
        endpoint["path"] = [0, "0", "name"]
        edge = document["pipeline"]["connections"][0]
        edge["conversion"] = {"kind": "operations", "version": 1, "stages": [[{"op": "fits-reference", "hdu": "SCI"}]]}
        self.assertEqual(_document(document)["pipeline"]["connections"], [edge])
        for invalid in (None, ["name", -1], [True], "name", [0] * 129):
            endpoint["path"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(PipelineLibraryError):
                _document(document)
