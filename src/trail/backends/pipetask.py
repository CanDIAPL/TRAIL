"""Real LSST pipetask implementation of the generic execution contract."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

from ..compiler import compile_graph
from ..execution import ExecutionRequest, ExecutionResult
from ..security import private_json


class PipetaskExecutor:
    id = "pipetask"

    def execute(self, request: ExecutionRequest, log) -> ExecutionResult:
        compiled = compile_graph({"schemaVersion": 1, "pipeline": request.graph}, request.approved_adapters, backend=self.id)
        source, pipeline = compiled["source"], json.loads(compiled["pipelineYaml"])
        (request.attempt_dir / "generated_tasks.py").write_text(source, encoding="utf-8")
        parameters = dict(request.parameters)
        for converter in compiled.get("conversionTasks", []):
            parameters[converter["id"]] = {**parameters[converter["destinationTask"]],
                                           "taskId": converter["id"], "conversionId": converter["id"]}
        for task_id, config in pipeline["tasks"].items():
            # PEX override parsing interprets strings as Python literals. Escape
            # the entire JSON string so every value remains inert configuration.
            config["config"] = {"config_json": repr(json.dumps(parameters[task_id], allow_nan=False))}
        private_json(request.attempt_dir / "pipeline.json", pipeline)
        manifest = compiled["manifest"]
        ports = {(task["id"], port["name"]): port for task in manifest["tasks"] for port in task["inputs"]}
        external = []
        for task_id, values in request.external_inputs.items():
            for name, value in values.items():
                external.append({"dataset": ports[(task_id, name)]["dataset"], "value": value})
        private_json(request.attempt_dir / "execution.json", {
            "externalInputs": external,
            "outputs": [{"task": task["id"], "name": port["name"], "dataset": port["dataset"]} for task in manifest["tasks"] for port in task["outputs"]]
                       + [{"task": spec["id"], "name": spec["output"]["name"], "dataset": spec["output"]["dataset"]} for spec in compiled.get("conversionTasks", [])],
        })
        environment = dict(os.environ)
        environment["TRAIL_SLICE_DIR"] = str(request.slice_dir)
        from pathlib import Path
        source_root = str(Path(__file__).resolve().parents[2])
        environment["PYTHONPATH"] = os.pathsep.join((str(request.attempt_dir), source_root))
        environment.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
        result = subprocess.run(
            [sys.executable, "-m", "trail.backends.pipetask_worker", str(request.attempt_dir)],
            cwd=request.attempt_dir, env=environment, stdout=log, stderr=subprocess.STDOUT,
            shell=False, timeout=request.timeout_seconds,
        )
        outputs = json.loads((request.attempt_dir / "execution-result.json").read_text()) if result.returncode == 0 else {}
        return ExecutionResult(result.returncode, self.id, hashlib.sha256(source.encode()).hexdigest(), outputs)
