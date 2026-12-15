"""Regression: graph I/O drives the installed Orchard callback."""
import unittest
from unittest.mock import patch

from trail import registry
from trail.integrations.silken import adapters, register
from trail.integrations.silken.orchard_inputs import connected_inputs
from trail.metadata import ValidationError
from trail.conversions import connection_diagnostics

TABLE = {"columns": ["object_id", "alpha_deg", "delta_deg"], "rows": [
    {"object_id":"A", "alpha_deg":15, "delta_deg":70},
    {"object_id":"B", "alpha_deg":25, "delta_deg":-5},
]}


class ConnectedOrchardTests(unittest.TestCase):
    def test_dispatch_exact_selected_table_row_and_cube(self):
        installed = {}
        for entry in register().adapters:
            registry._add_adapter(installed, entry)
        assert "candiapl.cutout.v1" in installed
        assert installed["candiapl.cutout.v2"].label == "Orchard"
        self.enterContext(patch.object(registry, "catalog", lambda **_: installed))
        requests = []
        self.enterContext(patch.object(adapters, "_step", lambda adapter, parameters, inputs:
            requests.append((adapter, parameters, inputs)) or {"cube":{"target":parameters["target"],
                "files":[], "stepId":"cutout-012345678900"}}))
        from trail.adapters import dispatch
        values = dispatch("candiapl.cutout.v2", {
            "targetColumns":{"ra":"alpha_deg","dec":"delta_deg"}, "targetRow":1,
            "imageSelection":{"hdu":"SCI","plane":2},
        }, {"targetTable":TABLE, "imageFile":{"path":"/arc/home/alice/science.fits"}})
        assert values["cube"]["target"]["ra"] == 25
        assert values["cube"]["target"]["dec"] == -5
        assert requests[0][0] == "candiapl.cutout.v1"
        assert requests[0][2] == {"imageFile":{"path":"/arc/home/alice/science.fits"},
                                  "imageSelection":{"hdu":"SCI","plane":2}}


    def test_no_implicit_or_ambiguous_table_row(self):
        for extra in ({}, {"targetRow":-1}, {"targetRow":True}, {"targetRow":99},
                      {"targetRow":0,"target":{"ra":3}},
                      {"targetRow":0,"targetColumns":{"ra":"missing","dec":"delta_deg"}}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                connected_inputs({"targetColumns":{"ra":"alpha_deg","dec":"delta_deg"}, **extra}, TABLE)


    def test_source_contracts_can_connect_without_type_override(self):
        from trail.integrations.silken.orchard_inputs import TARGET_TABLE, IMAGE_FILE
        source_table = {"name":"value","type":"table","required":True,"cardinality":"one","mediaType":"application/json",
                        "nestedSchema":{"type":"object","properties":{
                            "columns":{"type":"array","items":{"type":"string"}},
                            "rows":{"type":"array","items":{"type":"object","properties":{
                                "alpha_deg":{"type":"number","units":"deg"},"delta_deg":{"type":"number","units":"deg"}},
                                "required":["alpha_deg","delta_deg"]}}},
                            "required":["columns","rows"]}}
        source_file = {"name":"value","type":"file","required":True,"cardinality":"one","mediaType":"application/fits"}
        assert connection_diagnostics(source_table, TARGET_TABLE)["compatible"]
        assert connection_diagnostics(source_file, IMAGE_FILE)["compatible"]


    def test_saved_graph_preflight_and_library_settings_match_exact_ports(self):
        import copy
        from trail import workflows
        from trail.pipeline_library import _inputs

        entries = {a.id:a for a in register().adapters}
        self.enterContext(patch.object(workflows, "catalog", lambda **_: entries))
        orchard = entries["candiapl.cutout.v2"]
        file = {"name":"value","dataset":"science_data","type":"file","required":True,
                "cardinality":"one","mediaType":"application/fits"}
        table = {"name":"value","dataset":"objects","type":"table","required":True,
                 "cardinality":"one","mediaType":"application/json",
                 "nestedSchema":{"type":"object","properties":{
                     "columns":{"type":"array","items":{"type":"string"}},
                     "rows":{"type":"array","items":{"type":"object","properties":{
                         "alpha_deg":{"type":"number","units":"deg"}, "delta_deg":{"type":"number","units":"deg"}},
                         "required":["alpha_deg","delta_deg"]}}},
                         "required":["columns","rows"]}}
        graph = {"id":"orchard_sources","tasks":[
            {"id":"Layer","adapter":"candiapl.source.v1","inputs":[],"outputs":[file]},
            {"id":"Table","adapter":"candiapl.source.v1","inputs":[],"outputs":[table]},
            {"id":"Orchard","adapter":orchard.id,"inputs":list(orchard.inputs),"outputs":list(orchard.outputs)}],
            "connections":[
                {"from":{"task":"Layer","output":"value"},"to":{"task":"Orchard","input":"imageFile"}},
                {"from":{"task":"Table","output":"value"},"to":{"task":"Orchard","input":"targetTable"}}],
            "externalInputs":[]}
        bindings = {"Orchard":{"target":{"id":"selected-1","width_arcsec":30,"height_arcsec":30},
                               "cutout":{"pixels":128},"targetColumns":{"ra":"alpha_deg","dec":"delta_deg"}},
                    "Layer":{"sourceId":"source-"+"a"*24}, "Table":{"sourceId":"source-"+"b"*24}}
        job = {"schemaVersion":1,"pipeline":graph,"slices":[{"parameters":bindings}]}
        result = workflows.validate_job(job)
        assert result["slices"][0]["parameters"]["Layer"]["sourceId"] == bindings["Layer"]["sourceId"]
        assert {field["key"] for field in _inputs({"pipeline":graph})} == {"Layer","Table","targetColumns","targetRow","target","imageSelection"}
        invalid = copy.deepcopy(job)
        invalid["pipeline"]["tasks"][1]["outputs"][0]["nestedSchema"]["properties"]["rows"]["items"]["properties"]["alpha_deg"]["units"] = "rad"
        with self.assertRaisesRegex(ValidationError, "degrees"):
            workflows.validate_job(invalid)
        invalid = copy.deepcopy(job)
        invalid["pipeline"]["connections"] = []
        with self.assertRaisesRegex(ValidationError, "Connect a target table"):
            workflows.validate_job(invalid)
