"""Generic run declarations: approved typed graphs plus independent slice inputs."""

from __future__ import annotations

from typing import Any
import copy
import math
import re

from .compiler import compile_graph
from .metadata import ValidationError, json_data, variable
from .projections import destination_assembly_issues
from .registry import catalog, preset_catalog
from .value_schema import SchemaError, check_port_schema, validate_schema_value, json_equal

RESERVED_PARAMETERS = {"identity", "jobId", "sliceId", "taskId", "sourcePort"}


def validate_value(value: Any, port: dict) -> None:
    """Validate each declared value, including recursive JSON items and dtype."""
    try:
        check_port_schema(port)
    except SchemaError as exc:
        raise ValidationError(str(exc)) from exc
    if value is None and (port.get("nullable") is True or port["cardinality"] == "optional" or not port["required"]):
        schema = port.get("nestedSchema", {})
        if isinstance(schema, dict) and ("const" in schema or "enum" in schema):
            try:
                validate_schema_value(value, {**schema, "nullable": True}, port["name"])
            except SchemaError as exc:
                raise ValidationError(str(exc)) from exc
        return
    dtype = port["type"]
    validators = {
        "any": lambda value: True,
        "string": lambda value: type(value) is str,
        "integer": lambda value: type(value) is int,
        "number": lambda value: type(value) is int or (type(value) is float and math.isfinite(value)),
        "boolean": lambda value: type(value) is bool,
        "array": lambda value: type(value) is list,
        "object": lambda value: type(value) is dict,
        "file": lambda value: type(value) in (str, dict),
        "table": lambda value: type(value) in (dict, list),
        "json": lambda value: True,  # json_data checks the complete request/envelope.
        "argv": lambda value: type(value) is list and all(type(item) is str for item in value),
        "directory": lambda value: type(value) in (str, dict),
    }
    values = value if port["cardinality"] == "many" and type(value) is list else [value]
    if port["cardinality"] == "many" and type(value) is not list:
        raise ValidationError(f"External input {port['name']} requires an array of values")
    for index, item in enumerate(values):
        if not ((item is None and port.get("nullable") is True) or validators[dtype](item)):
            location = port["name"] + (f"[{index}]" if port["cardinality"] == "many" else "")
            raise ValidationError(f"External input {location} does not match its declared {dtype} type")
    if "nestedSchema" in port:
        for index, item in enumerate(values):
            if item is None and port.get("nullable") is True:
                schema = port["nestedSchema"]
                if isinstance(schema, dict) and ("const" in schema or "enum" in schema):
                    try:
                        validate_schema_value(item, {**schema, "nullable": True}, port["name"])
                    except SchemaError as exc:
                        raise ValidationError(str(exc)) from exc
                continue
            location = f"{port['name']}" + (f"[{index}]" if port["cardinality"] == "many" else "")
            try:
                validate_schema_value(item, port["nestedSchema"], location)
            except SchemaError as exc:
                raise ValidationError(str(exc)) from exc


def enrich_registered_output_schemas(pipeline: Any, entries: dict) -> Any:
    """Fill only explicitly opted-in additive schema omissions from server truth.

    Existing saved graphs can omit newly documented output structure. They may
    not replace that structure or change any installed port's base contract.
    """
    result = copy.deepcopy(pipeline)
    if not isinstance(result, dict) or not isinstance(result.get("tasks"), list):
        return result
    for task in result["tasks"]:
        if not isinstance(task, dict):
            continue
        adapter = entries.get(task.get("adapter")) if isinstance(task.get("adapter"), str) else None
        if adapter is None or not isinstance(task.get("outputs", []), list):
            continue
        compatible = getattr(adapter, "allow_omitted_output_schema", frozenset())
        installed = {item["name"]: item for item in adapter.outputs}
        for raw in task.get("outputs", []):
            if not isinstance(raw, dict) or type(raw.get("name")) is not str or raw["name"] not in compatible:
                continue
            name = raw["name"]
            if "nestedSchema" in raw:
                # Upgrade only the exact, previously shipped Orchard v2 Cube
                # contract. Do not accept user-modified schemas or touch v1.
                if task.get("adapter") != "candiapl.cutout.v2" or name != "cube":
                    continue
                from .integrations.silken.schemas import CONNECTED_CUTOUT_SCHEMA, CUTOUT_SCHEMA
                if (not json_equal(raw["nestedSchema"], CUTOUT_SCHEMA)
                        or not json_equal(installed[name].get("nestedSchema"), CONNECTED_CUTOUT_SCHEMA)):
                    continue
            declared, current = variable(raw, "Declared output"), variable(installed[name], "Installed output")
            fields = ("type", "cardinality", "required", "units", "semanticType", "mediaType")
            if (all(declared.get(key) == current.get(key) for key in fields)
                    and bool(declared.get("nullable")) == bool(current.get("nullable"))):
                raw["nestedSchema"] = copy.deepcopy(current["nestedSchema"])
    return result


def validate_registered_contracts(graph: dict, entries: dict) -> None:
    """Compilation may draft contracts; execution must match installed callables."""
    for task in graph["tasks"]:
        adapter = entries[task["adapter"]]
        for kind in ("inputs", "outputs"):
            declared = {port["name"]: port for port in task[kind]}
            installed = {port["name"]: variable(port, "Installed adapter port") for port in getattr(adapter, kind)}
            if declared.keys() != installed.keys():
                raise ValidationError(f"Task {task['id']} {kind} must match the registered adapter")
            for name, port in declared.items():
                if port["cardinality"] == "unknown":
                    raise ValidationError(f"Task {task['id']}.{name} needs a known cardinality")
                if kind == "outputs" and name in getattr(adapter, "configurable_outputs", frozenset()):
                    check_port_schema(port)
                    continue
                if any(port[field] != installed[name][field] for field in ("type", "cardinality", "required")):
                    raise ValidationError(f"Task {task['id']}.{name} changes a registered port type or cardinality")
                if bool(port.get("nullable")) != bool(installed[name].get("nullable")):
                    raise ValidationError(f"Task {task['id']}.{name} changes registered nullable")
                for field in ("units", "semanticType", "mediaType", "nestedSchema", "fileSchema", "defaultValue"):
                    # Only installed adapters can opt an additive output schema
                    # into legacy omission compatibility. Types, inputs, explicit
                    # schemas and every other constraint stay exact.
                    if (field == "nestedSchema" and kind == "outputs" and field not in port
                            and name in getattr(adapter, "allow_omitted_output_schema", frozenset())):
                        continue
                    matches = json_equal(port.get(field), installed[name].get(field))
                    if field == "defaultValue":
                        # Presence matters: an explicit null differs from no default.
                        import json
                        matches = ((field in port) == (field in installed[name])
                                   and json.dumps(port.get(field), sort_keys=True, allow_nan=False)
                                   == json.dumps(installed[name].get(field), sort_keys=True, allow_nan=False))
                    if not matches:
                        raise ValidationError(f"Task {task['id']}.{name} changes registered {field}")


def validate_job(value: Any) -> dict:
    json_data(value, max_bytes=1_048_576)
    entries = catalog(refresh_published=True)
    if isinstance(value, dict) and isinstance(value.get("pipeline"), str):
        preset = preset_catalog().get(value["pipeline"])
        if preset is None:
            raise ValidationError("Pipeline preset is not enabled on this server")
        return preset.prepare(request=value, entries=entries)
    if not isinstance(value, dict) or set(value) - {"schemaVersion", "pipeline", "name", "slices", "pipelineLibrary"} or value.get("schemaVersion") != 1:
        raise ValidationError("Expected schemaVersion 1, a declared pipeline graph, and slices")
    origin = value.get("pipelineLibrary")
    if origin is not None:
        if (not isinstance(origin, dict) or set(origin) != {"id", "revision", "contentHash", "collection"}
                or not isinstance(origin["id"], str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", origin["id"])
                or type(origin["revision"]) is not int or origin["revision"] < 1
                or not isinstance(origin["contentHash"], str) or not re.fullmatch(r"[a-f0-9]{64}", origin["contentHash"])
                or origin["collection"] not in {"private", "candiapl", "community"}):
            raise ValidationError("Pipeline library origin must name an exact immutable revision")
    compiled = compile_graph({"schemaVersion": 1, "pipeline": enrich_registered_output_schemas(value.get("pipeline"), entries)}, set(entries))
    graph = compiled["manifest"]
    assembly_issues = destination_assembly_issues(graph)
    if assembly_issues:
        raise ValidationError(assembly_issues[0]["message"])
    validate_registered_contracts(graph, entries)
    name = value.get("name", graph["id"])
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValidationError("Job name must contain 1–120 characters")
    slices = value.get("slices")
    if not isinstance(slices, list) or not 1 <= len(slices) <= 1000:
        raise ValidationError("A pipeline job requires 1–1000 independent slices")
    task_ids = {task["id"] for task in graph["tasks"]}
    ports = {(task["id"], port["name"]): port for task in graph["tasks"] for port in task["inputs"]}
    externals = {(item["task"], item["input"]) for item in graph["externalInputs"]}
    normalized, ids = [], set()
    for index, slice_ in enumerate(slices):
        if not isinstance(slice_, dict) or set(slice_) - {"id", "parameters", "inputs"}:
            raise ValidationError("A slice accepts only id, per-task parameters, and external inputs")
        id_ = slice_.get("id", f"item-{index + 1}")
        if not isinstance(id_, str) or not 1 <= len(id_) <= 128 or id_ in ids or any(ord(c) < 32 for c in id_):
            raise ValidationError("Slice IDs must be unique bounded strings")
        ids.add(id_)
        parameters = copy.deepcopy(slice_.get("parameters", {}))
        if not isinstance(parameters, dict) or set(parameters) - task_ids:
            raise ValidationError("Slice parameters must name declared tasks")
        for configuration in parameters.values():
            if not isinstance(configuration, dict) or RESERVED_PARAMETERS & set(configuration):
                raise ValidationError("Parameters must be data objects; execution identity is server-controlled")
        for task in graph["tasks"]:
            if task["adapter"] == "candiapl.source.v1":
                from .integrations.silken.sources import source_parameters
                parameters[task["id"]] = source_parameters(parameters.get(task["id"], {}), task["outputs"][0])
        from .integrations.silken.orchard_inputs import validate_connected_graph
        validate_connected_graph(graph, parameters)
        inputs = copy.deepcopy(slice_.get("inputs", {}))
        if not isinstance(inputs, dict) or set(inputs) - task_ids:
            raise ValidationError("External inputs must name declared tasks")
        supplied = set()
        for task_id, values in inputs.items():
            if not isinstance(values, dict):
                raise ValidationError("External inputs must map input names to values")
            for input_name, data in values.items():
                key = (task_id, input_name)
                if key not in externals:
                    raise ValidationError("Only explicitly declared external inputs can be ingested")
                validate_value(data, ports[key])
                supplied.add(key)
        for key in externals - supplied:
            if "defaultValue" in ports[key]:
                default = copy.deepcopy(ports[key]["defaultValue"])
                validate_value(default, ports[key])
                inputs.setdefault(key[0], {})[key[1]] = default
            elif ports[key]["required"] and ports[key]["cardinality"] != "optional":
                raise ValidationError(f"Slice {id_} is missing external input {key[0]}.{key[1]}")
        normalized.append({"id": id_, "target": {"id": id_}, "parameters": parameters, "inputs": inputs})
    return {"schemaVersion": 1, "pipeline": graph, "name": name.strip(), "slices": normalized,
            **({"pipelineLibrary": copy.deepcopy(origin)} if origin is not None else {})}


def persisted_job(value: dict) -> dict:
    """Expand stored shorthand through its explicitly enabled integration."""
    if isinstance(value.get("pipeline"), str):
        return validate_job(value)
    return value
