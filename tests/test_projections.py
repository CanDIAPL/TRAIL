"""Nested output contracts and generated wrappers; all values are offline fixtures."""

import ast
import copy
import json
from pathlib import Path
import unittest
import tempfile
import sys
import types
from unittest.mock import patch

from trail.adapters import unwrap_value, wrap_value
from trail.compiler import compile_graph
from trail.metadata import ValidationError, json_data, variable
from trail.projections import path_tokens, prepare_inputs, projection_contract, select_value
from trail.registry import Adapter, port
from trail.validation import validate_pipeline
from trail.workflows import enrich_registered_output_schemas, validate_job, validate_registered_contracts
from trail.value_schema import JSON_TYPE_UNION

JSON_ITEM = {"type": JSON_TYPE_UNION, "x-trail": {"type": "json"}}
JSON_ARRAY = {"type": "array", "items": JSON_ITEM}


ROOT = {
    "branch": {"inner": {"items": [{"score": 0, "flag": False, "nothing": None, "emptyList": [], "emptyObject": {}}]}},
    "a.b": {"a/b": {"~": {"": {"0": "literal-key", "λ": "unicode-key"}}}},
    # This is literal user data inside one envelope, not a second envelope.
    "schemaVersion": 1, "value": {"kept": True},
    "__proto__": {"constructor": {"prototype": "own JSON data"}},
}
SCHEMA = {
    "type": "object",
    "properties": {
        "branch": {"type": "object", "properties": {"inner": {"type": "object", "properties": {
            "items": {"type": "array", "items": {"type": "object", "properties": {
                "score": {"type": "integer"}, "flag": {"type": "boolean"}, "nothing": {"type": "null"},
                "emptyList": copy.deepcopy(JSON_ARRAY), "emptyObject": {"type": "object"},
            }}}
        }}}},
        "a.b": {"type": "object", "properties": {"a/b": {"type": "object", "properties": {"~": {"type": "object", "properties": {"": {"type": "object", "properties": {"0": {"type": "string"}, "λ": {"type": "string"}}}}}}}}},
        "schemaVersion": {"type": "integer"}, "value": {"type": "object", "properties": {"kept": {"type": "boolean"}}},
        "__proto__": {"type": "object", "properties": {"constructor": {"type": "object", "properties": {"prototype": {"type": "string"}}}}},
    },
}
SELECTIONS = [
    ("whole", [], "object"),
    ("subtree", ["branch", "inner"], "object"),
    ("zero", ["branch", "inner", "items", 0, "score"], "integer"),
    ("flag", ["branch", "inner", "items", 0, "flag"], "boolean"),
    ("nothing", ["branch", "inner", "items", 0, "nothing"], "json"),
    ("emptyList", ["branch", "inner", "items", 0, "emptyList"], "array"),
    ("emptyObject", ["branch", "inner", "items", 0, "emptyObject"], "object"),
    ("literalKey", ["a.b", "a/b", "~", "", "0"], "string"),
    ("unicodeKey", ["a.b", "a/b", "~", "", "λ"], "string"),
    ("envelopeValue", ["value", "kept"], "boolean"),
    ("ownKey", ["__proto__", "constructor", "prototype"], "string"),
]


def fixture():
    producer = {"id": "producer", "adapter": "test.producer.v1", "inputs": [],
                "outputs": [{"name": "payload", "type": "object", "nestedSchema": copy.deepcopy(SCHEMA)}]}
    consumer = {"id": "consumer", "adapter": "test.consumer.v1",
                "inputs": [{"name": name, "type": dtype, **({"nestedSchema": copy.deepcopy(JSON_ARRAY)} if dtype == "array" else {})} for name, _path, dtype in SELECTIONS],
                "outputs": [{"name": "summary", "type": "object"}]}
    edges = [{"from": {"task": "producer", "output": "payload", **({"path": path} if path else {})},
              "to": {"task": "consumer", "input": name}} for name, path, _dtype in SELECTIONS]
    return {"schemaVersion": 1, "pipeline": {"id": "nested", "tasks": [producer, consumer], "connections": edges}}


def compiled_fixture():
    return compile_graph(fixture(), {"test.producer.v1", "test.consumer.v1"})


class ProjectionContractTests(unittest.TestCase):
    def test_root_and_independent_deep_array_bindings_keep_one_dataset(self):
        result = compiled_fixture()
        fields = result["manifest"]["tasks"][1]["inputs"]
        self.assertEqual({field["dataset"] for field in fields}, {"producer_payload"})
        self.assertEqual(len(result["manifest"]["connections"]), len(SELECTIONS))
        self.assertEqual(result["source"].count("cT.Input("), 1)
        self.assertIn("storageClass='StructuredDataDict'", result["source"])
        self.assertEqual(result, compiled_fixture())

    def test_missing_and_malformed_paths_are_not_null_or_defaults(self):
        for path in (["missing"], ["branch", "inner", "items", 4], ["branch", 0], ["branch", "inner", "items", "0"]):
            with self.subTest(path=path), self.assertRaisesRegex(ValidationError, "Selected output.*(missing|needs)"):
                select_value(ROOT, path, label="producer.payload")
        for bad in ("branch.score", None, [True], [-1], [1.5], [None], [2**53], [{}], ["x"] * 129):
            with self.subTest(path=bad), self.assertRaises(ValidationError):
                path_tokens(bad)
        self.assertEqual(path_tokens(["", "0", 0, "a.b", "/", "~", "λ"]), ["", "0", 0, "a.b", "/", "~", "λ"])
        with self.assertRaises(ValidationError):
            select_value([1], [-1], label="root")

    def test_own_keys_only_no_attribute_or_prototype_lookup(self):
        self.assertEqual(select_value(ROOT, ["__proto__", "constructor", "prototype"], label="root"), "own JSON data")
        for path in (["__class__"], ["keys"], ["constructor"]):
            with self.assertRaises(ValidationError):
                select_value(ROOT, path, label="root")

    def test_unknown_schema_requires_declaration_and_known_cannot_be_overridden(self):
        output = variable({"name": "payload", "type": "object"}, "output")
        source = {"task": "producer", "output": "payload", "path": ["unknown", 0]}
        with self.assertRaisesRegex(ValidationError, "declare its projection type"):
            projection_contract(output, source)
        path, selected = projection_contract(output, {**source, "projection": {"type": "number"}})
        self.assertEqual(path, source["path"])
        self.assertEqual(selected["type"], "number")
        known = variable(fixture()["pipeline"]["tasks"][0]["outputs"][0], "output")
        with self.assertRaisesRegex(ValidationError, "conflicts"):
            projection_contract(known, {**source, "path": ["branch", "inner", "items", 0, "score"], "projection": {"type": "string"}})
        for schema in ({"$ref": "https://example.invalid/schema"}, {"anyOf": [{"type": "number"}, {"type": "string"}]}, {"type": ["number", "string"]}):
            output["nestedSchema"] = {"type": "object", "properties": {"unknown": schema}}
            with self.assertRaisesRegex(ValidationError, "unknown schema"):
                projection_contract(output, {**source, "path": ["unknown"]})
        with self.assertRaisesRegex(ValidationError, "whole-output"):
            projection_contract(output, {"task": "producer", "output": "payload", "path": [], "projection": {"type": "object"}})

    def test_no_parent_units_or_media_or_semantics_leak_to_children(self):
        output = variable({**fixture()["pipeline"]["tasks"][0]["outputs"][0], "units": "root-units", "mediaType": "application/json", "semanticType": "fit_result"}, "output")
        _path, selected = projection_contract(output, {"task": "producer", "output": "payload", "path": SELECTIONS[2][1]})
        self.assertFalse({"units", "mediaType", "semanticType"} & selected.keys())
        graph = fixture()
        graph["pipeline"]["tasks"][1]["inputs"][2]["units"] = "Jy"
        with self.assertRaisesRegex(ValidationError, "units"):
            compile_graph(graph, {"test.producer.v1", "test.consumer.v1"})

    def test_many_root_indexes_values_without_changing_storage(self):
        output = variable({"name": "payload", "type": "object", "cardinality": "many", "nestedSchema": {"type": "object", "properties": {"value": {"type": "number"}}}}, "output")
        _path, selected = projection_contract(output, {"task": "producer", "output": "payload", "path": [0, "value"]})
        self.assertEqual((selected["type"], selected["cardinality"]), ("number", "one"))
        with self.assertRaisesRegex(ValidationError, "object key"):
            projection_contract(output, {"task": "producer", "output": "payload", "path": ["0"]})

    def test_deep_schema_supported_with_clear_bounded_limit(self):
        value, schema, path = 0, {"type": "integer"}, []
        for _ in range(128):
            value, schema, path = {"x": value}, {"type": "object", "properties": {"x": schema}}, ["x", *path]
        json_data(value)
        output = variable({"name": "payload", "type": "object", "nestedSchema": schema}, "output")
        _, selected = projection_contract(output, {"task": "producer", "output": "payload", "path": path})
        self.assertEqual(selected["type"], "integer")
        self.assertEqual(select_value(value, path, label="root"), 0)

    def test_prefix_items_and_nullable_schema(self):
        output = variable({"name": "payload", "type": "array", "nestedSchema": {"type": "array", "prefixItems": [{"type": ["integer", "null"]}], "items": False}}, "output")
        _, selected = projection_contract(output, {"task": "producer", "output": "payload", "path": [0]})
        self.assertEqual(selected["type"], "integer")
        self.assertTrue(selected["nullable"])
        with self.assertRaisesRegex(ValidationError, "closed array"):
            projection_contract(output, {"task": "producer", "output": "payload", "path": [1]})

    def test_old_omitted_and_empty_path_are_root_bindings(self):
        output = variable({"name": "payload", "type": "object"}, "output")
        source = {"task": "producer", "output": "payload"}
        self.assertEqual(projection_contract(output, source), projection_contract(output, {**source, "path": []}))
        self.assertEqual(projection_contract(output, source)[1], output)


class ProjectionRuntimeTests(unittest.TestCase):
    def bindings(self):
        output = variable(fixture()["pipeline"]["tasks"][0]["outputs"][0], "output")
        result = []
        for name, path, dtype in SELECTIONS:
            _path, selected = projection_contract(output, {"task": "producer", "output": "payload", "path": path})
            result.append({"connection": "sharedRoot", "port": variable({"name": name, "type": dtype, **({"nestedSchema": copy.deepcopy(JSON_ARRAY)} if dtype == "array" else {})}, "input"),
                           "path": path, "projection": selected, "source": "producer.payload"})
        return result

    def test_one_unwrap_independent_values_and_no_producer_mutation(self):
        envelope = wrap_value(copy.deepcopy(ROOT))
        before = copy.deepcopy(envelope)
        with patch("trail.adapters.unwrap_value", wraps=unwrap_value) as unwrap:
            inputs = prepare_inputs({"sharedRoot": envelope}, self.bindings())
        self.assertEqual(unwrap.call_count, 1)
        for name, path, _dtype in SELECTIONS:
            self.assertEqual(inputs[name], select_value(ROOT, path, label="root"))
        self.assertIs(inputs["nothing"], None)
        self.assertIs(inputs["flag"], False)
        self.assertEqual(inputs["zero"], 0)
        inputs["subtree"]["items"][0]["score"] = 99
        self.assertEqual(inputs["whole"]["branch"]["inner"]["items"][0]["score"], 0)
        self.assertEqual(envelope, before)

    def test_nullable_is_not_optional_and_boolean_is_not_number(self):
        for value, dtype, nullable, optional, accepted in [(None, "number", False, True, False), (None, "number", True, False, True), (None, "json", False, False, True), (False, "integer", False, False, False), (0, "integer", False, False, True)]:
            field = variable({"name": "selected", "type": dtype, "nullable": nullable, "cardinality": "optional" if optional else "one"}, "input")
            binding = {"connection": "root", "port": field, "projection": field, "path": ["x"], "source": "source.payload"}
            with self.subTest(value=value, dtype=dtype, nullable=nullable, optional=optional):
                if accepted:
                    self.assertEqual(prepare_inputs({"root": wrap_value({"x": value})}, [binding])["selected"], value)
                else:
                    with self.assertRaises(ValidationError):
                        prepare_inputs({"root": wrap_value({"x": value})}, [binding])
        # Missing property never turns into optional/null/default success.
        field = variable({"name": "selected", "type": "json", "required": False, "defaultValue": 42}, "input")
        with self.assertRaisesRegex(ValidationError, r'source.payload.*\["x"\].*missing'):
            prepare_inputs({"root": wrap_value({})}, [{"connection": "root", "port": field, "projection": field, "path": ["x"], "source": "source.payload"}])

    def test_legacy_root_optional_defaults_keep_false_zero_and_null(self):
        for default in (False, 0, None, [], {}):
            field = variable({"name": "whole", "type": "json", "required": False, "defaultValue": default}, "input")
            self.assertEqual(prepare_inputs({"root": None}, [{"connection": "root", "port": field}]), {"whole": default})
        self.assertIsNone(prepare_inputs({"root": wrap_value(None)}, [{"connection": "root", "port": field}])["whole"])


class InstalledSchemaCompatibilityTests(unittest.TestCase):
    def test_shared_browser_schema_and_selector_cases_match_backend(self):
        from pathlib import Path
        from trail.integrations.silken.schemas import FIT_SCHEMA
        directory = Path(__file__).parent / "fixtures"
        self.assertEqual(json.loads((directory / "trail-fit-schema.json").read_text()), FIT_SCHEMA)
        fixture_data = json.loads((directory / "trail-output-parity.json").read_text())
        ports = copy.deepcopy(fixture_data["ports"])
        for value in ports.values():
            filename = value.pop("nestedSchemaFixture", None)
            if filename:
                value["nestedSchema"] = json.loads((directory / filename).read_text())
        for case in fixture_data["cases"]:
            with self.subTest(label=case["label"]):
                if case["valid"]:
                    output = variable(ports[case["port"]], "output")
                    _path, selected = projection_contract(output, case["source"])
                    for key, expected in case.get("expected", {}).items():
                        self.assertEqual(selected.get(key), expected)
                    for key in case.get("absent", []):
                        self.assertNotIn(key, selected)
                else:
                    with self.assertRaises(ValidationError):
                        output = variable(ports[case["port"]], "output")
                        projection_contract(output, case["source"])

    def test_old_unchanged_root_graph_and_new_known_paths_use_server_schema(self):
        from trail.integrations.silken import register
        from trail.integrations.silken.schemas import FIT_SCHEMA
        entries = {entry.id: entry for entry in register().adapters}
        # Exact historical fixture has no fit nestedSchema, unlike a graph freshly
        # generated from today's catalog. Its whole-root contract remains valid.
        from pathlib import Path
        old = json.loads((Path(__file__).parent / "fixtures/legacy-astrophot-pipeline.json").read_text())
        request = old if "pipeline" in old else {"schemaVersion": 1, "pipeline": old}
        self.assertNotIn("nestedSchema", request["pipeline"]["tasks"][1]["outputs"][0])
        compiled = compile_graph(request, set(entries))
        validate_registered_contracts(compiled["manifest"], entries)
        canonical = enrich_registered_output_schemas(request["pipeline"], entries)
        self.assertEqual(canonical["tasks"][1]["outputs"][0]["nestedSchema"], FIT_SCHEMA)
        self.assertNotIn("nestedSchema", request["pipeline"]["tasks"][1]["outputs"][0])
        # Whole fit output is itself bound to a third task, preserving the legacy
        # object contract while its server schema becomes available for selection.
        def accept(parameters, whole):
            return {"result": whole}
        sink = Adapter("test.sink.v1", accept, "Offline sink", (port("whole"),), (port("result"),))
        entries[sink.id] = sink
        task_id = request["pipeline"]["tasks"][1]["id"]
        request["pipeline"]["tasks"].append({"id": "sink", "adapter": sink.id, "inputs": list(sink.inputs), "outputs": list(sink.outputs)})
        request["pipeline"]["connections"].append({"from": {"task": task_id, "output": "fit"}, "to": {"task": "sink", "input": "whole"}})
        with patch("trail.workflows.catalog", return_value=entries):
            normalized = validate_job({**request, "slices": [{"id": "old-root-graph"}]})
        self.assertEqual(normalized["pipeline"]["tasks"][1]["outputs"][0]["nestedSchema"], FIT_SCHEMA)
        known = copy.deepcopy(request)
        known["pipeline"]["connections"][-1]["from"].update(path=["chi2_ndf"], projection={"type": "object"})
        with patch("trail.workflows.catalog", return_value=entries), self.assertRaisesRegex(ValidationError, "conflicts"):
            validate_job({**known, "slices": [{"id": "invalid-known-path"}]})
        for mutation in ({"type": "string"}, {"nestedSchema": {"type": "object", "properties": {"fabricated": {"type": "number"}}}}):
            changed = copy.deepcopy(request)
            changed["pipeline"]["tasks"][1]["outputs"][0].update(mutation)
            with patch("trail.workflows.catalog", return_value=entries), self.assertRaises(ValidationError):
                validate_job({**changed, "slices": [{"id": "changed-contract"}]})

    def test_orchard_exposes_real_typed_paths_without_changing_legacy_cube(self):
        from trail.integrations.silken import register
        from trail.integrations.silken.schemas import CUTOUT_SCHEMA

        entries = {entry.id: entry for entry in register().adapters}
        adapter = entries["candiapl.cutout.v1"]
        output = variable(adapter.outputs[0], "cube")
        for field, expected in [(["target", "ra"], ("number", "deg")),
                                (["files", 0, "width_arcsec"], ("number", "arcsec")),
                                (["files", 0, "path"], ("file", None))]:
            _, selected = projection_contract(output, {"task": "orchard", "output": "cube", "path": field})
            self.assertEqual((selected["type"], selected.get("units")), expected)
        _, fits_path = projection_contract(output, {"task": "orchard", "output": "cube", "path": ["files", 0, "path"]})
        self.assertEqual((fits_path["semanticType"], fits_path["mediaType"]), ("image", "application/fits"))
        _, raw_files = projection_contract(output, {"task": "orchard", "output": "cube", "path": ["files"]})
        self.assertEqual(raw_files["type"], "array")
        self.assertNotIn("variance", raw_files["nestedSchema"]["items"]["properties"])

        request = json.loads((Path(__file__).parent / "fixtures/legacy-astrophot-pipeline.json").read_text())
        pipeline = request.get("pipeline", request)
        self.assertNotIn("nestedSchema", pipeline["tasks"][0]["outputs"][0])
        enriched = enrich_registered_output_schemas(pipeline, entries)
        self.assertEqual(enriched["tasks"][0]["outputs"][0]["nestedSchema"], CUTOUT_SCHEMA)
        validate_registered_contracts(compile_graph({"schemaVersion": 1, "pipeline": pipeline}, set(entries))["manifest"], entries)
        self.assertNotIn("nestedSchema", pipeline["tasks"][0]["outputs"][0])

    def test_actual_fit_file_annotations_and_physical_values_agree(self):
        from trail.integrations.silken.schemas import FIT_SCHEMA
        from trail.type_catalog import compatibility_errors
        output = variable({"name": "fit", "type": "object", "nestedSchema": FIT_SCHEMA}, "fit")
        for kind, semantic, media in (("images", "image", "application/fits"), ("tables", "catalogue", "text/csv")):
            for path in (["artifacts", kind, 0], ["artifacts", kind, 0, "path"]):
                _, selected = projection_contract(output, {"task": "fitTask", "output": "fit", "path": path})
                self.assertEqual((selected["type"], selected["semanticType"], selected["mediaType"]), ("file", semantic, media))
                self.assertEqual(compatibility_errors(selected, variable({"name": "fileInput", "type": "file", "semanticType": semantic, "mediaType": media}, "input")), [])
        bad = copy.deepcopy(FIT_SCHEMA)
        bad["properties"]["chi2_ndf"]["x-trail"] = {"type": "file"}
        with self.assertRaisesRegex(ValidationError, "physical JSON type"):
            projection_contract(variable({"name": "fit", "type": "object", "nestedSchema": bad}, "fit"), {"task": "fitTask", "output": "fit", "path": ["chi2_ndf"]})


class GeneratedButlerProjectionTests(unittest.TestCase):
    """Execute the real generated Task.runQuantum against a temporary Butler."""

    def exercise(self, *, payload=None, graph=None, expected_error=None):
        from lsst.daf.butler import Butler, DatasetType
        from lsst.pipe.base import Pipeline
        from lsst.pipe.base.testUtils import makeQuantum, runTestQuantum
        graph = graph or fixture()
        result = compile_graph(graph, {"test.producer.v1", "test.consumer.v1"})
        calls = []

        def produce(parameters):
            return {"payload": copy.deepcopy(ROOT if payload is None else payload)}

        def consume(parameters, whole, subtree, zero, flag, nothing, emptyList, emptyObject, literalKey, unicodeKey, envelopeValue, ownKey):
            received = {name: value for name, value in locals().items() if name not in {"parameters", "calls"}}
            calls.append(copy.deepcopy(received))
            return {"summary": received}

        first, second = graph["pipeline"]["tasks"]
        nested_destination = any(edge["to"].get("path") for edge in graph["pipeline"]["connections"])
        if nested_destination:
            def consume(parameters, settings):
                calls.append(copy.deepcopy(settings))
                return {"summary": settings}
        entries = {
            first["adapter"]: Adapter(first["adapter"], produce, "Offline producer", (), tuple(first["outputs"])),
            second["adapter"]: Adapter(second["adapter"], consume, "Offline consumer", tuple(second["inputs"]), tuple(second["outputs"])),
        }
        validate_registered_contracts(result["manifest"], entries)
        module = types.ModuleType("generated_tasks")
        with patch.dict(sys.modules, {"generated_tasks": module}), patch("trail.registry.catalog", return_value=entries), tempfile.TemporaryDirectory() as directory:
            exec(compile(result["source"], "generated_tasks.py", "exec"), module.__dict__)
            Butler.makeRepo(directory)
            butler = Butler.from_config(directory, run="nested-test", collections=["nested-test"])
            for name in ("producer_payload", "consumer_summary"):
                butler.registry.registerDatasetType(DatasetType(name, dimensions=(), storageClass="StructuredDataDict", universe=butler.dimensions))
            pipeline = Pipeline.fromString(result["pipelineYaml"]).to_graph()
            pipeline.resolve(butler.registry)
            self.assertEqual(pipeline.dataset_types["producer_payload"].dataset_type.storageClass_name, "StructuredDataDict")
            producer, consumer = module.ProducerTask(), module.ConsumerTask()
            consumer_connections = consumer.config.ConnectionsClass(config=consumer.config)
            input_alias = "trailFieldSource1" if nested_destination else "whole"
            self.assertEqual(consumer_connections.inputs, {input_alias})
            connection = getattr(consumer_connections, input_alias)
            self.assertEqual(connection.storageClass, "StructuredDataDict")
            self.assertFalse(connection.multiple)
            producer_quantum = makeQuantum(producer, butler, {}, {"payload": {}})
            if payload is not None and expected_error:
                # A legacy persisted envelope can predate recursive producer
                # checks. It must still fail at the consuming input boundary.
                ref = next(iter(producer_quantum.outputs.values()))[0]
                butler.put(wrap_value(payload), ref)
            else:
                runTestQuantum(producer, butler, producer_quantum, mockRun=False)
            quantum = makeQuantum(consumer, butler, {}, {input_alias: {}, "summary": {}})
            self.assertEqual(sum(len(refs) for refs in quantum.inputs.values()), 1)
            with patch.object(butler, "get", wraps=butler.get) as reads, patch("trail.adapters.unwrap_value", wraps=unwrap_value) as unwrap:
                if expected_error:
                    with self.assertRaisesRegex(ValidationError, expected_error):
                        runTestQuantum(consumer, butler, quantum, mockRun=False)
                    self.assertEqual(calls, [])
                else:
                    runTestQuantum(consumer, butler, quantum, mockRun=False)
                self.assertEqual(reads.call_count, 1)
                self.assertEqual(unwrap.call_count, 1)
            self.assertEqual(unwrap_value(butler.get("producer_payload", {})), ROOT if payload is None else payload)
            if not expected_error:
                stored = unwrap_value(butler.get("consumer_summary", {}))
                self.assertEqual(len(calls), 1)
                self.assertEqual(stored, calls[0])
                return stored

    def test_generated_full_root_and_many_independent_paths_execute_one_real_quantum(self):
        stored = self.exercise()
        for name, path, _dtype in SELECTIONS:
            self.assertEqual(stored[name], select_value(ROOT, path, label="root"))
        self.assertIs(stored["flag"], False)
        self.assertIs(stored["nothing"], None)

    def test_generated_nested_destination_delivers_only_the_selected_data_in_one_real_quantum(self):
        stored = self.exercise(graph=DestinationProjectionTests.make_graph())
        self.assertEqual(stored, {"subset": ROOT["branch"]["inner"], "count": 0,
                                  "a/b": {"~": {"0": "literal-key"}}, "scores": [0]})

    def test_generated_missing_path_fails_before_adapter_without_default(self):
        graph = fixture()
        graph["pipeline"]["connections"][2]["from"].update(path=["missing", 0], projection={"type": "integer"})
        self.exercise(graph=graph, expected_error=r'producer.payload.*\["missing"\].*missing')

    def test_generated_wrong_primitive_fails_before_adapter(self):
        payload = copy.deepcopy(ROOT)
        payload["branch"]["inner"]["items"][0]["score"] = False
        self.exercise(payload=payload, expected_error="integer type")


if __name__ == "__main__":
    unittest.main()


class DestinationProjectionTests(unittest.TestCase):
    def test_assembly_preflight_matches_editor_fixture_and_direct_run(self):
        fixture_path = Path(__file__).parent / "fixtures" / "trail-destination-assembly.json"
        config = json.loads(fixture_path.read_text(encoding="utf8"))
        row_schema = config["schema"]["properties"]["rows"]
        for case in config["cases"]:
            with self.subTest(case=case["name"]):
                producer = {
                    "id": "producer", "adapter": "test.producer.v1", "inputs": [],
                    "outputs": [{"name": "count", "type": "integer"},
                                {"name": "rows", "type": "array", "nestedSchema": row_schema},
                                {"name": "record", "type": "object", "nestedSchema": config["schema"]}],
                }
                port_settings = {"name": "settings", "type": "object", "nestedSchema": config["schema"]}
                if "defaultValue" in case:
                    port_settings["defaultValue"] = case["defaultValue"]
                consumer = {"id": "consumer", "adapter": "test.consumer.v1", "inputs": [port_settings],
                            "outputs": [{"name": "summary", "type": "object"}]}
                edges = [
                    {"from": {"task": "producer", "output": "count" if len(path) > 1 or path == ["gain"] else "rows" if path else "record"},
                     "to": {"task": "consumer", "input": "settings", "path": path}}
                    for path in case["paths"]
                ]
                pipeline = {"id": "assembly", "tasks": [producer, consumer], "connections": edges}
                request = {"schemaVersion": 1, "pipeline": pipeline}
                entries = {task["adapter"]: Adapter(task["adapter"], lambda **_: {}, "Offline fixture", tuple(task["inputs"]), tuple(task["outputs"]))
                           for task in (producer, consumer)}
                result = validate_pipeline(request, entries)
                self.assertTrue(result["valid"], result["errors"])
                self.assertTrue(all(edge["compatible"] for edge in result["connections"]), result["connections"])
                self.assertEqual(result["runnable"], not case["issue"], result["errors"])
                with patch("trail.workflows.catalog", return_value=entries):
                    if case["issue"]:
                        issue, = result["errors"]
                        self.assertEqual([issue["code"], issue["path"]], case["issue"])
                        self.assertEqual((issue["task"], issue["port"]), ("consumer", "settings"))
                        with self.assertRaises(ValidationError) as err:
                            validate_job({**request, "slices": [{"id": "only"}]})
                        self.assertEqual(str(err.exception), issue["message"])
                    else:
                        self.assertEqual(result["errors"], [])
                        self.assertEqual(len(validate_job({**request, "slices": [{"id": "only"}]})["slices"]), 1)


    @staticmethod
    def make_graph():
        graph = fixture()
        graph["pipeline"]["tasks"][1]["inputs"] = [{
            "name": "settings", "type": "object", "nestedSchema": {
                "type": "object", "required": ["subset", "count"], "properties": {
                    "subset": SCHEMA["properties"]["branch"]["properties"]["inner"],
                    "count": {"type": "integer"},
                    "a/b": {"type": "object", "properties": {"~": {"type": "object", "properties": {"0": {"type": "string"}}}}},
                    "scores": {"type": "array", "items": {"type": "integer"}},
                },
            },
        }]
        graph["pipeline"]["connections"] = [
            {"from": {"task": "producer", "output": "payload", "path": old}, "to": {"task": "consumer", "input": "settings", "path": new}}
            for old, new in [
                (["branch", "inner"], ["subset"]),
                (["branch", "inner", "items", 0, "score"], ["count"]),
                (["a.b", "a/b", "~", "", "0"], ["a/b", "~", "0"]),
                (["branch", "inner", "items", 0, "score"], ["scores", 0]),
            ]
        ]
        return graph

    @staticmethod
    def compile(graph):
        return compile_graph(graph, {"test.producer.v1", "test.consumer.v1"})

    def test_disjoint_paths_project_exact_subset_into_one_structured_argument(self):
        graph = self.make_graph()
        compiled = self.compile(graph)
        self.assertEqual(compiled["source"].count("cT.Input("), 1)
        self.assertEqual(compiled["manifest"]["connections"], graph["pipeline"]["connections"])
        generated = ast.parse(compiled["source"])
        call = next(node for node in ast.walk(generated) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "dispatch_bound"
                    and ast.literal_eval(node.args[0]) == "test.consumer.v1")
        bindings = json.loads(ast.literal_eval(call.args[3].args[0]))
        alias, = {binding["connection"] for binding in bindings}
        result = prepare_inputs({alias: wrap_value(ROOT)}, list(reversed(bindings)))
        self.assertEqual(result, {"settings": {"subset": ROOT["branch"]["inner"], "count": 0,
                                             "a/b": {"~": {"0": "literal-key"}}, "scores": [0]}})
        self.assertNotIn("schemaVersion", result["settings"])
        with self.assertRaisesRegex(ValidationError, "has no source dataset"):
            prepare_inputs({alias: None}, bindings)
        with self.assertRaisesRegex(ValidationError, "sparse array"):
            prepare_inputs({alias: wrap_value(ROOT)}, [*bindings[:-1], {**bindings[-1], "targetPath": ["scores", 2]}])
        with self.assertRaises(ValidationError):
            prepare_inputs({alias: wrap_value(ROOT)}, bindings[1:])

    def test_separate_output_datasets_assemble_one_argument_and_root_run_input_is_exclusive(self):
        graph = self.make_graph()
        producer, consumer = graph["pipeline"]["tasks"]
        producer["outputs"].append({"name": "otherCount", "type": "integer"})
        graph["pipeline"]["connections"][1]["from"] = {"task": "producer", "output": "otherCount"}
        compiled = self.compile(graph)
        self.assertEqual(compiled["source"].count("cT.Input("), 2)
        generated = ast.parse(compiled["source"])
        call = next(node for node in ast.walk(generated) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "dispatch_bound"
                    and ast.literal_eval(node.args[0]) == "test.consumer.v1")
        bindings = json.loads(ast.literal_eval(call.args[3].args[0]))
        alias = {binding["dataset"]: binding["connection"] for binding in bindings}
        self.assertEqual(len(set(alias.values())), 2)
        result = prepare_inputs({alias["producer_payload"]: wrap_value(ROOT), alias["producer_otherCount"]: wrap_value(9)}, bindings)
        self.assertEqual(result["settings"], {"subset": ROOT["branch"]["inner"], "count": 9,
                                              "a/b": {"~": {"0": "literal-key"}}, "scores": [0]})
        graph["pipeline"]["externalInputs"] = [{"task": "consumer", "input": "settings"}]
        with self.assertRaisesRegex(ValidationError, "External input is duplicate, connected"):
            self.compile(graph)

    def test_overlapping_ancestor_and_declared_paths_and_type_errors(self):
        graph = self.make_graph()
        edges = graph["pipeline"]["connections"]
        edges.append({**edges[1], "to": {"task": "consumer", "input": "settings", "path": ["subset", "items", 0, "score"]}})
        with self.assertRaisesRegex(ValidationError, "overlap"):
            self.compile(graph)
        edges.pop()
        for path in (["missing"], ["scores", "*"], ["a/b", "~", 0]):
            with self.subTest(path=path), self.assertRaisesRegex(ValidationError, "declared path"):
                edges[1]["to"]["path"] = path
                self.compile(graph)
        edges[1]["to"]["path"] = ["a/b", "~", "0"]
        edges.pop(2)
        with self.assertRaises(ValidationError):
            self.compile(graph)
