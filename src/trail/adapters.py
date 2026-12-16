"""Typed dispatch and value envelopes for deployment-approved task callables."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .metadata import ValidationError, identifier, json_data, variable
from .security import private_json, public_error


class StepCancelled(RuntimeError):
    pass


def wrap_value(value: Any, port: dict | None = None) -> dict:
    json_data(value, max_bytes=4_194_304)
    if port is not None:
        from .workflows import validate_value
        validate_value(value, variable(port, "Wrapped output"))
    return {"schemaVersion": 1, "value": value}


def unwrap_value(value: dict | None, default: Any = None) -> Any:
    if value is None:
        return default
    if not isinstance(value, dict) or set(value) != {"schemaVersion", "value"} or value.get("schemaVersion") != 1:
        raise ValidationError("Butler input must use a TRAIL value envelope")
    return value["value"]


def dispatch_bound(adapter_id: str, parameters: dict, envelopes: dict, bindings: list[dict]) -> dict:
    """Resolve generated bindings before the callable and record clear failures."""
    from .projections import prepare_inputs
    try:
        inputs = prepare_inputs(envelopes, bindings, context=parameters)
    except Exception as exc:
        # This failed task may never reach dispatch. Keep its error visible in
        # the existing owner-scoped run monitor, rather than leaving it pending.
        if isinstance(parameters, dict) and parameters.get("taskId") and os.environ.get("TRAIL_SLICE_DIR"):
            task_id = identifier(parameters["taskId"], "Task ID")
            state_path = Path(os.environ["TRAIL_SLICE_DIR"]) / f"{task_id}.state.json"
            prior = json.loads(state_path.read_text()) if state_path.exists() else {}
            private_json(state_path, {**prior, "adapter": adapter_id, "status": "cancelled" if isinstance(exc, StepCancelled) else "failed",
                                      "error": public_error(exc), "updatedAt": time.time()})
        raise
    numeric_passthrough = {binding["port"]["name"] for binding in bindings if binding.get("allowNumericMismatch") is True}
    return dispatch(adapter_id, parameters, inputs, _numeric_passthrough=numeric_passthrough)


def dispatch_conversion(parameters: dict, envelope: dict | None, binding: dict) -> Any:
    """Run a generated conversion quantum with its own durable task state."""
    from .projections import prepare_inputs
    task_id = identifier(parameters["taskId"], "Conversion task ID")
    directory = Path(os.environ["TRAIL_SLICE_DIR"])
    state_path = directory / f"{task_id}.state.json"

    def mark(status: str, error: str | None = None):
        prior = json.loads(state_path.read_text()) if state_path.exists() else {}
        state = {**prior, "adapter": prior.get("adapter", "trail.conversion.v1"), "status": status,
                 "conversion": binding["conversion"], "updatedAt": time.time()}
        if error:
            state["error"] = error
        else:
            state.pop("error", None)
        private_json(state_path, state)

    mark("running")
    try:
        if (directory / "cancel").exists() or (directory.parent / "cancel").exists():
            raise StepCancelled("Slice cancelled before conversion")
        from .integrations.silken.astro_calibration_edge import KIND as ASTRO_CALIBRATION
        if binding["conversion"].get("kind") == ASTRO_CALIBRATION:
            from .integrations.silken.astro_calibration_edge import conversion_settings
            from .integrations.silken.preparation import run_cutout_calibration
            from .workflows import validate_value
            calibration = conversion_settings(binding["conversion"])
            raw_binding = {key: val for key, val in binding.items() if key not in {"conversion", "conversionId"}}
            raw_binding["port"] = {**binding["projection"], "name": "cube"}
            cube = prepare_inputs({"sourceValue": envelope}, [raw_binding], context=parameters)["cube"]
            result = run_cutout_calibration(parameters={**parameters, "calibration": calibration}, cube=cube)
            value = result["cutouts"]
            validate_value(value, binding["port"])
        else:
            value = prepare_inputs({"sourceValue": envelope}, [binding], context=parameters)[binding["port"]["name"]]
        private_json(directory / f"{task_id}.outputs.json", {"convertedValue": value})
        mark("completed")
        return value
    except Exception as exc:
        mark("cancelled" if isinstance(exc, StepCancelled) else "failed", public_error(exc))
        raise


def dispatch(adapter_id: str, parameters: dict, inputs: dict, *, _numeric_passthrough: set[str] | None = None) -> dict:
    from .registry import approved_callable, catalog
    from .workflows import validate_value
    if not isinstance(parameters, dict) or not isinstance(inputs, dict):
        raise ValidationError("Task parameters and inputs must be JSON objects")
    entry = catalog(refresh_published=True).get(adapter_id)
    if entry is None:
        raise ValidationError("Adapter is not registered")
    declared = [field["name"] for field in entry.inputs]
    if set(inputs) != set(declared):
        raise ValidationError("Task inputs do not match the approved adapter")
    approved_callable(entry.callable, declared)
    for port in entry.inputs:
        installed = variable(port, "Installed input")
        if port["name"] in (_numeric_passthrough or set()):
            from .conversions import validate_numeric_passthrough
            validate_numeric_passthrough(inputs[port["name"]], installed)
        else:
            validate_value(inputs[port["name"]], installed)
    state_path = None
    if parameters.get("taskId") and os.environ.get("TRAIL_SLICE_DIR"):
        task_id = identifier(parameters["taskId"], "Task ID")
        state_path = Path(os.environ["TRAIL_SLICE_DIR"]) / f"{task_id}.state.json"
    def mark(status, error=None):
        if state_path is None:
            return
        prior = json.loads(state_path.read_text()) if state_path.exists() else {}
        value = {**prior, "adapter": adapter_id, "status": status, "updatedAt": time.time()}
        if error:
            value["error"] = error
        else:
            value.pop("error", None)
        private_json(state_path, value)
    mark("running")
    try:
        if state_path is not None and ((state_path.parent / "cancel").exists() or (state_path.parent.parent / "cancel").exists()):
            raise StepCancelled("Slice cancelled before starting this task")
        result = entry.callable(parameters=parameters, **inputs)
        if not isinstance(result, dict) or set(result) != {field["name"] for field in entry.outputs}:
            raise ValidationError("Adapter returned undeclared outputs")
        for port in entry.outputs:
            if port["name"] not in getattr(entry, "configurable_outputs", frozenset()):
                validate_value(result[port["name"]], variable(port, "Installed output"))
        json_data(result, max_bytes=4_194_304)
        if state_path is not None:
            private_json(state_path.with_name(task_id + ".outputs.json"), result)
        mark("completed")
        return result
    except Exception as exc:
        mark("cancelled" if isinstance(exc, StepCancelled) else "failed", public_error(exc))
        raise
