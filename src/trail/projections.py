"""Literal JSON path selection for declared graph edges, never executable syntax.

One connection loads the stored root envelope. Each destination receives its own
selected JSON value; selecting a missing member is an error, even for an optional
destination. Whole-root bindings retain their existing optional/default behavior.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from .metadata import ValidationError, json_data, variable
from .type_catalog import BASE_TYPES
from .value_schema import explicit_json_type, schema_type

MAX_PATH_SEGMENTS = 128
PROJECTION_FIELDS = {"type", "cardinality", "required", "nullable", "units", "semanticType", "mediaType", "nestedSchema", "fileSchema"}
_UNKNOWN = object()
_JSON_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def path_tokens(value: Any) -> list[str | int]:
    if type(value) is not list or len(value) > MAX_PATH_SEGMENTS:
        raise ValidationError(f"Selected output path must be an array of at most {MAX_PATH_SEGMENTS} tokens")
    if any(type(token) not in (str, int) or (type(token) is int and not 0 <= token <= 9007199254740991) for token in value):
        raise ValidationError("Selected output path tokens must be literal string keys or nonnegative safe integer indexes")
    json_data(value, max_bytes=32768)
    return list(value)


def path_label(path: list[str | int]) -> str:
    return json.dumps(path, ensure_ascii=True, separators=(",", ":"))


def _schema_type(schema: Any):
    return schema_type(schema)


def _root_schema(output: dict) -> dict:
    schema = copy.deepcopy(output.get("nestedSchema", {}))
    if "type" not in schema and output["type"] in _JSON_TYPES:
        schema["type"] = output["type"]
    if output.get("nullable"):
        schema["nullable"] = True
    if output.get("units") and output["type"] in {"array", "number", "integer"} and not schema.get("units") and not schema.get("x-trail", {}).get("units"):
        schema["units"] = output["units"]
    # Cardinality many is one list inside the root envelope, never Butler
    # multiple datasets. nestedSchema describes each declared base value.
    if output["cardinality"] == "many":
        return {"type": "array", "items": schema}
    return schema


def _selected_schema(output: dict, path: list[str | int]):
    current = _root_schema(output)
    for index, token in enumerate(path):
        dtype, _nullable = _schema_type(current)
        if dtype is None:
            return _UNKNOWN
        if type(token) is str:
            if dtype != "object":
                raise ValidationError(f"Selected output path {path_label(path[:index + 1])} requires an object key")
            properties = current.get("properties", {})
            if type(properties) is not dict or token not in properties:
                if current.get("additionalProperties") is False:
                    raise ValidationError(f"Selected output path {path_label(path[:index + 1])} is absent from the closed schema")
                return _UNKNOWN
            current = properties[token]
        else:
            if dtype != "array":
                raise ValidationError(f"Selected output path {path_label(path[:index + 1])} requires an array index")
            prefix = current.get("prefixItems")
            if type(prefix) is list and token < len(prefix):
                current = prefix[token]
            elif current.get("items") is False:
                raise ValidationError(f"Selected output path {path_label(path[:index + 1])} is absent from the closed array schema")
            elif type(current.get("items")) is dict:
                units = current.get("units", current.get("x-trail", {}).get("units"))
                current = copy.deepcopy(current["items"])
                if units and _schema_type(current)[0] in {"array", "number", "integer"} and not current.get("units") and not current.get("x-trail", {}).get("units"):
                    current["units"] = units
            else:
                return _UNKNOWN
    return current


def projection_contract(output: dict, source: dict) -> tuple[list[str | int], dict]:
    """Resolve one edge's effective output contract without trusting UI inference."""
    if type(source) is not dict or set(source) - {"task", "output", "path", "projection"} or not {"task", "output"} <= source.keys():
        raise ValidationError("Each connection must name one source output and destination input")
    path = path_tokens(source.get("path", []))
    explicit = source.get("projection", _UNKNOWN)
    if not path:
        if explicit is not _UNKNOWN:
            raise ValidationError("A whole-output connection must not declare a projection type")
        return path, copy.deepcopy(output)
    if explicit is not _UNKNOWN:
        if type(explicit) is not dict or set(explicit) - PROJECTION_FIELDS or "type" not in explicit:
            raise ValidationError("Projection must declare a type and only supported port constraints")
        declared = variable({"name": "selectedValue", **explicit}, "projection")
        if declared["cardinality"] == "unknown":
            raise ValidationError("Projection cardinality must be known before running")
    else:
        declared = None
    schema = _selected_schema(output, path)
    dtype, nullable = _schema_type(schema)
    wildcard = explicit_json_type(schema)
    if wildcard:
        dtype, nullable = wildcard, True
    if schema is _UNKNOWN or dtype is None:
        if declared is None:
            raise ValidationError(f"Selected output path {path_label(path)} has an unknown schema; declare its projection type")
        return path, declared
    # A path is an assertion that this member exists at execution time. We do
    # not replace absent optional properties/indexes with null/default values.
    inferred = {"name": "selectedValue", "type": "json" if dtype == "null" else dtype,
                "cardinality": "one", "required": True, "nullable": nullable}
    annotation = schema.get("x-trail", {})
    annotation_fields = {"type", "nullable", "units", "semanticType", "mediaType", "dtype", "fileSchema"}
    if type(annotation) is not dict or set(annotation) - annotation_fields:
        raise ValidationError("Selected schema x-trail annotation has unsupported fields")
    if annotation:
        annotated_type = annotation.get("type", inferred["type"])
        representations = {"file": {"string", "object"}, "directory": {"string", "object"},
                           "table": {"object", "array"}, "argv": {"array"},
                           "number": {"integer", "number"}, "json": _JSON_TYPES, "any": _JSON_TYPES}
        if type(annotated_type) is not str or annotated_type not in BASE_TYPES or (not wildcard and dtype not in representations.get(annotated_type, {annotated_type})):
            raise ValidationError("Selected schema x-trail type conflicts with its physical JSON type")
        if annotation.get("nullable") is False and nullable:
            raise ValidationError("Selected schema x-trail nullable conflicts with its JSON type")
        # Precision remains attached to the physical schema node. It is not a
        # top-level Port field and must survive numeric leaf projections.
        inferred.update({key: value for key, value in annotation.items() if key != "dtype"})
    for key in ("units", "semanticType", "mediaType", "fileSchema"):
        if key in schema:
            inferred[key] = schema[key]
    inferred["nestedSchema"] = copy.deepcopy(schema)
    inferred = variable(inferred, "selected output")
    if declared is not None:
        for key in explicit:
            if declared.get(key, False if key == "nullable" else None) != inferred.get(key, False if key == "nullable" else None):
                raise ValidationError(f"Projection {key} conflicts with the known selected output schema")
    return path, inferred


def select_value(root: Any, path: list[str | int], *, label: str) -> Any:
    """Read own JSON members only. No getattr, eval, pointer unescaping or mutation."""
    path = path_tokens(path)
    value = root
    for index, token in enumerate(path):
        location = f"{label} at {path_label(path[:index + 1])}"
        if type(token) is str:
            if type(value) is not dict:
                raise ValidationError(f"Selected output {location} needs an object for its string key")
            if token not in value:
                raise ValidationError(f"Selected output {location} is missing its object key")
            value = value[token]
        else:
            if type(value) is not list:
                raise ValidationError(f"Selected output {location} needs an array for its integer index")
            if token >= len(value):
                raise ValidationError(f"Selected output {location} is missing its array index")
            value = value[token]
    return value


def _validate_selected(value: Any, port: dict, label: str) -> None:
    # Optional describes absent *connections*, not a present JSON null member.
    if value is None:
        if port.get("nullable") is not True and port["type"] not in {"json", "any"}:
            raise ValidationError(f"Selected output {label} is null but destination {port['name']} is not nullable")
        # A present JSON null still obeys an explicit nested schema. Optional
        # describes missing connections and must not bypass that constraint.
        port = {**port, "required": True, "cardinality": "one" if port["cardinality"] == "optional" else port["cardinality"]}
    from .workflows import validate_value
    try:
        validate_value(value, port)
    except ValidationError as exc:
        raise ValidationError(f"Selected output {label}: {exc}") from exc


def prepare_inputs(envelopes: dict, bindings: list[dict], *, context: dict | None = None) -> dict:
    """Unwrap each shared root once, then validate every adapter argument.

    Generated connections are deduplicated by dataset, so Butler also reads the
    root once. Copies isolate destination arguments from producer/other branches.
    """
    from .adapters import unwrap_value
    from .conversions import connection_diagnostics, convert_value, validate_numeric_passthrough
    from .workflows import validate_value
    roots, values = {}, {}
    for binding in bindings:
        port, connection = binding["port"], binding["connection"]
        if connection not in roots:
            raw = envelopes[connection]
            roots[connection] = _UNKNOWN if raw is None else unwrap_value(raw)
        root = roots[connection]
        path = binding.get("path", [])
        if path:
            label = binding["source"] + " " + path_label(path)
            if root is _UNKNOWN:
                raise ValidationError(f"Selected output {label} has no root dataset")
            value = select_value(root, path, label=binding["source"])
            _validate_selected(value, binding["projection"], label)
        else:
            value = copy.deepcopy(port.get("defaultValue")) if root is _UNKNOWN else root
            if root is not _UNKNOWN and "projection" in binding:
                validate_value(value, binding["projection"])
        if "conversion" in binding or "allowNumericMismatch" in binding:
            if root is _UNKNOWN:
                # A missing optional dataset retains the destination's existing
                # default behavior; that default already has the target type.
                validate_value(value, port)
                values[port["name"]] = copy.deepcopy(value)
                continue
            if "projection" not in binding:
                raise ValidationError("A numeric mismatch or conversion needs a connected source contract")
            if "conversion" in binding:
                if "allowNumericMismatch" in binding:
                    raise ValidationError("Choose a converter or acknowledge a numeric mismatch, not both.")
                conversion_context = {**(context or {}), "conversionId": binding.get("conversionId", (context or {}).get("conversionId"))}
                value = convert_value(value, binding["projection"], port, binding["conversion"], _source_validated=True, context=conversion_context)
            else:
                diagnostics = connection_diagnostics(binding["projection"], port, binding)
                if not diagnostics["compatible"]:
                    raise ValidationError(diagnostics["errors"][0]["message"])
                # Presence/null checks were already enforced on the selected
                # source; the compiler preserves destination nullability.
                validate_numeric_passthrough(value, port)
        elif path:
            _validate_selected(value, port, label)
        else:
            validate_value(value, port)
        values[port["name"]] = copy.deepcopy(value)
    return values
