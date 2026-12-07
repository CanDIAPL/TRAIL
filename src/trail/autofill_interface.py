"""Project a model-selected JSON configuration into cited data ports.

This changes review metadata only. It does not install an invocation adapter,
coerce a runtime value, or treat a transport filename as its scientific data.
"""
from __future__ import annotations

import copy

from .metadata import ValidationError, variable

_PHYSICAL_TYPES = {"array", "object", "string", "integer", "number", "boolean"}
_ROOT_FIELDS = {"type", "properties", "required", "additionalProperties", "title", "description", "$comment", "$schema"}
_SCOPE_FIELDS = {"$ref", "$dynamicRef", "$recursiveRef", "$id", "$anchor", "$dynamicAnchor", "$recursiveAnchor"}


def _has_scoped_reference(value):
    # Relocating a child changes the meaning of parent-relative schema
    # references. Fail closed rather than rewrite or fetch their targets.
    if isinstance(value, dict):
        return bool(set(value) & _SCOPE_FIELDS) or any(_has_scoped_reference(item) for item in value.values())
    return isinstance(value, list) and any(_has_scoped_reference(item) for item in value)


def publication_interface(suggestion, selection):
    if not isinstance(selection, dict) or selection.get("kind") not in {"direct", "json-configuration", "unknown"}:
        raise ValidationError("Publication Auto-fill requires an explicit data interface")
    kind = selection["kind"]
    if kind != "json-configuration":
        if set(selection) != {"kind"}:
            raise ValidationError("Direct publication data interface has unsupported fields")
        if kind == "unknown" and (suggestion["inputs"] or suggestion["outputs"]):
            raise ValidationError("An unknown publication interface cannot invent data ports")
        _require_citations(suggestion)
        return suggestion
    if (set(selection) != {"kind", "configurationPort", "transportInputs"}
            or not isinstance(selection["configurationPort"], str)
            or not isinstance(selection["transportInputs"], list)
            or len(selection["transportInputs"]) > 16
            or any(not isinstance(name, str) for name in selection["transportInputs"])
            or len(set(selection["transportInputs"])) != len(selection["transportInputs"])):
        raise ValidationError("JSON configuration interface has an invalid selection")
    _require_citations(suggestion)
    by_name = {port["name"]: port for port in suggestion["inputs"]}
    name = selection["configurationPort"]
    transport = set(selection["transportInputs"])
    if name not in by_name or name in transport or not transport <= set(by_name):
        raise ValidationError("JSON configuration selection does not identify actual input ports")
    container = by_name[name]
    schema = container.get("nestedSchema")
    if (container["type"] != "object" or container["cardinality"] != "one"
            or not isinstance(schema, dict) or schema.get("type") != "object"
            or not isinstance(schema.get("properties"), dict) or not schema["properties"]
            or len(schema["properties"]) > 32 or set(schema) - _ROOT_FIELDS
            or type(schema.get("additionalProperties", True)) is not bool
            or container.get("nullable") is True or "defaultValue" in container
            or _has_scoped_reference(schema["properties"])):
        raise ValidationError("JSON configuration properties cannot be projected safely")
    required = schema.get("required", [])
    if (not isinstance(required, list) or any(not isinstance(key, str) for key in required)
            or not set(required) <= set(schema["properties"])):
        raise ValidationError("JSON configuration requirements are not established")
    parents = [row for row in suggestion["evidence"] if row["direction"] == "input" and row["name"] == name]
    result = copy.deepcopy(suggestion)
    result["inputs"] = [port for port in result["inputs"] if port["name"] not in transport | {name}]
    result["evidence"] = [row for row in result["evidence"] if row["direction"] != "input" or row["name"] not in transport | {name}]
    names = {port["name"] for direction in ("inputs", "outputs") for port in result[direction]}
    projected = []
    for field, value in schema["properties"].items():
        if not isinstance(field, str) or not isinstance(value, dict) or field in names:
            raise ValidationError("JSON configuration fields need distinct supported names")
        dtype = value.get("type")
        nullable = isinstance(dtype, list) and "null" in dtype
        types = [item for item in dtype if item != "null"] if isinstance(dtype, list) else [dtype]
        if len(types) != 1 or not isinstance(types[0], str) or types[0] not in _PHYSICAL_TYPES:
            raise ValidationError("JSON configuration field type is not established")
        description = value.get("description")
        if not isinstance(description, str) or not description:
            description = "The " + field + " field of the documented JSON configuration."
        port = {"name": field, "type": types[0], "required": container["required"] and field in required,
                "cardinality": "one", "description": description, "nestedSchema": copy.deepcopy(value)}
        if nullable:
            port["nullable"] = True
        if "default" in value:
            port["defaultValue"] = copy.deepcopy(value["default"])
        projected.append(variable(port, "Configuration data field"))
        names.add(field)
        # At most three actual container citations are repeated per child.
        # Their inspected line ranges remain unchanged, rather than invented
        # narrower source positions for the derived display metadata.
        result["evidence"].extend({**copy.deepcopy(row), "name": field} for row in parents[:3])
    if len(result["inputs"]) + len(projected) > 32:
        raise ValidationError("JSON configuration exposes too many data fields")
    result["inputs"] = projected + result["inputs"]
    result["invocation"] = {"mode": "json"}
    message = "Exposed the documented JSON configuration fields as data inputs. CLI configuration-file and output-location controls remain transport details; executable bindings still require manual review."
    result["warnings"].append(message)
    if schema.get("additionalProperties") is not False:
        result["warnings"].append("The source may accept additional configuration keys beyond the documented properties; review the complete configuration contract.")
    return result


def _require_citations(suggestion):
    cited = {(row["direction"], row["name"]) for row in suggestion["evidence"]}
    missing = {(direction.removesuffix("s"), port["name"])
               for direction in ("inputs", "outputs") for port in suggestion[direction]} - cited
    if missing:
        raise ValidationError("Every publication data port requires an inspected-source citation")
