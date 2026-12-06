"""The browser and compiler classify the same declared conversion contracts."""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from trail.conversions import connection_diagnostics, conversion_offer
from trail.metadata import variable
from trail.type_catalog import public_types


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
SCRIPT = """
import {readFileSync} from 'node:fs';
import {compatiblePorts} from './src/trail/static/graph-model.js';
import {connectionCompatibility} from './src/trail/static/conversion-contract.js';
const {cases, baseTypes} = JSON.parse(readFileSync(0, 'utf8'));
const project = d => ({
  compatible:d.compatible, status:d.status,
  offer:{available:d.offer.available,numericOnly:d.offer.numericOnly,
    requiresTruncation:d.offer.requiresTruncation,descriptor:d.offer.descriptor},
});
process.stdout.write(JSON.stringify(cases.map(c => project(connectionCompatibility(
  c.source,c.target,c.edge,(s,t) => compatiblePorts(s,t,baseTypes))))));
"""


def project(result):
    return {"compatible": result["compatible"], "status": result["status"],
            "offer": {key: result["offer"][key] for key in
                      ("available", "numericOnly", "requiresTruncation", "descriptor")}}


def port(schema, depth=0, many=False):
    schema = copy.deepcopy(schema)
    for _ in range(depth):
        schema = {"type": "array", "items": schema}
    kind = schema["type"]
    if isinstance(kind, list):
        kind = next(value for value in kind if value != "null")
    return variable({"name": "value", "type": kind, "nestedSchema": schema,
                     "cardinality": "many" if many else "one"}, "Parity port")


@unittest.skipUnless(NODE, "Node is needed to compare the browser classifier")
class ConversionParityTests(unittest.TestCase):
    def test_file_formats_execution_modes_and_dataset_selectors_match(self):
        pairs = []
        for first in ("application/fits", "image/fits"):
            for second in ("application/x-hdf5", "application/hdf5"):
                for source_media, target_media in ((first, second), (second, first)):
                    for cardinality in ("one", "many", "optional"):
                        source = variable({"name": "fileValue", "type": "file", "mediaType": source_media, "cardinality": cardinality, "semanticType": "cube"}, "source")
                        target = variable({"name": "fileValue", "type": "file", "mediaType": target_media, "cardinality": cardinality, "semanticType": "cube"}, "target")
                        pairs.append((source, target))
                        pairs.append(({**source, "semanticType": "catalogue"}, target))
                        pairs.append(({**source, "nullable": True}, target))
                        pairs.append(({**source, "units": "Jy"}, {**target, "units": "m"}))
                        left, right = copy.deepcopy(source), copy.deepcopy(target)
                        left["nestedSchema"] = {"type": "string", "x-trail": {"type": "file", "mediaType": source_media}}
                        right["nestedSchema"] = {"type": "string", "x-trail": {"type": "file", "mediaType": target_media}}
                        pairs.append((left, right))
        pairs.append((port({"type": "string"}), port({"type": "integer"})))
        pairs.append((port({"type": "number"}), port({"type": "integer"})))
        cases = []
        for source, target in pairs:
            offered = conversion_offer(source, target)["descriptor"] or {"kind": "file-format", "version": 1}
            without_mode = {key: value for key, value in offered.items() if key != "execution"}
            descriptors = [without_mode, {**offered, "execution": "inline"}, {**offered, "execution": "per-slice"},
                           {**offered, "execution": "all"}, {**offered, "version": True},
                           *[{**offered, "hdf5Dataset": path} for path in ("/data", "/cube/a", "", "/", "/../a", "/a//b", "/a\\b", "/space ", "/bad\x7f", "/" + "\U0001f30c" * 1023, "/" + "\U0001f30c" * 1024)]]
            for edge in [{}, {"allowNumericMismatch": True}, *[{"conversion": descriptor} for descriptor in descriptors]]:
                cases.append({"source": source, "target": target, "edge": edge})
        completed = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT], cwd=ROOT,
                                   input=json.dumps({"cases": cases, "baseTypes": public_types()["baseTypes"]}),
                                   text=True, capture_output=True, timeout=30, check=True)
        browser = json.loads(completed.stdout)
        for index, (case, actual) in enumerate(zip(cases, browser)):
            with self.subTest(index=index, source=case["source"], target=case["target"], edge=case["edge"]):
                self.assertEqual(actual, project(connection_diagnostics(case["source"], case["target"], case["edge"])))

    def test_browser_and_compiler_share_declared_edge_rules(self):
        leaves = [{"type": kind} for kind in ("string", "integer", "number", "boolean")]
        leaves += [{"type": "number", "x-trail": {"dtype": width}} for width in ("float32", "float64")]
        pairs = []
        for depth, many in ((0, False), (1, False), (2, False), (1, True)):
            for source in leaves:
                for target in leaves:
                    pairs.append((port(source, depth, many), port(target, depth, many)))
        scalar_source, scalar_target = port({"type": "integer"}), port({"type": "number"})
        for key, source_value, target_value in (
                ("units", "m", "s"), ("units", "m", "m"),
                ("semanticType", "image", "spectrum"), ("semanticType", "image", "image"),
                ("mediaType", "application/json", "text/plain"),
                ("nullable", True, False), ("nullable", False, True),
                ("cardinality", "many", "one"), ("cardinality", "one", "optional"),
                ("required", False, True)):
            pairs.append(({**scalar_source, key: source_value}, {**scalar_target, key: target_value}))
        for source_marker, target_marker in (("string", "integer"), ("string", None), (None, "integer")):
            source = {"type": "string", **({"x-trail": {"type": source_marker}} if source_marker else {})}
            target = {"type": "integer", **({"x-trail": {"type": target_marker}} if target_marker else {})}
            pairs.append((port(source, 1), port(target, 1)))
        for marker in ("file", "directory", "argv", "table"):
            pairs.append((port({"type": "string", "x-trail": {"type": marker}}, 1),
                          port({"type": "integer"}, 1)))
            source = port({"type": "string"}, 1)
            source["nestedSchema"]["x-trail"] = {"type": marker}
            pairs.append((source, port({"type": "integer"}, 1)))
        source, target = port({"type": "string"}, 1), port({"type": "integer"}, 1)
        target["nestedSchema"]["x-trail"] = {"type": "array"}
        pairs.append((source, target))
        constrained = variable({"name": "value", "type": "number", "nestedSchema": {"type": "integer"}}, "Parity port")
        integer = port({"type": "integer"})
        pairs.extend(((constrained, integer), (integer, constrained)))
        for schema in (
                {"type": "array", "prefixItems": [{"type": "integer"}], "items": False},
                {"type": "object", "properties": {"value": {"type": "integer"}}},
                {"type": "integer", "minimum": 0}):
            pairs.append((port(schema), port(schema)))
        pairs.append((port({"type": "array", "items": {"type": "string"}}),
                      port({"type": "array", "items": {"type": "array", "items": {"type": "integer"}}})))
        cases = []
        for source, target in pairs:
            offer = conversion_offer(source, target)
            for edge in ({}, {"allowNumericMismatch": True},
                         {"conversion": offer["descriptor"] or {"kind": "cast", "version": 1}}):
                cases.append({"source": source, "target": target, "edge": edge})
        completed = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT], cwd=ROOT,
                                   input=json.dumps({"cases": cases, "baseTypes": public_types()["baseTypes"]}),
                                   text=True, capture_output=True, timeout=30, check=True)
        browser = json.loads(completed.stdout)
        self.assertEqual(len(browser), len(cases))
        for index, (case, actual) in enumerate(zip(cases, browser)):
            with self.subTest(index=index, source=case["source"], target=case["target"], edge=case["edge"]):
                self.assertEqual(actual, project(connection_diagnostics(case["source"], case["target"], case["edge"])))


if __name__ == "__main__":
    unittest.main()
