import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.compiler import compile_graph
from trail.metadata import ValidationError, variable
from trail.service import create_app
from trail.type_catalog import TYPE_PRESETS, compatibility_errors, public_types
from trail.validation import validate_pipeline
from trail.workflows import validate_registered_contracts, validate_value


def graph(source=None, target=None):
    source = source or {"type": "integer"}
    target = target or {"type": "number"}
    tasks = [
        {"id": "first", "adapter": "test.source.v1", "inputs": [], "outputs": [{"name": "result", **source}]},
        {"id": "second", "adapter": "test.sink.v1", "inputs": [{"name": "value", **target}], "outputs": [{"name": "result", "type": "object"}]},
    ]
    return {"schemaVersion": 1, "pipeline": {"id": "demo", "tasks": tasks, "connections": [{"from": {"task": "first", "output": "result"}, "to": {"task": "second", "input": "value"}}]}}


def entries(request):
    return {task["adapter"]: SimpleNamespace(inputs=task["inputs"], outputs=task["outputs"]) for task in request["pipeline"]["tasks"]}


class TypedEditorTests(unittest.TestCase):
    def test_every_searchable_preset_is_a_valid_port_and_payload_is_isolated(self):
        for preset in TYPE_PRESETS:
            with self.subTest(preset=preset["id"]):
                if preset.get("requiresItems"):
                    with self.assertRaisesRegex(ValidationError, "items"):
                        variable({"name": "value", **preset["port"]}, "port")
                    continue
                port = variable({"name": "value", **preset["port"]}, "port")
                self.assertEqual(port["type"], preset["baseType"])
        payload = public_types()
        payload["types"][0]["port"]["type"] = "bad"
        self.assertEqual(public_types()["types"][0]["port"]["type"], "string")

    def test_directional_compatibility_is_the_same_in_validation_and_compiler(self):
        cases = [
            ({"type": "integer"}, {"type": "number"}, True),
            ({"type": "number"}, {"type": "integer"}, False),
            ({"type": "argv"}, {"type": "array", "nestedSchema": {"type": "array", "items": {"type": "string"}}}, True),
            ({"type": "array", "nestedSchema": {"type": "array", "items": {"type": "string"}}}, {"type": "argv"}, False),
            ({"type": "file", "semanticType": "cube", "mediaType": "application/fits"}, {"type": "file"}, True),
            ({"type": "file"}, {"type": "file", "semanticType": "cube", "mediaType": "application/fits"}, False),
            ({"type": "file", "semanticType": "image"}, {"type": "file", "semanticType": "cube"}, False),
            ({"type": "file", "mediaType": "text/csv"}, {"type": "file", "mediaType": "application/fits"}, False),
            ({"type": "number"}, {"type": "number", "units": "deg"}, False),
            ({"type": "number", "units": "deg"}, {"type": "number", "units": "deg"}, True),
            ({"type": "object", "nestedSchema": {"x": "number"}}, {"type": "object", "nestedSchema": {"x": "string"}}, False),
            ({"type": "number", "required": False}, {"type": "number"}, False),
            ({"type": "number", "cardinality": "unknown"}, {"type": "number", "cardinality": "unknown"}, False),
            ({"type": "number"}, {"type": "number", "cardinality": "optional"}, True),
            ({"type": "any"}, {"type": "number"}, False),
        ]
        for source, target, valid in cases:
            with self.subTest(source=source, target=target):
                request = graph(source, target)
                before = copy.deepcopy(request)
                result = validate_pipeline(request, entries(request))
                self.assertEqual(result["valid"], valid)
                self.assertEqual(result["connections"][0]["compatible"], valid)
                self.assertEqual(request, before)
                if valid:
                    compile_graph(request, set(entries(request)))
                else:
                    with self.assertRaises(ValidationError):
                        compile_graph(request, set(entries(request)))

    def test_all_invalid_wires_remain_visible_including_cycle_and_duplicate(self):
        request = graph()
        request["pipeline"]["tasks"][0]["inputs"] = [{"name": "previous", "type": "object"}]
        request["pipeline"]["connections"].append({"from": {"task": "second", "output": "result"}, "to": {"task": "first", "input": "previous"}})
        request["pipeline"]["connections"].append(copy.deepcopy(request["pipeline"]["connections"][0]))
        result = validate_pipeline(request, entries(request))
        self.assertFalse(result["valid"])
        self.assertEqual([edge["index"] for edge in result["connections"]], [0, 1, 2])
        self.assertTrue(all(not edge["compatible"] for edge in result["connections"]))
        self.assertTrue(all(any(error["code"] == "cycle" for error in edge["errors"]) for edge in result["connections"]))

    def test_metadata_draft_never_claims_installed_execution(self):
        request = graph()
        self.assertFalse(validate_pipeline(request, {})["runnable"])
        installed = entries(copy.deepcopy(request))
        request["pipeline"]["tasks"][1]["outputs"][0]["semanticType"] = "fit_result"
        result = validate_pipeline(request, installed)
        self.assertTrue(result["valid"])
        self.assertFalse(result["runnable"])
        self.assertEqual(result["errors"][-1]["code"], "installed_contract_mismatch")

    def test_new_value_types_are_json_values_and_do_not_become_commands(self):
        argv = variable({"name": "args", "type": "argv"}, "port")
        validate_value(["--input", "$(touch harmless-as-data)"], argv)
        with self.assertRaises(ValidationError):
            validate_value(["--count", 2], argv)
        validate_value({"uri": "owned-artifact"}, variable({"name": "folder", "type": "directory"}, "port"))
        validate_value([1, {"key": True}], variable({"name": "payload", "type": "json"}, "port"))

    def test_malformed_constraint_fields_raise_validation_errors(self):
        for field, value in [("type", []), ("cardinality", {}), ("semanticType", []), ("mediaType", "text/html; charset=x"), ("units", {}), ("nestedSchema", [])]:
            with self.subTest(field=field), self.assertRaises(ValidationError):
                variable({"name": "value", field: value}, "port")

    def test_new_routes_require_identity_and_invalid_graph_cannot_create_job(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(root=Path(directory), token="a" * 40, start_workers=False)
            headers = {"Authorization": "Bearer " + "a" * 40, "x-candiapl-issuer": "test", "x-candiapl-subject": "owner"}
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/types").status_code, 401)
                self.assertEqual(client.post("/api/validate-pipeline", json=graph()).status_code, 401)
                self.assertEqual(len(client.get("/api/types", headers=headers).json()["types"]), len(TYPE_PRESETS))
                request = graph({"type": "string"}, {"type": "number"})
                with patch("trail.service.catalog", return_value=entries(request)):
                    result = client.post("/api/validate-pipeline", json=request, headers=headers)
                    self.assertEqual(result.status_code, 200)
                    self.assertFalse(result.json()["valid"])
                with patch("trail.workflows.catalog", return_value=entries(request)):
                    response = client.post("/api/jobs", json={**request, "slices": [{"id": "synthetic"}]}, headers=headers)
                    self.assertEqual(response.status_code, 400)
                self.assertEqual(client.get("/api/jobs", headers=headers).json()["jobs"], [])


if __name__ == "__main__":
    unittest.main()
