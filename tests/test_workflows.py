import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipetask_auto.adapters import dispatch
from pipetask_auto.metadata import ValidationError, variable
from pipetask_auto.registry import Adapter, port
from pipetask_auto.workflows import validate_value


class RuntimeContractTests(unittest.TestCase):
    def test_boolean_does_not_satisfy_numeric_port(self):
        with self.assertRaises(ValidationError):
            validate_value(True, variable(port("value", dtype="number"), "value"))

    def test_many_values_are_individually_typed(self):
        field = variable({**port("samples", dtype="integer"), "cardinality": "many"}, "samples")
        validate_value([1, 2, 3], field)
        for value in (1, [1, True], [1, "2"]):
            with self.assertRaises(ValidationError):
                validate_value(value, field)

    def test_installed_function_cannot_publish_wrong_declared_type(self):
        def compute(parameters, value):
            return {"result": True}
        entry = Adapter("test.numeric.v1", compute, "Test-only installed callable", (port("value", dtype="number"),), (port("result", dtype="number"),))
        with patch("pipetask_auto.registry.catalog", return_value={entry.id: entry}):
            with self.assertRaises(ValidationError):
                dispatch(entry.id, {}, {"value": 2})


if __name__ == "__main__":
    unittest.main()
