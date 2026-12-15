import copy
import json
import subprocess
import unittest

from test_conversion_parity import NODE, ROOT, SCRIPT, port, project
from trail.conversions import connection_diagnostics, convert_value
from trail.metadata import ValidationError
from trail.type_catalog import public_types


def stack(*stages, mode="inline"):
    return {"kind": "operations", "version": 1, "execution": mode, "stages": list(stages)}


class PrimitiveOperationsTests(unittest.TestCase):
    def setUp(self):
        def schema(number):
            return {"type": "object", "properties": {
                "flux": {"type": "array", "items": {"type": number}},
                "label": {"type": "string"}}, "required": ["flux", "label"]}
        self.source, self.target = port(schema("string")), port(schema("number"))
        self.good = stack(
            [{"op": "cast", "path": ["flux"], "to": "number"}, {"op": "trim", "path": ["label"]}],
            [{"op": "scale", "path": ["flux"], "value": 2}],
            [{"op": "offset", "path": ["flux"], "value": 1}])
        self.bad = stack([{"op": "cast", "path": ["flux"], "to": "number"},
                          {"op": "trim"}])

    def test_parallel_disjoint_and_sequential_order_immutable_input(self):
        value = {"flux": ["1.5", "-2", "3e2"], "label": " source  "}
        original = copy.deepcopy(value)
        for mode in ("inline", "per-slice"):
            with self.subTest(mode=mode):
                self.assertEqual(convert_value(value, self.source, self.target, {**self.good, "execution": mode}),
                                 {"flux": [4.0, -3.0, 601.0], "label": "source"})
                self.assertEqual(value, original)
        reverse = {**self.good, "stages": [self.good["stages"][0], *reversed(self.good["stages"][1:])]}
        self.assertEqual(convert_value(value, self.source, self.target, reverse)["flux"], [5.0,-2.0,602.0])

    def test_numeric_domain_type_and_precision_enforced(self):
        f32 = port({"type": "number", "x-trail": {"dtype": "float32"}}, depth=1)
        f64 = port({"type": "number", "x-trail": {"dtype": "float64"}}, depth=1)
        integer = port({"type": "integer"}, depth=1)
        text = port({"type": "string"}, depth=1)
        self.assertEqual(convert_value([1.5], f32, f64, stack([{"op": "cast", "to": "number", "dtype": "float64"}])), [1.5])
        self.assertEqual(convert_value(["+25", "1e3"], text, integer, stack([{"op": "cast", "to": "integer"}])), [25, 1000])
        descriptor = stack([{"op": "cast", "to": "integer", "rounding": "truncate"}])
        self.assertEqual(convert_value([-3.5], f64, integer, descriptor), [-3])
        with self.assertRaisesRegex(ValidationError, "explicit truncation"):
            convert_value([-3.5], f64, integer, stack([{"op": "cast", "to": "integer"}]))
        with self.assertRaises(ValidationError):
            convert_value(["a-1"], text, integer, stack([{"op": "cast", "to": "integer"}]))
        with self.assertRaises(ValidationError):
            convert_value([1e308], f64, f64, stack([{"op": "scale", "value": 2}]))

    def test_declared_shape_no_implicit_conversion_and_invalid_stages(self):
        edge = {"conversion": self.good}
        self.assertTrue(connection_diagnostics(self.source, self.target, edge)["compatible"])
        self.assertFalse(connection_diagnostics(self.source, self.target, {})["compatible"])
        self.assertFalse(connection_diagnostics(self.source, self.target, {**edge, "allowNumericMismatch": True})["compatible"])
        for descriptor in (self.bad, stack([{"op": "emit", "value": "arbitrary code"}]),
                           stack([{"op": "cast", "path": ["flux", 0], "to": "number"}]),
                           stack([{"op": "cast", "path": ["other"], "to": "number"}]),
                           stack([{"op": "scale", "value": True}]),
                           {**self.good, "version": True}, {**self.good, "execution": "global"}):
            with self.subTest(descriptor=descriptor):
                self.assertFalse(connection_diagnostics(self.source, self.target, {"conversion": descriptor})["compatible"])

    @unittest.skipUnless(NODE, "browser classifier needs Node")
    def test_browser_backend_parity(self):
        pairs = [(self.source, self.target, {"conversion": desc}) for desc in (
            self.good, self.bad, {**self.good, "execution": "per-slice"}, {**self.good, "execution": "no"},
            stack([{"op": "trim", "path": ["unknown"]}]), {**self.good, "version": True},
            stack([{"op": "cast", "path": ["flux", 0], "to": "number"}]))]
        pairs.extend([
            (port({"type": "number", "x-trail": {"dtype": "float32"}}, depth=1),
             port({"type": "number", "x-trail": {"dtype": "float64"}}, depth=1),
             {"conversion": stack([{"op": "cast", "to": "number", "dtype": "float64"}])}),
            (port({"type": "string"}), port({"type": "integer"}), {"conversion": stack([{"op": "cast", "to": "integer"}])}),
            (port({"type": "integer"}), port({"type": "number"}), {"conversion": stack([{"op": "scale", "value": 1.5}])}),
            (port({"type": "number"}, depth=1), port({"type": "number"}, depth=1), {"conversion": stack([{"op": "offset", "path": [0], "value": 1}])}),
        ])
        cases = [{"source": source, "target": target, "edge": edge} for source, target, edge in pairs]
        run = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT], cwd=ROOT,
                             input=json.dumps({"cases": cases, "baseTypes": public_types()["baseTypes"]}),
                             text=True, capture_output=True, check=True, timeout=30)
        expected = [project(connection_diagnostics(s,t,e)) for s,t,e in pairs]
        self.assertEqual(json.loads(run.stdout), expected)


    def test_stack_is_compiled_and_executed_in_both_scheduling_modes(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from trail.adapters import dispatch_conversion, wrap_value
        from trail.automation.pipetask import compile_graph
        from trail.conversions import conversion_task_id
        from trail.projections import prepare_inputs

        original = json.loads((ROOT / "examples/numeric-job.json").read_text())["pipeline"]
        adapter = {"example.numeric.scale.v1"}
        for mode in ("inline", "per-slice"):
            with self.subTest(mode=mode):
                graph = copy.deepcopy(original)
                edge = graph["connections"][0]
                edge["conversion"] = stack([{"op": "scale", "value": 2}], [{"op": "offset", "value": 3}], mode=mode)
                built = compile_graph({"schemaVersion": 1, "pipeline": graph}, adapter)
                self.assertEqual(built["manifest"]["connections"][0]["conversion"], edge["conversion"])
                tasks = json.loads(built["pipelineYaml"])["tasks"]
                source, destination = built["manifest"]["tasks"]
                selected, target = source["outputs"][0], destination["inputs"][0]
                binding = {"connection": selected["dataset"], "path": [], "projection": selected,
                           "port": target, "source": "double.scaled", "conversion": edge["conversion"]}
                if mode == "inline":
                    self.assertEqual(built["conversionTasks"], [])
                    self.assertEqual(set(tasks), {"double", "triple"})
                    self.assertIn("dispatch_bound", built["source"])
                    self.assertEqual(prepare_inputs({selected["dataset"]: wrap_value(6)}, [binding]), {"value": 15})
                else:
                    task_id = conversion_task_id(edge)
                    self.assertIn(task_id, tasks)
                    self.assertEqual(built["conversionTasks"][0]["destinationTask"], "triple")
                    self.assertIn("dispatch_conversion", built["source"])
                    compiled_port = built["conversionTasks"][0]["output"]
                    binding.update(connection="sourceValue", port=compiled_port)
                    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TRAIL_SLICE_DIR": directory}):
                        self.assertEqual(dispatch_conversion({"taskId": task_id}, wrap_value(6), binding), 15)
                        self.assertEqual(json.loads((Path(directory) / (task_id + ".state.json")).read_text())["status"], "completed")


    def test_fits_reference_preserves_path_and_explicit_hdu(self):
        from trail.autofill_fits_profiles import _astronomy
        from trail.metadata import variable
        from trail.projections import destination_contract
        fits_source = variable({"name": "file", "type": "file", "mediaType": "application/fits", "semanticType": "image"}, "source")
        template = variable(_astronomy()[0][0], "AstroPhot cutouts")
        _, image_ref = destination_contract(template, {"task": "fit", "input": "cutouts", "path": [0,"image"]})
        original = {"path": "/arc/home/fixture/survey.fits", "id": "scoped-artifact"}
        unchanged = copy.deepcopy(original)
        named = stack([{"op":"fits-reference","hdu":"SCI"}])
        self.assertEqual(convert_value(original, fits_source, image_ref, named),
                         {"path": original["path"], "hdu": "SCI"})
        self.assertEqual(original, unchanged)
        self.assertEqual(convert_value(original["path"], fits_source, image_ref, named),
                         {"path": original["path"], "hdu": "SCI"})
        self.assertEqual(convert_value({**original, "hdu": 0}, fits_source, image_ref, stack([{"op":"fits-reference"}])),
                         {"path": original["path"], "hdu": 0})
        with self.assertRaisesRegex(ValidationError, "different HDU"):
            convert_value({**original, "hdu": "ERR"}, fits_source, image_ref, named)
        with self.assertRaisesRegex(ValidationError, "no valid artifact path"):
            convert_value({"url": "https://unverified.example/test.fits"}, fits_source, image_ref, named)
        for bad in (stack([{"op":"fits-reference","hdu":-1}]), stack([{"op":"fits-reference","hdu":True}]),
                    stack([{"op":"fits-reference","hdu":"SCI\nERR"}]), stack([{"op":"fits-reference"}], [{"op":"trim","path":["path"]}])):
            self.assertFalse(connection_diagnostics(fits_source, image_ref, {"conversion":bad})["compatible"])
        self.assertFalse(connection_diagnostics({**fits_source,"mediaType":"text/plain"}, image_ref, {"conversion":named})["compatible"])
        self.assertFalse(connection_diagnostics(fits_source, port({"type":"string"}), {"conversion":named})["compatible"])
        self.assertFalse(connection_diagnostics(fits_source, {**image_ref,"semanticType":"mask"}, {"conversion":named})["compatible"])
        if NODE:
            cases = [{"source": fits_source, "target": image_ref, "edge": {"conversion": descriptor}}
                     for descriptor in (named, stack([{"op":"fits-reference"}]), stack([{"op":"fits-reference","hdu":-1}]),
                                        stack([{"op":"fits-reference"}], [{"op":"trim","path":["path"]}]))]
            run = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT], cwd=ROOT,
                                 input=json.dumps({"cases": cases,"baseTypes":public_types()["baseTypes"]}),
                                 text=True,capture_output=True,check=True,timeout=30)
            self.assertEqual(json.loads(run.stdout), [project(connection_diagnostics(x["source"],x["target"],x["edge"])) for x in cases])


    def test_new_graph_wires_each_astro_input_without_legacy_node(self):
        from trail.adapters import wrap_value
        from trail.autofill_fits_profiles import _astronomy
        from trail.automation.pipetask import compile_graph
        from trail.integrations.silken.schemas import CUTOUT_SCHEMA
        from trail.metadata import variable
        from trail.projections import destination_assembly_issues, destination_contract, prepare_inputs, projection_contract

        cutouts, models = _astronomy()[0]
        # The published staging AstroPhot contract requires a nonempty cutout name.
        cutouts["nestedSchema"]["items"]["properties"]["name"]["minLength"] = 1
        cutouts = variable(cutouts, "cutouts")
        raw = variable({"name": "cube", "type": "object", "nestedSchema": CUTOUT_SCHEMA}, "Orchard")
        maps = {name: variable({"name": name, "type": "file", "mediaType": "application/fits",
                                "semanticType": semantic}, "Fixture input")
                for name, semantic in [("variance","image"),("mask","mask"),("psf","psf")]}
        graph = {"id": "fixture_wiring", "tasks": [
            {"id":"orchard","adapter":"candiapl.cutout.v1","inputs":[],"outputs":[raw]},
            *[{"id":name,"adapter":"candiapl.source.v1","inputs":[],"outputs":[port_]}
              for name, port_ in maps.items()],
            {"id":"fit","adapter":"example.published.astrophot.v1","inputs":[cutouts,models],
             "outputs":[{"name":"result","type":"object"}]},
        ], "connections":[
            {"from":{"task":"orchard","output":"cube","path":["files",0,"name"]},
             "to":{"task":"fit","input":"cutouts","path":[0,"name"]}},
            {"from":{"task":"orchard","output":"cube","path":["files",0,"path"]},
             "to":{"task":"fit","input":"cutouts","path":[0,"image"]},
             "conversion":stack([{"op":"fits-reference","hdu":0}])},
            *[{"from":{"task":name,"output":name},"to":{"task":"fit","input":"cutouts","path":[0,name]},
               "conversion":stack([{"op":"fits-reference","hdu":hdu}])}
              for name,hdu in [("variance","VAR"),("mask","MASK"),("psf","PSF")]],
        ], "externalInputs":[{"task":"fit","input":"models"}]}
        allowed = {task["adapter"] for task in graph["tasks"]}
        built = compile_graph({"schemaVersion":1,"pipeline":graph},allowed)
        self.assertEqual(destination_assembly_issues(built["manifest"]),[])
        graph["connections"].pop()
        incomplete = compile_graph({"schemaVersion":1,"pipeline":graph},allowed)
        self.assertEqual(destination_assembly_issues(incomplete["manifest"])[0]["path"],[0,"psf"])

        artifacts = {name:wrap_value("/arc/home/test-fixture/calibration.fits") for name in maps}
        artifacts["orchard"] = wrap_value({"files":[{"name":"fixture","path":"/arc/home/test-fixture/cropped.fits"}]})
        bindings = []
        by_task = {task["id"]:task for task in built["manifest"]["tasks"]}
        for edge in built["manifest"]["connections"]:
            from_ = edge["from"]
            path, projection = projection_contract(by_task[from_["task"]]["outputs"][0],from_)
            to_path, selected = destination_contract(cutouts,edge["to"])
            bindings.append({"path":path,"projection":projection,"connection":from_["task"],
                             "source":from_["task"]+"."+from_["output"],"targetPath":to_path,"port":selected,
                             "targetPort":cutouts,
                             **({"conversion":edge["conversion"]} if "conversion" in edge else {})})
        self.assertEqual(prepare_inputs(artifacts,bindings), {"cutouts":[{
            "name":"fixture","image":{"path":"/arc/home/test-fixture/cropped.fits","hdu":0},
            **{name:{"path":"/arc/home/test-fixture/calibration.fits","hdu":hdu}
               for name,hdu in [("variance","VAR"),("mask","MASK"),("psf","PSF")]},
        }]})
