"""Concrete array contracts at compile, ingest, projection and Butler boundaries."""

import copy
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from trail.adapters import dispatch, dispatch_bound, unwrap_value, wrap_value
from trail.compiler import compile_graph
from trail.metadata import ValidationError, variable
from trail.projections import prepare_inputs, projection_contract
from trail.registry import Adapter
from trail.type_catalog import compatibility_errors
from trail.workflows import validate_job, validate_value
from trail.value_schema import JSON_TYPE_UNION


FIXTURE = json.loads((Path(__file__).parent / "fixtures/trail-array-parity.json").read_text())


def field(name, contract):
    return variable({"name": name, **contract}, "port")


def array(items, **extra):
    return {"type": "array", "nestedSchema": {"type": "array", "items": items}, **extra}


def number(dtype):
    return {"type": "number", "x-trail": {"dtype": dtype}}


class ArrayContractTests(unittest.TestCase):
    def test_shared_metadata_cases(self):
        for case in FIXTURE["metadata"]:
            with self.subTest(label=case["label"]):
                if case["valid"]:
                    field("value", FIXTURE["ports"][case["port"]])
                else:
                    with self.assertRaises(ValidationError):
                        field("value", FIXTURE["ports"][case["port"]])

    def test_shared_compatibility_cases(self):
        for case in FIXTURE["compatibility"]:
            with self.subTest(label=case["label"]):
                try:
                    source = field("result", FIXTURE["ports"][case["source"]])
                    target = field("value", FIXTURE["ports"][case["target"]])
                    errors = compatibility_errors(source, target)
                    self.assertEqual(not errors, case["valid"], errors)
                except ValidationError:
                    self.assertFalse(case["valid"])

    def test_shared_runtime_cases(self):
        for case in FIXTURE["runtime"]:
            with self.subTest(label=case["label"]):
                before = copy.deepcopy(case["value"])
                if case["valid"]:
                    port = field("value", FIXTURE["ports"][case["port"]])
                    validate_value(case["value"], port)
                else:
                    with self.assertRaises(ValidationError):
                        port = field("value", FIXTURE["ports"][case["port"]])
                        validate_value(case["value"], port)
                self.assertEqual(case["value"], before)

    def test_numeric_precision_checks_values_without_coercion(self):
        f32 = field("pixels", array(number("float32")))
        f64 = field("pixels", array(number("float64")))
        exact32 = struct.unpack("!f", struct.pack("!f", 0.1))[0]
        values = [0, -0.0, 0.5, exact32, 2**-149, 2**24]
        before = copy.deepcopy(values)
        validate_value(values, f32)
        self.assertEqual(values, before)
        self.assertIs(type(values[0]), int)
        self.assertEqual(math.copysign(1, values[1]), -1)
        for value in (0.1, 2**24 + 1, 2**-150, 1e100, True, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_value([value], f32)
        validate_value([2**53, 2**100, 0.1], f64)
        for value in (2**53 + 1, 10**400, True, float("inf"), float("nan")):
            with self.subTest(value=str(value)), self.assertRaises(ValidationError):
                validate_value([value], f64)

    def test_null_items_outer_nullable_and_many_are_independent(self):
        nullable_outer = field("lists", array({"type": "integer"}, nullable=True))
        validate_value(None, nullable_outer)
        with self.assertRaisesRegex(ValidationError, r"lists\[0\].*integer"):
            validate_value([None], nullable_outer)
        many = field("lists", array({"type": "integer"}, cardinality="many"))
        validate_value([[0], []], many)
        with self.assertRaisesRegex(ValidationError, r"lists\[1\]\[1\].*integer"):
            validate_value([[0], [1, False]], many)
        nullable_item = field("items", array({"type": ["integer", "null"]}))
        validate_value([None, 0], nullable_item)
        with self.assertRaises(ValidationError):
            validate_value(None, nullable_item)

    def test_structural_object_contract_is_not_lost_inside_arrays(self):
        port = field("rows", array({"type": "object", "properties": {
            "a/b.~": {"type": "array", "items": {"type": "integer"}}},
            "required": ["a/b.~"], "additionalProperties": False}))
        validate_value([{"a/b.~": [0]}], port)
        for value, text in [([{}], "missing"), ([{"a/b.~": [0], "extra": 1}], "forbidden"),
                            ([{"a/b.~": [0, False]}], r'rows\[0\]\["a/b.~"\]\[1\]')]:
            with self.subTest(value=value), self.assertRaisesRegex(ValidationError, text):
                validate_value(value, port)

    def test_malformed_dtype_and_item_schema_fail_as_metadata(self):
        bad = [array("integer"), array({"type": "number", "x-trail": {"dtype": "float16"}}),
               array({"type": "integer", "x-trail": {"dtype": "float64"}}),
               array({"type": "string", "x-trail": {"type": "file", "dtype": "float32"}}),
               array({"type": "array", "items": 42})]
        for port in bad:
            with self.subTest(port=port), self.assertRaises(ValidationError):
                field("bad", port)

    def test_advanced_schema_is_preserved_and_never_fetched_or_flattened(self):
        schema = {"type": ["integer", "string"]}
        port = field("explicitUnion", array(schema))
        self.assertEqual(port["nestedSchema"]["items"], schema)
        with self.assertRaisesRegex(ValidationError, "unsupported"):
            validate_value([1], port)
        for schema in ({"$ref": "https://example.invalid/private"}, {"type": "array", "items": [{"type": "integer"}]}):
            with self.assertRaisesRegex(ValidationError, "explicit|prefixItems|concrete"):
                field("incomplete", array(schema))

    def test_no_bare_array_hides_in_advanced_schema_containers(self):
        bare = {"type": "array"}
        for schema in ({"anyOf": [bare]}, {"allOf": [bare]}, {"oneOf": [bare]}, {"$defs": {"items": bare}},
                       {"definitions": {"items": bare}}, {"if": bare}, {"then": bare}, {"else": bare},
                       {"not": bare}, {"contains": bare}, {"patternProperties": {"x": bare}},
                       {"dependentSchemas": {"x": bare}}, {"dependencies": {"x": bare}},
                       {"unevaluatedProperties": bare}, {"unevaluatedItems": bare}, {"propertyNames": bare}):
            with self.subTest(schema=schema), self.assertRaisesRegex(ValidationError, "items"):
                field("record", {"type": "object", "nestedSchema": schema})
        field("record", {"type": "object", "nestedSchema": {"type": "object", "examples": [bare], "default": bare}})

    def test_deliberate_json_any_never_bypasses_json_or_other_constraints(self):
        for kind in ("json", "any"):
            marker = {"type": JSON_TYPE_UNION, "x-trail": {"type": kind}}
            port = field("items", array(marker))
            validate_value([0, False, None, {"deep": [1, "a"]}], port)
            for bad in ([float("nan")], [float("inf")], [object()], [(1, 2)], [{1: "nonstring"}]):
                with self.subTest(kind=kind, bad=type(bad[0]).__name__), self.assertRaises(ValidationError):
                    validate_value(bad, port)
            for changed in ({**marker, "maxItems": 3}, {**marker, "x-trail": {"type": kind, "units": "Jy"}}):
                with self.assertRaisesRegex(ValidationError, "items"):
                    field("items", array(changed))
            output = field("payload", array(marker))
            _, selected = projection_contract(output, {"task": "source", "output": "payload", "path": [0]})
            self.assertEqual(selected["type"], kind)
            self.assertEqual(selected["nestedSchema"], marker)

    def test_known_numeric_leaf_keeps_dtype_only_in_nested_schema(self):
        output = field("cube", array({"type": "array", "items": number("float32")}))
        path, selected = projection_contract(output, {"task": "first", "output": "cube", "path": [0, 0]})
        self.assertEqual(path, [0, 0])
        self.assertEqual(selected["nestedSchema"]["x-trail"]["dtype"], "float32")
        self.assertNotIn("dtype", selected)
        target = field("pixel", {"type": "number", "nestedSchema": number("float64")})
        self.assertEqual(compatibility_errors(selected, target), [])
        binding = {"connection": "cube", "source": "first.cube", "port": target, "path": path, "projection": selected}
        self.assertEqual(prepare_inputs({"cube": wrap_value([[0.5]])}, [binding]), {"pixel": 0.5})
        with self.assertRaisesRegex(ValidationError, "float32"):
            prepare_inputs({"cube": wrap_value([[0.1]])}, [binding])

    def test_ingest_and_wrap_enforce_same_recursive_type(self):
        contract = array({"type": "integer"})
        input_port, output_port = field("items", contract), field("result", contract)
        entry = Adapter("test.array.v1", lambda parameters, items: {"result": items}, "Offline array fixture", (input_port,), (output_port,))
        request = {"schemaVersion": 1, "pipeline": {"id": "arrays", "tasks": [{"id": "task", "adapter": entry.id,
                   "inputs": [input_port], "outputs": [output_port]}], "connections": [],
                   "externalInputs": [{"task": "task", "input": "items"}]},
                   "slices": [{"id": "only", "inputs": {"task": {"items": [0, 1]}}}]}
        with patch("trail.workflows.catalog", return_value={entry.id: entry}):
            validate_job(request)
            request["slices"][0]["inputs"]["task"]["items"] = [0, False]
            with self.assertRaisesRegex(ValidationError, r"items\[1\]"):
                validate_job(request)
        with self.assertRaisesRegex(ValidationError, r"result\[1\]"):
            wrap_value([0, False], output_port)

    def test_whole_source_precision_and_selected_null_constraints_remain_enforced(self):
        source = field("source", array(number("float32")))
        target = field("target", array(number("float64")))
        binding = {"connection": "root", "port": target, "projection": source, "path": [], "source": "producer.source"}
        with self.assertRaisesRegex(ValidationError, "float32"):
            prepare_inputs({"root": wrap_value([0.1])}, [binding])
        selected = field("selected", {"type": "json", "required": False, "cardinality": "optional", "nestedSchema": {"type": "integer"}})
        binding = {"connection": "root", "port": selected, "projection": selected, "path": ["key"], "source": "producer.payload"}
        with self.assertRaisesRegex(ValidationError, "integer"):
            prepare_inputs({"root": wrap_value({"key": None})}, [binding])

    def test_physical_root_and_nullable_annotation_do_not_contradict_contract(self):
        with self.assertRaisesRegex(ValidationError, "physical JSON type"):
            field("items", {"type": "array", "nestedSchema": {"type": "string"}})
        with self.assertRaisesRegex(ValidationError, "physical JSON type"):
            field("items", array({"type": ["integer", "null"], "x-trail": {"nullable": False}}))
        with self.assertRaisesRegex(ValidationError, "items"):
            field("items", {"type": "array", "nullable": True, "nestedSchema": {"type": "null"}})
        source = field("items", array({"type": "integer"}))
        target = field("target", array({"type": "integer", "x-trail": {"nullable": True}}))
        self.assertEqual(compatibility_errors(source, target), [])
        validate_value([0, None], target)

    def test_invalid_array_fails_before_callable_and_records_failed_task(self):
        port = field("value", array({"type": "integer"}))
        binding = {"connection": "source", "port": port}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TRAIL_SLICE_DIR": directory}), patch("trail.adapters.dispatch") as invoke:
            with self.assertRaisesRegex(ValidationError, r"value\[1\]"):
                dispatch_bound("test.fixture.v1", {"taskId": "consumer"}, {"source": wrap_value([0, False])}, [binding])
            invoke.assert_not_called()
            state = json.loads((Path(directory) / "consumer.state.json").read_text())
            self.assertEqual(state["status"], "failed")
            self.assertIn("value[1]", state["error"])

    def test_bad_adapter_array_output_is_not_published(self):
        output = field("result", array({"type": "integer"}))
        entry = Adapter("test.array.v1", lambda parameters: {"result": [1, False]}, "Offline fixture", (), (output,))
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TRAIL_SLICE_DIR": directory}), patch("trail.registry.catalog", return_value={entry.id: entry}):
            with self.assertRaisesRegex(ValidationError, r"result\[1\]"):
                dispatch(entry.id, {"taskId": "producer"}, {})
            state = json.loads((Path(directory) / "producer.state.json").read_text())
            self.assertEqual(state["status"], "failed")
            self.assertFalse((Path(directory) / "producer.outputs.json").exists())


class GeneratedArrayButlerTests(unittest.TestCase):
    def test_one_root_feeds_whole_typed_matrix_and_float_leaf_with_real_butler(self):
        from lsst.daf.butler import Butler, DatasetType
        from lsst.pipe.base.testUtils import makeQuantum, runTestQuantum
        root = {"matrix": [[0.5, -0.0], []], "count": 0, "labels": ["0", "2", "9007199254740993"]}
        schema = {"type": "object", "properties": {"matrix": {"type": "array", "items": {"type": "array", "items": number("float32")}}, "count": {"type": "integer"}, "labels": {"type": "array", "items": {"type": "string"}}}}
        whole = field("whole", {"type": "object"})
        matrix = field("matrix", array({"type": "array", "items": number("float64")}))
        pixel = field("pixel", {"type": "number", "nestedSchema": number("float64")})
        integers = field("integers", array({"type": "integer"}))
        seen = []
        def produce(parameters):
            return {"payload": copy.deepcopy(root)}
        def consume(parameters, whole, matrix, pixel, integers):
            seen.append(copy.deepcopy({"whole": whole, "matrix": matrix, "pixel": pixel, "integers": integers}))
            return {"result": matrix}
        first = {"id": "producer", "adapter": "test.producer.v1", "inputs": [], "outputs": [field("payload", {"type": "object", "nestedSchema": schema})]}
        second = {"id": "consumer", "adapter": "test.consumer.v1", "inputs": [whole, matrix, pixel, integers], "outputs": [field("result", array({"type": "array", "items": number("float64")}))]}
        edges = [{"from": {"task": "producer", "output": "payload", **({"path": path} if path else {})}, "to": {"task": "consumer", "input": name}, **({"conversion": {"kind": "cast", "version": 1}} if path else {})} for name, path in (("whole", []), ("matrix", ["matrix"]), ("pixel", ["matrix", 0, 0]), ("integers", ["labels"]))]
        request = {"schemaVersion": 1, "pipeline": {"id": "arrays", "tasks": [first, second], "connections": edges}}
        entries = {first["adapter"]: Adapter(first["adapter"], produce, "Fixture producer", (), tuple(first["outputs"])), second["adapter"]: Adapter(second["adapter"], consume, "Fixture consumer", tuple(second["inputs"]), tuple(second["outputs"]))}
        compiled = compile_graph(request, set(entries))
        module = types.ModuleType("generated_tasks")
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"generated_tasks": module}), patch("trail.registry.catalog", return_value=entries):
            exec(compile(compiled["source"], "generated_tasks.py", "exec"), module.__dict__)
            Butler.makeRepo(directory)
            butler = Butler.from_config(directory, run="arrays", collections=["arrays"])
            for name in ("producer_payload", "consumer_result"):
                butler.registry.registerDatasetType(DatasetType(name, dimensions=(), storageClass="StructuredDataDict", universe=butler.dimensions))
            producer, consumer = module.ProducerTask(), module.ConsumerTask()
            runTestQuantum(producer, butler, makeQuantum(producer, butler, {}, {"payload": {}}), mockRun=False)
            quantum = makeQuantum(consumer, butler, {}, {"whole": {}, "result": {}})
            self.assertEqual(sum(len(refs) for refs in quantum.inputs.values()), 1)
            with patch.object(butler, "get", wraps=butler.get) as reads, patch("trail.adapters.unwrap_value", wraps=unwrap_value) as unwrap:
                runTestQuantum(consumer, butler, quantum, mockRun=False)
                self.assertEqual((reads.call_count, unwrap.call_count), (1, 1))
            self.assertEqual(seen, [{"whole": root, "matrix": root["matrix"], "pixel": 0.5, "integers": [0, 2, 9007199254740993]}])
            self.assertEqual(unwrap_value(butler.get("consumer_result", {})), root["matrix"])
            self.assertEqual(math.copysign(1, seen[0]["matrix"][0][1]), -1)


if __name__ == "__main__":
    unittest.main()
