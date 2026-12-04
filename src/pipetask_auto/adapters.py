"""Trusted task adapters submit CANFAR work through the credential-owning SILKEN BFF.

The server chooses the callback origin and credential. They are not part of the
user's task metadata or generated Python. Each task waits for its own output.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

from .metadata import ValidationError, identifier, json_data, variable
from .cleanup import cancel_remote_step
from .security import private_json, public_error, upstream_json


class StepCancelled(RuntimeError):
    pass


def wrap_value(value: Any) -> dict:
    json_data(value, max_bytes=4_194_304)
    return {"schemaVersion": 1, "value": value}


def unwrap_value(value: dict | None, default: Any = None) -> Any:
    if value is None:
        return default
    if not isinstance(value, dict) or set(value) != {"schemaVersion", "value"} or value.get("schemaVersion") != 1:
        raise ValidationError("Butler input must use a Pipetask Auto value envelope")
    return value["value"]


def _step(adapter: str, parameters: dict, inputs: dict) -> dict:
    workdir = Path(os.environ["PIPETASK_SLICE_DIR"]).resolve()
    output_name = "cube" if adapter == "candiapl.cutout.v1" else "fit"
    key = identifier(parameters.get("taskId") or ("cutout" if adapter == "candiapl.cutout.v1" else "astrophot"), "Task ID")
    state_path = workdir / f"{key}.state.json"
    completed = workdir / f"{key}.completed.json"
    if (workdir / "cancel").exists():
        raise StepCancelled("Slice was cancelled before remote submission")
    if completed.exists():
        return json.loads(completed.read_text(encoding="utf-8"))
    url = os.environ.get("PIPETASK_CALLBACK_URL", "")
    token = os.environ.get("PIPETASK_CALLBACK_TOKEN", "")
    if not url or len(token) < 32:
        raise RuntimeError("SILKEN callback service is not configured")
    owner_headers = {"x-candiapl-subject": parameters["identity"]["subject"], "x-candiapl-issuer": parameters["identity"]["issuer"]}
    idempotency_key = hashlib.sha256((parameters["jobId"] + "/" + parameters["sliceId"] + "/" + key + "/" + adapter).encode()).hexdigest()
    body = {"adapter": adapter, "target": parameters["target"], "cutout": parameters["cutout"], "astrophot": parameters["astrophot"], "inputs": inputs, "idempotencyKey": idempotency_key}
    last = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    step_id = last.get("id")
    if not step_id:
        created = upstream_json(url, "/api/pipetask/service/steps", token=token, owner_headers=owner_headers, body=body, method="POST")
        step_id = created.get("id")
        if not isinstance(step_id, str) or not step_id or len(step_id) > 200:
            raise ValidationError("Cutout worker returned an invalid step ID")
        private_json(state_path, {"id": step_id, "adapter": adapter, "status": "pending", "startedAt": time.time()})
    path = "/api/pipetask/service/steps/" + urllib.parse.quote(step_id, safe="")
    deadline = time.monotonic() + min(86400, max(60, int(os.environ.get("PIPETASK_STEP_TIMEOUT_SECONDS", "21600"))))
    failures = 0
    while time.monotonic() < deadline:
        if (workdir / "cancel").exists():
            cancel_remote_step(state_path, parameters["identity"], status="cancelled")
            raise StepCancelled("Slice was cancelled")
        try:
            status = upstream_json(url, path, token=token, owner_headers=owner_headers)
            failures = 0
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            failures += 1
            if failures > 6:
                cancel_remote_step(state_path, parameters["identity"], status="failed")
                raise
            time.sleep(min(2 ** failures, 30))
            continue
        phase = status.get("status")
        if phase not in {"pending", "queued", "running", "completed", "failed", "cancelled"}:
            raise ValidationError("Worker returned an unsupported step status")
        state = {"id": step_id, "adapter": adapter, "status": phase, "updatedAt": time.time()}
        artifacts = status.get("artifacts", [])
        if isinstance(artifacts, list):
            state["artifacts"] = artifacts
        private_json(state_path, state)
        if phase == "completed":
            outputs = status.get("outputs")
            if not isinstance(outputs, dict) or set(outputs) != {output_name}:
                raise ValidationError("Worker omitted the declared output manifest")
            json_data(outputs, max_bytes=4_194_304)
            # A cutout output must stay bound to its specific input coordinate.
            # SILKEN validates ownership again when consuming this manifest.
            output = outputs[output_name]
            if not isinstance(output, dict):
                raise ValidationError("Worker output manifest must be an object")
            output.setdefault("stepId", step_id)
            output.setdefault("target", parameters["target"])
            if output.get("target") != parameters["target"]:
                raise ValidationError("Worker output belongs to a different target")
            private_json(completed, outputs)
            return outputs
        if phase in {"failed", "cancelled"}:
            raise StepCancelled("Upstream step was cancelled") if phase == "cancelled" else RuntimeError("Upstream astronomy step failed")
        time.sleep(float(os.environ.get("PIPETASK_POLL_SECONDS", "2")))
    cancel_remote_step(state_path, parameters["identity"], status="failed")
    raise TimeoutError("Astronomy step exceeded its configured time limit")


def run_cutout(parameters: dict) -> dict:
    return _step("candiapl.cutout.v1", parameters, {})


def run_astrophot(parameters: dict, cube: dict) -> dict:
    if cube.get("target") != parameters["target"]:
        raise ValidationError("Cutout manifest belongs to a different sky slice")
    return _step("astrophot.joint.v1", parameters, {"cube": cube})


def dispatch(adapter_id: str, parameters: dict, inputs: dict) -> dict:
    from .registry import approved_callable, catalog
    from .workflows import validate_value
    if not isinstance(parameters, dict) or not isinstance(inputs, dict):
        raise ValidationError("Task parameters and inputs must be JSON objects")
    entry = catalog().get(adapter_id)
    if entry is None:
        raise ValidationError("Adapter is not registered")
    declared = [field["name"] for field in entry.inputs]
    if set(inputs) != set(declared):
        raise ValidationError("Task inputs do not match the approved adapter")
    approved_callable(entry.callable, declared)
    for port in entry.inputs:
        validate_value(inputs[port["name"]], variable(port, "Installed input"))
    state_path = None
    if parameters.get("taskId") and os.environ.get("PIPETASK_SLICE_DIR"):
        task_id = identifier(parameters["taskId"], "Task ID")
        state_path = Path(os.environ["PIPETASK_SLICE_DIR"]) / f"{task_id}.state.json"
    def mark(status, error=None):
        if state_path is None:
            return
        prior = json.loads(state_path.read_text()) if state_path.exists() else {}
        value = {**prior, "adapter": adapter_id, "status": status, "updatedAt": time.time()}
        if error:
            value["error"] = error
        private_json(state_path, value)
    mark("running")
    try:
        result = entry.callable(parameters=parameters, **inputs)
        if not isinstance(result, dict) or set(result) != {field["name"] for field in entry.outputs}:
            raise ValidationError("Adapter returned undeclared outputs")
        for port in entry.outputs:
            validate_value(result[port["name"]], variable(port, "Installed output"))
        json_data(result, max_bytes=4_194_304)
        mark("completed")
        return result
    except Exception as exc:
        mark("cancelled" if isinstance(exc, StepCancelled) else "failed", public_error(exc))
        raise
