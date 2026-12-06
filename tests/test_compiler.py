import ast
import copy
import tempfile
import unittest
from pathlib import Path

from trail.compiler import compile_graph, compile_task
from trail.execution import get_executor
from trail.automation import get_automation_backend
from trail.metadata import ValidationError, json_data
from trail.registry import approved_callable
from trail.security import authenticated_owner, owner_key, within


class CompilerTests(unittest.TestCase):
    def setUp(self):
        self.request = {"schemaVersion": 1, "task": {"id": "photometry", "adapter": "astrophot.joint.v1", "inputs": [{"name": "cube", "type": "file"}], "outputs": [{"name": "fit", "type": "object"}]}}

    def compile(self, request=None):
        return compile_task(request or self.request, {"astrophot.joint.v1"})

    def test_deterministic_source_and_real_lsst_contract(self):
        one, two = self.compile(), self.compile(copy.deepcopy(self.request))
        self.assertEqual(one, two)
        tree = ast.parse(one["source"])
        names = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
        self.assertEqual(names, ["PhotometryConnections", "PhotometryConfig", "PhotometryTask"])
        self.assertIn("storageClass='StructuredDataDict'", one["source"])
        self.assertIn("def run(self, cube)", one["source"])

    def test_backend_selection_is_explicit_and_has_no_fallback(self):
        self.assertEqual(get_executor().id, "pipetask")
        self.assertEqual(get_automation_backend().id, "pipetask")
        for selector in (get_executor, get_automation_backend):
            with self.assertRaises(ValueError):
                selector("os.system")
            with self.assertRaises(ValueError):
                selector("native")

    def test_injection_in_description_is_only_an_ast_literal(self):
        marker = "'); __import__('os').system('touch injected'); #\nclass Injected: pass"
        self.request["task"]["inputs"][0]["description"] = marker
        tree = ast.parse(self.compile()["source"])
        self.assertFalse(any(isinstance(n, ast.ClassDef) and n.name == "Injected" for n in ast.walk(tree)))
        self.assertFalse(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in {"eval", "exec", "__import__"} for n in ast.walk(tree)))
        self.assertTrue(any(isinstance(n, ast.Constant) and n.value == marker for n in ast.walk(tree)))

    def test_bad_identifiers_and_import_paths_rejected(self):
        for bad in ["x);exec('bad')", "__class__", "self", "run", "with", "a.b", "λ", "a\nb"]:
            with self.subTest(bad=bad):
                request = copy.deepcopy(self.request)
                request["task"]["inputs"][0]["name"] = bad
                with self.assertRaises(ValidationError):
                    self.compile(request)
        self.request["task"]["adapter"] = "os.system"
        with self.assertRaises(ValidationError):
            self.compile()

    def test_duplicate_connections_and_unknown_fields_rejected(self):
        self.request["task"]["outputs"][0]["name"] = "cube"
        with self.assertRaises(ValidationError):
            self.compile()
        self.setUp()
        self.request["task"]["python"] = "print(42)"
        with self.assertRaises(ValidationError):
            self.compile()

    def test_nonfinite_and_deep_inputs_rejected(self):
        for value in [float("nan"), float("inf"), -float("inf")]:
            with self.assertRaises(ValidationError):
                json_data({"value": value})
        value = {}
        for _ in range(321):
            value = {"nested": value}
        with self.assertRaises(ValidationError):
            json_data(value)

    def test_introspection_only_accepts_explicit_bound_signature(self):
        def good(parameters, cube):
            return {}
        approved_callable(good, ["cube"])
        def unsafe(parameters, **kwargs):
            return {}
        with self.assertRaises(ValidationError):
            approved_callable(unsafe, ["cube"])


class SecurityTests(unittest.TestCase):
    def test_owner_headers_require_valid_bearer(self):
        token = "x" * 40
        with self.assertRaises(PermissionError):
            authenticated_owner(None, "cadc", "victim", token)
        with self.assertRaises(PermissionError):
            authenticated_owner("Bearer wrong", "cadc", "victim", token)
        self.assertEqual(authenticated_owner("Bearer " + token, "cadc", "mike", token), owner_key("cadc", "mike"))
        self.assertNotEqual(owner_key("cadc", "mike"), owner_key("evil", "mike"))

    def test_artifact_traversal_and_symlinks_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "valid.fits").write_bytes(b"SIMPLE")
            self.assertEqual(within(root, "valid.fits"), root / "valid.fits")
            for bad in ["../secret", "/etc/passwd", "a/../../b", "C:\\secrets", "a\x00b"]:
                with self.subTest(path=bad), self.assertRaises((ValidationError, FileNotFoundError)):
                    within(root, bad)
            (root / "link").symlink_to(root / "valid.fits")
            with self.assertRaises(ValidationError):
                within(root, "link")


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.request = {"schemaVersion": 1, "pipeline": {"id": "demo", "tasks": [
            {"id": "first", "adapter": "test.v1", "inputs": [], "outputs": [{"name": "number", "type": "integer"}]},
            {"id": "second", "adapter": "test.v1", "inputs": [{"name": "number", "type": "number"}], "outputs": [{"name": "result", "type": "number"}]},
        ], "connections": [{"from": {"task": "first", "output": "number"}, "to": {"task": "second", "input": "number"}, "conversion": {"kind": "cast", "version": 1}}]}}

    def compile(self):
        return compile_graph(self.request, {"test.v1"})

    def test_graph_derives_dataset_and_accepts_explicit_integer_to_number(self):
        result = self.compile()
        self.assertEqual(result["manifest"]["tasks"][1]["inputs"][0]["dataset"], "first_number")
        self.assertIn("generated_tasks.SecondTask", result["pipelineYaml"])
        self.assertEqual(result, self.compile())

    def test_missing_required_dependency_rejected(self):
        self.request["pipeline"]["connections"] = []
        with self.assertRaises(ValidationError):
            self.compile()
        self.request["pipeline"]["externalInputs"] = [{"task": "second", "input": "number"}]
        result = self.compile()
        self.assertEqual(result["manifest"]["tasks"][1]["inputs"][0]["dataset"], "second_number")

    def test_cycles_and_duplicate_input_bindings_rejected(self):
        self.request["pipeline"]["tasks"][0]["inputs"] = [{"name": "previous", "type": "number"}]
        self.request["pipeline"]["connections"].append({"from": {"task": "second", "output": "result"}, "to": {"task": "first", "input": "previous"}})
        with self.assertRaisesRegex(ValidationError, "cycles"):
            self.compile()
        self.setUp()
        self.request["pipeline"]["connections"] *= 2
        with self.assertRaisesRegex(ValidationError, "only one"):
            self.compile()

    def test_type_units_and_cardinality_mismatches_rejected(self):
        for field, value in [("type", "object"), ("cardinality", "many"), ("units", "arcsec")]:
            self.setUp()
            self.request["pipeline"]["tasks"][0]["outputs"][0]["units"] = "degrees"
            self.request["pipeline"]["tasks"][1]["inputs"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValidationError):
                self.compile()

    def test_unknown_source_type_cannot_claim_typed_input(self):
        self.request["pipeline"]["tasks"][0]["outputs"][0]["type"] = "any"
        with self.assertRaises(ValidationError):
            self.compile()

    def test_optional_connection_has_default_and_minimum_zero(self):
        self.request["pipeline"]["tasks"][1]["inputs"][0]["cardinality"] = "optional"
        result = self.compile()
        self.assertIn("minimum=0", result["source"])
        self.assertIn("def run(self, number=None)", result["source"])

    def test_malformed_port_values_do_not_escape_validation(self):
        self.request["pipeline"]["externalInputs"] = [{"task": [], "input": "number"}]
        with self.assertRaises(ValidationError):
            self.compile()

    def test_external_alias_cannot_create_an_undeclared_dependency(self):
        self.request["pipeline"]["connections"] = []
        self.request["pipeline"]["externalInputs"] = [{"task": "second", "input": "number"}]
        self.request["pipeline"]["tasks"][1]["inputs"][0]["dataset"] = "first_number"
        with self.assertRaisesRegex(ValidationError, "aliases"):
            self.compile()

    def test_ambiguous_derived_dataset_names_are_rejected(self):
        self.request["pipeline"]["tasks"] = [
            {"id": "a_b", "adapter": "test.v1", "inputs": [], "outputs": [{"name": "c"}]},
            {"id": "a", "adapter": "test.v1", "inputs": [], "outputs": [{"name": "b_c"}]},
        ]
        self.request["pipeline"]["connections"] = []
        with self.assertRaisesRegex(ValidationError, "collide"):
            self.compile()


if __name__ == "__main__":
    unittest.main()
