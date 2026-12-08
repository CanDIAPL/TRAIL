"""Scientific contracts protect actual values and installed adapter boundaries."""
import copy
import os
import unittest
from unittest.mock import patch

from trail.metadata import ValidationError, variable
from trail.projections import projection_contract
from trail.scientific_contracts import (ScientificContractError, canonical_unit,
    check_file_schema, file_schema_compatibility_error, headless_interface_issues, node_file_schema, recognized_file_format)
from trail.type_catalog import compatibility_errors
from trail.value_schema import SchemaError, check_schema, schema_compatibility_error, validate_schema_value


def fits(units="Jy"):
    return {"schemaVersion": 1, "format": "fits", "hdus": [{"selector": {"name": "SCI"}, "kind": "image",
        "data": {"dtype": "float64", "shape": [33, 33], **({"units": units} if units is not None else {})},
        "header": {"type": "object", "properties": {"CALIBRATED": {"type": "boolean", "const": True}}, "required": ["CALIBRATED"]}}]}


class ScientificContractTests(unittest.TestCase):
    def test_unknown_is_never_dimensionless_and_scaled_units_need_conversion(self):
        for unit in (None, "", "unknown", "none", "n/a", "?", "not applicable", "not-applicable", "Jy\x7f", "x" * 65):
            self.assertIsNone(canonical_unit(unit))
        self.assertEqual(canonical_unit("x" * 64), "x" * 64)
        self.assertEqual(canonical_unit("dimensionless"), "1")
        self.assertEqual(canonical_unit("Jansky"), "Jy")
        self.assertEqual(canonical_unit("solar mass"), "solMass")
        source = variable({"name": "flux", "type": "number", "units": "mJy"}, "source")
        destination = variable({"name": "flux", "type": "number", "units": "Jy"}, "input")
        self.assertTrue(any(error["code"] == "units_mismatch" for error in compatibility_errors(source, destination)))

    def test_numeric_constants_and_file_recognition_match_publication_rules(self):
        for schema in ({"const": 1}, {"enum": [1, 2]}, {"enum": [True, 1]}):
            port = {"name": "config", "type": "object", "nestedSchema": {"type": "object", "properties": {"threshold": schema}}}
            self.assertTrue(any(issue["path"].endswith("threshold.units") for issue in headless_interface_issues([port], [])))
        self.assertEqual(headless_interface_issues([{"name": "flag", "type": "boolean", "nestedSchema": {"const": True}}], []), [])
        for port, format_ in (({"type": "file", "mediaType": "Application/FITS; version=4"}, "fits"), ({"type": "file", "semanticType": "science_hdf5_cube"}, "hdf5")):
            self.assertEqual(recognized_file_format(port), format_)
            self.assertTrue(any(issue["code"] == "file_structure_missing" for issue in headless_interface_issues([port], [])))
        self.assertIsNone(recognized_file_format({"type": "object", "mediaType": "application/fits"}))
        nested = {"name": "file", "type": "object", "nestedSchema": {"type": "object", "x-trail": {"type": "file", "semanticType": "fits_cube"}}}
        self.assertTrue(any(issue["code"] == "file_structure_missing" for issue in headless_interface_issues([nested], [])))
        del nested["nestedSchema"]["x-trail"]["type"]
        self.assertEqual(headless_interface_issues([nested], []), [])
        invalid = fits("Jy\x7f")
        with self.assertRaises(ScientificContractError):
            check_file_schema(invalid)

    def test_units_inherit_through_arrays_but_not_object_fields(self):
        array = {"name": "samples", "type": "array", "units": "pc", "nestedSchema": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}}
        self.assertEqual(headless_interface_issues([array], []), [])
        array["nestedSchema"]["items"] = {"type": "object", "properties": {"mass": {"type": "number"}}}
        self.assertTrue(any(issue["path"].endswith("mass.units") for issue in headless_interface_issues([array], [])))
        self.assertEqual(headless_interface_issues([{"name": "flux", "type": "number", "nestedSchema": {"type": "number", "units": "Jy"}}], []), [])

    def test_numeric_array_projection_keeps_units_without_inventing_object_units(self):
        port = variable({"name": "samples", "type": "array", "units": "Jy", "nestedSchema": {"type": "array", "items": {"type": "number"}}}, "array")
        _, projected = projection_contract(port, {"task": "source", "output": "samples", "path": [0]})
        self.assertEqual(projected["units"], "Jy")
        port["nestedSchema"]["items"] = {"type": "object", "properties": {"mass": {"type": "number"}}}
        _, projected = projection_contract(port, {"task": "source", "output": "samples", "path": [0, "mass"]})
        self.assertNotIn("units", projected)

    def test_binary_payload_units_and_structure_are_required_for_new_headless_claims(self):
        port = {"name": "image", "type": "file", "mediaType": "application/fits"}
        self.assertEqual(headless_interface_issues([port], [])[0]["code"], "file_structure_missing")
        port["fileSchema"] = fits(None)
        self.assertTrue(any(issue["code"] == "units_missing" for issue in headless_interface_issues([port], [])))
        with self.assertRaises(ScientificContractError):
            check_file_schema(port["fileSchema"], require_units=True)
        port["fileSchema"] = fits("Jy")
        self.assertEqual(headless_interface_issues([port], []), [])

    def test_fixed_booleans_choices_and_bounds_validate_values_without_coercion(self):
        for value in (1, False, None):
            with self.assertRaises(SchemaError):
                validate_schema_value(value, {"type": ["boolean", "null"], "const": True})
        validate_schema_value(True, {"type": "boolean", "const": True})
        for value in (0, 11, True):
            with self.assertRaises(SchemaError):
                validate_schema_value(value, {"type": "number", "exclusiveMinimum": 0, "maximum": 10})
        with self.assertRaises(SchemaError):
            validate_schema_value("POINT", {"type": "string", "enum": ["point", "sersic"]})
        for schema in ({"enum": [1, 1.0]}, {"minimum": float("inf")}, {"minimum": 3, "maximum": 2}):
            with self.assertRaises(SchemaError):
                check_schema(schema)

    def test_object_guarantees_are_directional_and_fixed_values_remain_enforced(self):
        source = {"type": "object", "properties": {"mode": {"type": "string", "const": "point"}, "flux": {"type": "number", "units": "Jy", "minimum": 2, "maximum": 3}}, "required": ["mode", "flux"]}
        target = {"type": "object", "properties": {"mode": {"type": "string", "enum": ["point", "sersic"]}}, "required": ["mode"]}
        self.assertIsNone(schema_compatibility_error(source, target))
        target["properties"]["mode"]["enum"] = ["sersic"]
        self.assertIsNotNone(schema_compatibility_error(source, target))
        self.assertIsNotNone(schema_compatibility_error({"type": "number"}, {"type": "number", "maximum": 1}))

    def test_file_contracts_check_rank_dtype_units_and_header_constants(self):
        source, target = fits(), fits()
        target["hdus"][0]["data"]["shape"] = [None, {"minimum": 1, "maximum": 4096}]
        self.assertIsNone(file_schema_compatibility_error(source, target))
        for key, value in (("dtype", "float32"), ("units", "mJy"), ("shape", [33, 33, 1])):
            changed = copy.deepcopy(target); changed["hdus"][0]["data"][key] = value
            self.assertIsNotNone(file_schema_compatibility_error(source, changed))
        changed = copy.deepcopy(target); changed["hdus"][0]["header"]["properties"]["CALIBRATED"]["const"] = False
        self.assertIsNotNone(file_schema_compatibility_error(source, changed))

    def test_file_schema_duplicate_equality_distinguishes_boolean_from_number(self):
        one, two = fits(), fits(); two["hdus"][0]["header"]["properties"]["CALIBRATED"]["const"] = 1
        with self.assertRaises(ScientificContractError):
            node_file_schema({"fileSchema": one, "x-trail": {"fileSchema": two}})
        one["hdus"][0]["header"]["properties"]["CALIBRATED"] = {"type": "number", "enum": [1, 1.0]}
        with self.assertRaises(ScientificContractError):
            check_file_schema(one)

    def test_hdf5_paths_and_shape_bounds_are_not_arbitrary_expressions(self):
        schema = {"schemaVersion": 1, "format": "hdf5", "datasets": [{"path": "/science/image", "data": {"dtype": "float32", "shape": [None, {"minimum": 2, "maximum": 64}], "units": "adu"}}]}
        check_file_schema(schema, require_units=True)
        for path in ("relative", "/science/../secret", "/science//image", "/"):
            changed = copy.deepcopy(schema); changed["datasets"][0]["path"] = path
            with self.assertRaises(ScientificContractError):
                check_file_schema(changed)
        changed = copy.deepcopy(schema); changed["datasets"].append(copy.deepcopy(changed["datasets"][0]))
        with self.assertRaises(ScientificContractError):
            check_file_schema(changed)


class SourceBoundaryTests(unittest.TestCase):
    def test_source_binding_excludes_test_samples_tokens_and_user_supplied_contracts(self):
        from trail.integrations.silken.sources import source_parameters
        port = {"name": "value", "type": "file", "mediaType": "application/fits", "fileSchema": fits()}
        binding = {"sourceId": "source-" + "a" * 24}
        prepared = source_parameters(binding, port)
        self.assertEqual(prepared["sourceId"], binding["sourceId"])
        self.assertEqual(prepared["sourcePort"]["fileSchema"], port["fileSchema"])
        for bad in ({}, {"sample": binding}, {**binding, "bearerToken": "not-a-real-token"}, {**binding, "sourcePort": port}):
            with self.assertRaises(ValidationError):
                source_parameters(bad, port)

    def test_configurable_source_output_does_not_relax_other_installed_tools(self):
        from trail.registry import Adapter, port
        from trail.workflows import validate_registered_contracts
        def source(parameters): return {}
        registered = Adapter("test.source", source, "Test", (), (port("value", dtype="file"),), configurable_outputs=frozenset({"value"}))
        output = variable({"name": "value", "type": "file", "fileSchema": fits()}, "output")
        graph = {"tasks": [{"id": "source", "adapter": registered.id, "inputs": [], "outputs": [output]}]}
        validate_registered_contracts(graph, {registered.id: registered})
        ordinary = Adapter(registered.id, source, "Test", (), registered.outputs)
        with self.assertRaises(ValidationError):
            validate_registered_contracts(graph, {ordinary.id: ordinary})

    def test_source_resolver_uses_owner_callback_and_rejects_unverified_values(self):
        from trail.integrations.silken.sources import run_source, source_parameters
        source = "source-" + "a" * 24
        parameters = {**source_parameters({"sourceId": source}, {"name": "value", "type": "file"}), "identity": {"issuer": "cadc", "subject": "owner"}}
        with patch.dict(os.environ, {"TRAIL_CALLBACK_URL": "https://callback.invalid", "TRAIL_CALLBACK_TOKEN": "a" * 40}):
            with patch("trail.integrations.silken.sources.upstream_json", return_value={"value": {"path": "/arc/owned/image.fits"}, "compatibility": {"status": "compatible"}}) as callback:
                self.assertEqual(run_source(parameters)["value"]["path"], "/arc/owned/image.fits")
                self.assertEqual(callback.call_args.kwargs["owner_headers"]["x-candiapl-subject"], "owner")
                self.assertEqual(callback.call_args.kwargs["body"], {"expectedPort": parameters["sourcePort"]})
            with patch("trail.integrations.silken.sources.upstream_json", return_value={"value": {"path": "/arc/owned/image.fits"}, "compatibility": {"status": "unverified"}}):
                with self.assertRaises(ValidationError): run_source(parameters)

    def test_nullable_does_not_bypass_fixed_boolean_including_many_values(self):
        from trail.workflows import validate_value
        declaration = variable({"name": "calibrated", "type": "boolean", "nullable": True, "nestedSchema": {"type": "boolean", "const": True}}, "input")
        for value in (None, 1, False):
            with self.assertRaises(ValidationError): validate_value(value, declaration)
        validate_value(True, declaration)
        with self.assertRaises(ValidationError): validate_value([True, None], {**declaration, "cardinality": "many"})


if __name__ == "__main__":
    unittest.main()
