"""Bounded data-only tool declarations accepted from authenticated clients."""

from __future__ import annotations

import json
import keyword
import math
import re
from typing import Any

from .type_catalog import BASE_TYPES, SEMANTIC_TYPES
from .value_schema import SchemaError, check_port_schema

IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
ADAPTER_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,95}$")
TYPES = set(BASE_TYPES)
CARDINALITIES = {"one", "optional", "many", "unknown"}
RESERVED = {"self", "config", "config_json", "log", "metadata", "connections", "run", "runQuantum", "ConfigClass", "_DefaultName", "init", "inputs", "outputs", "json", "pexConfig", "pipeBase", "cT", "dispatch", "parameters", "values", "unwrap_value", "wrap_value", "prepare_inputs", "dispatch_bound"}


class ValidationError(ValueError):
    """The submitted metadata cannot be compiled safely or meaningfully."""


def json_data(value: Any, *, max_bytes: int = 1_048_576, max_depth: int = 320) -> Any:
    """Reject exotic objects, huge payloads, nonfinite values and excessive nesting."""
    def visit(item: Any, depth: int) -> None:
        if depth > max_depth:
            raise ValidationError("JSON nesting exceeds the supported limit")
        if item is None or type(item) in (str, bool, int):
            if isinstance(item, str) and len(item) > 65536:
                raise ValidationError("JSON string is too long")
            return
        if type(item) is float:
            if not math.isfinite(item):
                raise ValidationError("All numbers must be finite")
            return
        if type(item) is list:
            if len(item) > 10000:
                raise ValidationError("JSON array has too many entries")
            for child in item:
                visit(child, depth + 1)
            return
        if type(item) is dict:
            if len(item) > 256 or any(type(k) is not str for k in item):
                raise ValidationError("Object keys must be strings and limited to 256")
            for child in item.values():
                visit(child, depth + 1)
            return
        raise ValidationError("Only JSON data types are accepted")
    visit(value, 0)
    if len(json.dumps(value, allow_nan=False).encode()) > max_bytes:
        raise ValidationError("JSON request is too large")
    return value


def identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value) or keyword.iskeyword(value) or value in RESERVED or value.startswith("_"):
        raise ValidationError(f"{label} must be a nonreserved identifier (letters, digits, underscore)")
    return value


def variable(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError(f"{label} must be an object")
    allowed = {"name", "dataset", "type", "required", "cardinality", "description", "defaultValue", "units", "nestedSchema", "fileSchema", "semanticType", "mediaType", "nullable"}
    if set(value) - allowed:
        raise ValidationError(f"Unknown {label} field: {sorted(set(value) - allowed)[0]}")
    name = identifier(value.get("name"), f"{label}.name")
    dataset = identifier(value.get("dataset", name), f"{label}.dataset")
    dtype = value.get("type", "any")
    cardinality = value.get("cardinality", "one")
    if not isinstance(dtype, str) or dtype not in TYPES or not isinstance(cardinality, str) or cardinality not in CARDINALITIES:
        raise ValidationError(f"Unsupported type or cardinality for {name}")
    required = value.get("required", True)
    if type(required) is not bool:
        raise ValidationError("required must be boolean")
    if "nullable" in value and type(value["nullable"]) is not bool:
        raise ValidationError("nullable must be boolean")
    description = value.get("description", "")
    if not isinstance(description, str) or len(description) > 2048:
        raise ValidationError("Description must contain at most 2048 characters")
    if "semanticType" in value and (not isinstance(value["semanticType"], str) or value["semanticType"] not in SEMANTIC_TYPES):
        raise ValidationError("semanticType must be a supported astronomy data type")
    if "mediaType" in value and (not isinstance(value["mediaType"], str) or len(value["mediaType"]) > 128 or not re.fullmatch(r"[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*", value["mediaType"])):
        raise ValidationError("mediaType must be a bounded lowercase MIME type")
    if "units" in value and (not isinstance(value["units"], str) or len(value["units"]) > 64 or any(ord(c) < 32 for c in value["units"])):
        raise ValidationError("units must be a bounded text label")
    if "nestedSchema" in value and not isinstance(value["nestedSchema"], dict):
        raise ValidationError("nestedSchema must be a JSON object")
    if "fileSchema" in value and not isinstance(value["fileSchema"], dict):
        raise ValidationError("fileSchema must be a JSON object")
    result = dict(value, name=name, dataset=dataset, type=dtype, cardinality=cardinality, required=required, description=description)
    json_data(result, max_bytes=32768)
    try:
        check_port_schema(result)
    except SchemaError as exc:
        raise ValidationError(str(exc)) from exc
    return result


def task_manifest(request: Any, allowed_adapters: set[str]) -> dict[str, Any]:
    json_data(request)
    if not isinstance(request, dict) or set(request) - {"schemaVersion", "task"} or request.get("schemaVersion") != 1:
        raise ValidationError("Expected schemaVersion 1 and task")
    task = request.get("task")
    if not isinstance(task, dict) or set(task) - {"id", "adapter", "description", "inputs", "outputs"}:
        raise ValidationError("Task contains unsupported fields")
    task_id = identifier(task.get("id"), "task.id")
    adapter = task.get("adapter")
    if not isinstance(adapter, str) or not ADAPTER_ID.fullmatch(adapter) or adapter not in allowed_adapters:
        raise ValidationError("Adapter is not registered on this server")
    description = task.get("description", "")
    if not isinstance(description, str) or len(description) > 2048:
        raise ValidationError("Task description must contain at most 2048 characters")
    fields = {}
    names: set[str] = set()
    for kind in ("inputs", "outputs"):
        entries = task.get(kind, [])
        if not isinstance(entries, list) or len(entries) > 32:
            raise ValidationError("A task supports at most 32 input and output connections")
        fields[kind] = [variable(item, f"{kind}[{i}]") for i, item in enumerate(entries)]
        for item in fields[kind]:
            if item["name"] in names:
                raise ValidationError("Input and output connection names must be distinct")
            names.add(item["name"])
    if not fields["outputs"]:
        raise ValidationError("At least one output connection is required")
    return {"id": task_id, "adapter": adapter, "description": description, **fields}
