"""Explicit edge casts, numeric acknowledgements, and ordinary task failures."""

import copy
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from trail.adapters import dispatch_bound, wrap_value
from trail.compiler import compile_graph
from trail.conversions import connection_diagnostics, conversion_offer, convert_value, validate_numeric_passthrough
from trail.metadata import ValidationError, variable
from trail.projections import prepare_inputs
from trail.registry import Adapter
from trail.validation import validate_pipeline


def field(kind, *, name="value", dtype=None, items=None, **extra):
    raw = {"name": name, "type": kind, **extra}
    if items is not None:
        raw["nestedSchema"] = {"type": "array", "items": items}
    elif dtype:
        raw["nestedSchema"] = {"type": "number", "x-trail": {"dtype": dtype}}
    return variable(raw, "Test port")


def cast(value, source, target):
    return convert_value(value, source, target, conversion_offer(source, target)["descriptor"])


def graph(source, target, **flags):
    return {"schemaVersion": 1, "pipeline": {
        "id": "conversion", "tasks": [
            {"id": "producer", "adapter": "test.producer.v1", "inputs": [], "outputs": [{**source, "name": "result"}]},
            {"id": "consumer", "adapter": "test.consumer.v1", "inputs": [{**target, "name": "value"}],
             "outputs": [{"name": "summary", "type": "object"}]},
        ], "connections": [{"from": {"task": "producer", "output": "result"},
                             "to": {"task": "consumer", "input": "value"}, **flags}],
    }}


class DeclaredConversionTests(unittest.TestCase):
    def test_numeric_differences_require_an_explicit_choice(self):
        cases = [
            (field("integer"), field("number")),
            (field("number"), field("integer")),
            (field("number", dtype="float32"), field("number", dtype="float64")),
            (field("number", dtype="float64"), field("number", dtype="float32")),
            (field("number"), field("number", dtype="float64")),
            (field("number", dtype="float32"), field("number")),
        ]
        for source, target in cases:
            with self.subTest(source=source, target=target):
                offer = conversion_offer(source, target)
                self.assertTrue(offer["available"])
                self.assertTrue(offer["numericOnly"])
                missing = connection_diagnostics(source, target)
                self.assertEqual(missing["status"], "warning")
                self.assertFalse(missing["compatible"])
                accepted = connection_diagnostics(source, target, {"conversion": offer["descriptor"]})
                self.assertTrue(accepted["compatible"])
                self.assertEqual(accepted["status"], "compatible")
                declined = connection_diagnostics(source, target, {"allowNumericMismatch": True})
                self.assertTrue(declined["compatible"])
                self.assertEqual(declined["status"], "warning")

    def test_declared_numeric_difference_keeps_a_shared_integer_representation(self):
        constrained = field("number", nestedSchema={"type": "integer"})
        integer = field("integer")
        for source, target in ((constrained, integer), (integer, constrained)):
            offer = conversion_offer(source, target)
            self.assertTrue(offer["available"])
            self.assertTrue(offer["numericOnly"])
            self.assertFalse(offer["requiresTruncation"])
            self.assertEqual(offer["descriptor"], {"kind": "cast", "version": 1})
            self.assertEqual(connection_diagnostics(source, target)["status"], "warning")
            value = cast(2**100 + 1, source, target)
            self.assertEqual(value, 2**100 + 1)
            self.assertIs(type(value), int)

    def test_declared_string_conversion_needs_no_sample_values(self):
        source = field("array", items={"type": "string"}, defaultValue=["bad"])
        target = field("array", items={"type": "integer"})
        offer = conversion_offer(source, target)
        self.assertTrue(offer["available"])
        self.assertFalse(offer["numericOnly"])
        self.assertFalse(connection_diagnostics(source, target)["compatible"])
        self.assertFalse(connection_diagnostics(source, target, {"allowNumericMismatch": True})["compatible"])
        diagnostics = connection_diagnostics(source, target, {"conversion": offer["descriptor"]})
        self.assertTrue(diagnostics["compatible"])
        self.assertEqual(diagnostics["status"], "compatible")
        self.assertNotIn("valueStatus", diagnostics)

    def test_descriptor_is_versioned_inert_and_exact(self):
        source, target = field("number"), field("integer")
        correct = {"kind": "cast", "version": 1, "rounding": "truncate"}
        for bad in (None, [], {}, {"kind": "cast", "version": 1},
                    {**correct, "version": True}, {**correct, "callable": "os.system"},
                    {**correct, "rounding": "round"}):
            with self.subTest(bad=bad):
                self.assertFalse(connection_diagnostics(source, target, {"conversion": bad})["compatible"])
        self.assertFalse(connection_diagnostics(source, target, {"conversion": correct, "allowNumericMismatch": True})["compatible"])
        self.assertFalse(connection_diagnostics(source, target, {"allowNumericMismatch": False})["compatible"])
        exact = field("integer")
        self.assertFalse(connection_diagnostics(exact, exact, {"conversion": {"kind": "cast", "version": 1}})["compatible"])

    def test_non_type_contracts_never_gain_a_cast_bypass(self):
        base = field("array", items={"type": "integer"})
        number = field("array", items={"type": "number"})
        cases = [
            ({**base, "units": "m"}, {**number, "units": "s"}),
            ({**base, "nullable": True}, number),
            ({**base, "cardinality": "many"}, number),
            ({**base, "required": False}, number),
            (base, {**number, "semanticType": "spectrum"}),
            (base, {**number, "mediaType": "application/json"}),
            (base, field("array", items={"type": "array", "items": {"type": "number"}})),
            (field("file"), field("string")),
            (field("object"), field("string")),
            (field("array", items={"type": "integer", "units": "m"}),
             field("array", items={"type": "number", "units": "s"})),
            (field("array", items={"type": "integer", "x-trail": {"type": "file"}}),
             field("array", items={"type": "number", "x-trail": {"type": "directory"}})),
        ]
        for source, target in cases:
            with self.subTest(source=source, target=target):
                self.assertFalse(conversion_offer(source, target)["available"])

    def test_canonical_type_annotations_follow_the_converted_primitive(self):
        for source_annotation, target_annotation in [
                ({"type": "string"}, {"type": "integer"}),
                ({"type": "string"}, {}),
                ({}, {"type": "integer"})]:
            source = field("array", items={"type": "string", "x-trail": source_annotation})
            target = field("array", items={"type": "integer", "x-trail": target_annotation})
            self.assertTrue(conversion_offer(source, target)["available"])
            self.assertEqual(cast(["1", "2"], source, target), [1, 2])
        source = field("array", items={"type": "string", "x-trail": {"type": "string"}})
        target = field("array", items={"type": "number", "x-trail": {"type": "number", "dtype": "float32"}})
        self.assertTrue(conversion_offer(source, target)["available"])
        self.assertEqual(cast(["0.5"], source, target), [0.5])
        for marker in ("file", "directory", "table", "argv", "json", "any"):
            source = field("array", items={"type": "string", "x-trail": {"type": marker}})
            self.assertFalse(conversion_offer(source, field("array", items={"type": "integer"}))["available"])

    def test_array_representation_markers_do_not_become_generic_casts(self):
        target = field("array", items={"type": "integer"})
        for marker in ("table", "argv", "file"):
            source = field("array", nestedSchema={"type": "array", "x-trail": {"type": marker}, "items": {"type": "string"}})
            self.assertFalse(conversion_offer(source, target)["available"])
        source = field("array", items={"type": "string"})
        target = field("array", nestedSchema={"type": "array", "x-trail": {"type": "array"}, "items": {"type": "integer"}})
        self.assertEqual(cast(["1"], source, target), [1])

    def test_boolean_casts_are_explicit_and_not_numeric_opt_out(self):
        for source, target in [(field("boolean"), field("integer")), (field("number"), field("boolean"))]:
            self.assertTrue(conversion_offer(source, target)["available"])
            self.assertFalse(conversion_offer(source, target)["numericOnly"])
            self.assertFalse(connection_diagnostics(source, target, {"allowNumericMismatch": True})["compatible"])
        self.assertEqual(cast([True, False], field("array", items={"type": "boolean"}),
                              field("array", items={"type": "integer"})), [1, 0])
        self.assertEqual(cast([0, -0.0, -2.5, 10**100], field("array", items={"type": "number"}),
                              field("array", items={"type": "boolean"})), [False, False, True, True])
        self.assertEqual(cast(True, field("boolean"), field("string")), "true")
        self.assertEqual(cast("false", field("string"), field("boolean")), False)
        for value in ("False", " true ", "1", ""):
            with self.assertRaises(ValidationError):
                cast(value, field("string"), field("boolean"))


class ConversionExecutionTests(unittest.TestCase):
    def test_numeric_strings_use_full_exact_decimal_parsing(self):
        source, target = field("array", items={"type": "string"}), field("array", items={"type": "integer"})
        self.assertEqual(cast(["001", "-2", "+3", "1.00", "2e3", " .0 ", "0e99999999"], source, target),
                         [1, -2, 3, 1, 2000, 0, 0])
        for bad in ("", " ", "1x", "1_000", "0x10", "NaN", "Infinity", "1.5", "1e-1", "1e999999999"):
            with self.subTest(value=bad), self.assertRaises(ValidationError):
                cast(["1", bad], source, target)
        floats = cast(["1", " -2.5e2 ", ".5", "3."], source, field("array", items={"type": "number"}))
        self.assertEqual(floats, [1.0, -250.0, 0.5, 3.0])
        self.assertTrue(all(type(value) is float for value in floats))

    def test_all_array_elements_are_cast_or_the_task_fails(self):
        source, target = field("array", items={"type": "string"}), field("array", items={"type": "number"})
        values = ["1"] * 9999 + ["not-a-number"]
        with self.assertRaisesRegex(ValidationError, r"\$\[9999\]"):
            cast(values, source, target)
        self.assertEqual(values[-1], "not-a-number")

    def test_integer_precision_does_not_wrap_or_use_float_intermediates(self):
        values = [2**53 + 1, 2**63 - 1, 2**63, -(2**63) - 1, 10**100]
        source, target = field("array", items={"type": "string"}), field("array", items={"type": "integer"})
        self.assertEqual(cast([str(value) for value in values], source, target), values)
        self.assertEqual(cast("9.007199254740993e15", field("string"), field("integer")), 2**53 + 1)
        self.assertEqual(cast(values, target, source), [str(value) for value in values])
        self.assertEqual(cast("0" * 5000, field("string"), field("integer")), 0)
        self.assertEqual(cast("1e4299", field("string"), field("integer")), 10**4299)
        with self.assertRaisesRegex(ValidationError, "4300"):
            cast("1e4300", field("string"), field("integer"))

    def test_fractional_truncation_and_large_floats(self):
        source, target = field("array", items={"type": "number"}), field("array", items={"type": "integer"})
        values = [1.9, -1.9, 0.0, -0.0, float(2**63), -float(2**63), 1e100, 2**100 + 1]
        self.assertEqual(cast(values, source, target), [1, -1, 0, 0, 2**63, -(2**63), int(1e100), 2**100 + 1])
        self.assertEqual(values[:2], [1.9, -1.9])
        self.assertTrue(conversion_offer(source, target)["requiresTruncation"])

    def test_float32_casts_round_explicitly_and_reject_nonfinite_or_range_errors(self):
        source = field("array", items={"type": "number"})
        target = field("array", items={"type": "number", "x-trail": {"dtype": "float32"}})
        result = cast([0.1, 2**24 + 1, -0.0, 1e-100], source, target)
        self.assertEqual(result, np.asarray([0.1, 2**24 + 1, -0.0, 1e-100], dtype=np.float32).tolist())
        self.assertEqual(math.copysign(1, result[2]), -1)
        for value in (float("nan"), float("inf"), 1e100, 10**400, float(np.finfo(np.float32).max) * (1 + 1e-8)):
            with self.subTest(value=type(value).__name__), self.assertRaises(ValidationError):
                cast([value], source, target)
        with self.assertRaises(ValidationError):
            cast("1e999", field("string"), field("number"))

    def test_ragged_nested_arrays_empty_arrays_and_nullable_leaves_keep_shape(self):
        source = field("array", items={"type": "array", "items": {"type": ["string", "null"]}})
        target = field("array", items={"type": "array", "items": {"type": ["integer", "null"]}})
        values = [["1", None], [], ["2", "3", "4"]]
        before = copy.deepcopy(values)
        self.assertEqual(cast(values, source, target), [[1, None], [], [2, 3, 4]])
        self.assertEqual(values, before)
        self.assertEqual(cast([], source, target), [])
        self.assertEqual(cast([[], []], source, target), [[], []])
        self.assertEqual(cast([values, []], {**source, "cardinality": "many"},
                              {**target, "cardinality": "many"}), [[[1, None], [], [2, 3, 4]], []])
        self.assertIsNone(cast(None, {**source, "nullable": True}, {**target, "nullable": True}))

    def test_flat_nullable_fast_path_preserves_positions_and_failure_locations(self):
        source = field("array", items={"type": ["string", "null"]})
        target = field("array", items={"type": ["integer", "null"]})
        self.assertEqual(cast([None, "1", None, "2"], source, target), [None, 1, None, 2])
        self.assertEqual(cast([None, None], source, target), [None, None])
        with self.assertRaisesRegex(ValidationError, r"\$\[3\]"):
            cast([None, "1", None, "bad"], source, target)
        source, target = field("string", cardinality="many"), field("integer", cardinality="many")
        self.assertEqual(cast(["1", "2"], source, target), [1, 2])

    def test_numeric_passthrough_does_not_round_truncate_or_mutate(self):
        values = [0.1, 2**24 + 1, -3.9]
        target = field("array", items={"type": "number", "x-trail": {"dtype": "float32"}})
        before = copy.deepcopy(values)
        validate_numeric_passthrough(values, target)
        self.assertEqual(values, before)
        validate_numeric_passthrough(values, field("array", items={"type": "integer"}))
        for bad in ([True], ["1"], [None], [float("inf")], [1e100]):
            with self.subTest(value=bad), self.assertRaises(ValidationError):
                validate_numeric_passthrough(bad, target)


class ConversionBindingTests(unittest.TestCase):
    def test_compiler_preserves_versioned_edge_and_validation_plan(self):
        source, target = field("array", items={"type": "string"}), field("array", items={"type": "integer"})
        descriptor = conversion_offer(source, target)["descriptor"]
        request = graph(source, target, conversion=descriptor)
        allowed = {"test.producer.v1", "test.consumer.v1"}
        compiled = compile_graph(request, allowed)
        self.assertEqual(compiled["manifest"]["connections"], request["pipeline"]["connections"])
        self.assertIn('"conversion": {"kind": "cast", "version": 1}', compiled["source"])
        self.assertEqual(compiled, compile_graph(request, allowed))
        def produce(parameters): return {"result": ["1"]}
        def consume(parameters, value): return {"summary": {}}
        entries = {
            "test.producer.v1": Adapter("test.producer.v1", produce, "", (), ({**source, "name": "result"},)),
            "test.consumer.v1": Adapter("test.consumer.v1", consume, "", ({**target, "name": "value"},), (field("object", name="summary"),)),
        }
        result = validate_pipeline(request, entries)
        self.assertTrue(result["valid"])
        self.assertTrue(result["runnable"])
        self.assertEqual(result["connections"][0]["status"], "compatible")
        self.assertTrue(result["connections"][0]["offer"]["available"])
        for flags in ({}, {"conversion": {**descriptor, "import": "os"}}, {"extra": 1}):
            with self.subTest(flags=flags), self.assertRaises(ValidationError):
                compile_graph(graph(source, target, **flags), allowed)

    def test_missing_optional_source_keeps_the_destination_default(self):
        source = field("number", cardinality="optional", required=False)
        target = field("integer", cardinality="optional", required=False, defaultValue=7)
        binding = {"connection": "root", "source": "producer.result", "path": [], "projection": source,
                   "port": target, "conversion": conversion_offer(source, target)["descriptor"]}
        self.assertEqual(prepare_inputs({"root": None}, [binding]), {"value": 7})
        binding["port"] = {**target, "defaultValue": "invalid"}
        with self.assertRaises(ValidationError):
            prepare_inputs({"root": None}, [binding])

    def test_projected_conversion_and_fan_out_are_isolated(self):
        source, target = field("array", items={"type": "string"}), field("array", items={"type": "integer"})
        root = {"values": ["1", "2"]}
        converted = {**target, "name": "converted"}
        original = {**source, "name": "original"}
        binding = {"connection": "shared", "source": "producer.result", "path": ["values"], "projection": source}
        inputs = prepare_inputs({"shared": wrap_value(root)}, [
            {**binding, "port": converted, "conversion": conversion_offer(source, target)["descriptor"]},
            {**binding, "port": original},
        ])
        self.assertEqual(inputs, {"converted": [1, 2], "original": ["1", "2"]})
        inputs["converted"][0] = 100
        inputs["original"][1] = "changed"
        self.assertEqual(root, {"values": ["1", "2"]})

    def test_dispatch_applies_acknowledgement_and_records_ordinary_cast_failure(self):
        source, target = field("number"), field("integer")
        received = []
        def consume(parameters, value):
            received.append(value)
            return {"summary": {"value": value}}
        adapter = Adapter("test.consumer.v1", consume, "", (target,), (field("object", name="summary"),))
        binding = {"connection": "root", "source": "producer.result", "path": [], "projection": source,
                   "port": target, "allowNumericMismatch": True}
        with patch("trail.registry.catalog", return_value={adapter.id: adapter}):
            dispatch_bound(adapter.id, {}, {"root": wrap_value(1.9)}, [binding])
        self.assertEqual(received, [1.9])
        self.assertIs(type(received[0]), float)
        source = field("array", items={"type": "string"})
        target = field("array", items={"type": "integer"})
        binding = {"connection": "root", "source": "producer.result", "path": [], "projection": source,
                   "port": target, "conversion": conversion_offer(source, target)["descriptor"]}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TRAIL_SLICE_DIR": directory}):
            with self.assertRaisesRegex(ValidationError, "Type conversion"):
                dispatch_bound(adapter.id, {"taskId": "consumer"}, {"root": wrap_value(["1", "bad"])}, [binding])
            state = json.loads((Path(directory) / "consumer.state.json").read_text())
            self.assertEqual(state["status"], "failed")
            self.assertIn("Type conversion", state["error"])
            self.assertNotIn("connectionChecks", state)
        self.assertEqual(received, [1.9])


if __name__ == "__main__":
    unittest.main()
