import copy
import json
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from trail import primitive_operations as ops
from trail.adapters import dispatch_bound, dispatch_conversion, wrap_value
from trail.metadata import ValidationError, variable
from trail.registry import Adapter

def typed(name, scalar):
    return variable({"name": name, "type": "object", "nestedSchema":{"type":"object","properties":{
        "flux":{"type":"array","items":{"type":scalar}}, "label":{"type":"string"}}, "required":["flux","label"]}}, name)

class ParallelRetry(unittest.TestCase):
    def test_parallel_branches_merge_then_retry_once_in_both_placements(self):
        src,target=typed("source","string"),typed("value","number")
        valid={"flux":["2","3"],"label":" X "}
        invalid={"flux":["2","bad"],"label":" X "}
        for mode in ("inline","per-slice"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"TRAIL_SLICE_DIR":tmp}):
                desc={"kind":"operations","version":1,"execution":mode,"stages":[
                    [{"op":"cast","to":"number","path":["flux"]},{"op":"trim","path":["label"]}],
                    [{"op":"scale","path":["flux"],"value":2}],
                    [{"op":"offset","path":["flux"],"value":3}]]}
                binding={"connection":"sourceValue","source":"Input.value","path":[],"projection":src,"port":target,"conversion":desc}
                task={"taskId":"Transformed"}
                called=[]
                def execute(*,parameters,value):
                    called.append(value)
                    return {"result":value}
                adapter=Adapter("test.tmp.v1",execute,"Fixture",(target,),(typed("result","number"),))
                def run(value):
                    if mode=="per-slice":
                        return dispatch_conversion(task,wrap_value(value),binding)
                    with patch("trail.registry.catalog",return_value={adapter.id:adapter}):
                        return dispatch_bound(adapter.id,task,{"sourceValue":wrap_value(value)},[binding])["result"]
                present=Path(tmp)/"Transformed.state.json"
                output=Path(tmp)/"Transformed.outputs.json"
                with self.assertRaises(ValidationError):run(invalid)
                self.assertFalse(output.exists())
                self.assertEqual(called,[])
                bad=json.loads(present.read_text())
                self.assertEqual(bad["status"],"failed")
                self.assertIn("error",bad)
                seen=[]
                original=ops._apply
                def count(value,old,new,operation):
                    seen.append((operation["op"],tuple(operation.get("path",[]))))
                    return original(value,old,new,operation)
                with patch.object(ops,"_apply",side_effect=count):
                    self.assertEqual(run(valid),{"flux":[7,9],"label":"X"})
                self.assertEqual(Counter(seen),Counter({("cast",("flux",)):1,("trim",("label",)):1,("scale",("flux",)):1,("offset",("flux",)):1}))
                self.assertEqual([op for op,path in seen][2:],["scale","offset"])
                self.assertEqual(valid,{"flux":["2","3"],"label":" X "})
                state=json.loads(present.read_text())
                self.assertEqual(state["status"],"completed")
                self.assertNotIn("error",state)
                data=json.loads(output.read_text())
                self.assertEqual(next(iter(data.values())),{"flux":[7,9],"label":"X"})
                conflict=copy.deepcopy(desc)
                conflict["stages"][0][1]["path"]=[]
                with self.assertRaisesRegex(ValidationError,"disjoint"):ops.validate_operations(conflict)
