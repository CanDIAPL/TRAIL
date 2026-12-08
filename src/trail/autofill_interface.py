"""Project a model-selected JSON configuration into cited data ports.

This changes review metadata only. It does not install an invocation adapter,
coerce a runtime value, or treat a transport filename as its scientific data.
"""
from __future__ import annotations

import copy

from .metadata import ValidationError, variable
from .autofill_diagnostics import SuggestionValidationError

_PHYSICAL_TYPES = {"array", "object", "string", "integer", "number", "boolean"}
_ROOT_FIELDS = {"type", "properties", "required", "additionalProperties", "title", "description", "$comment", "$schema"}
_SCOPE_FIELDS = {"$ref", "$dynamicRef", "$recursiveRef", "$id", "$anchor", "$dynamicAnchor", "$recursiveAnchor"}


def publication_projection_context():
    """Publish exactly the restrictions enforced by configuration projection."""
    return {
        "selectionKeys": ["kind", "configurationPort", "transportInputs"],
        "advisoryArtifacts": {"kind": "documented-artifacts", "portType": "file", "invocationMode": "unknown",
            "meaning": "Cited scientific file inputs/outputs for draft review, not a verified runnable binding."},
        "configurationPortMustNameAnActualInput": True,
        "transportInputs": {"maximum": 16, "distinctActualInputsOnly": True, "configurationPortExcluded": True},
        "container": {"type": "object", "cardinality": "one", "nullable": False, "defaultValueForbidden": True},
        "rootSchema": {
            "type": "object", "minDocumentedProperties": 1, "maxDocumentedProperties": 32,
            "allowedKeys": sorted(_ROOT_FIELDS), "additionalProperties": "boolean only",
            "required": "An array containing only names of declared properties.",
        },
        "properties": {
            "physicalTypes": sorted(_PHYSICAL_TYPES),
            "nullable": "At most one physical type plus null.",
            "names": "Safe distinct identifiers that do not collide with retained input/output ports.",
            "scopedKeywordsForbiddenAtAnyDepth": sorted(_SCOPE_FIELDS),
            "recursiveArrayItemsRequired": True,
            "preserveSupportedConstraintsDefaultsAndNullability": True,
        },
        "projectedInputLimit": 32,
        "evidence": "Every port needs inspected-source evidence. The configuration container's citations accompany its derived fields.",
        "unsafeProjection": (
            "Do not remove source-established root defaults, nullability, cross-field constraints or scoped references "
            "to make projection pass. Do not relabel a structured JSON configuration as direct. If its data contract "
            "cannot safely be established, use unknown I/O with an explicit review reason and preserve supported metadata."
        ),
    }


def _has_scoped_reference(value):
    # Relocating a child changes the meaning of parent-relative schema
    # references. Fail closed rather than rewrite or fetch their targets.
    if isinstance(value, dict):
        return bool(set(value) & _SCOPE_FIELDS) or any(_has_scoped_reference(item) for item in value.values())
    return isinstance(value, list) and any(_has_scoped_reference(item) for item in value)


def publication_interface(suggestion, selection):
    if not isinstance(selection, dict) or selection.get("kind") not in {"direct", "json-configuration", "documented-artifacts", "unknown"}:
        raise SuggestionValidationError("publication_interface_kind", "dataInterface", "Publication Auto-fill requires an explicit data interface")
    kind = selection["kind"]
    if kind != "json-configuration":
        if set(selection) != {"kind"}:
            raise SuggestionValidationError("publication_interface_shape", "dataInterface", "Direct publication data interface has unsupported fields")
        if kind == "unknown" and (suggestion["inputs"] or suggestion["outputs"]):
            raise SuggestionValidationError("publication_interface_unknown_ports", "dataInterface", "An unknown publication interface cannot invent data ports")
        _require_citations(suggestion)
        if kind == "documented-artifacts":
            ports = suggestion["inputs"] + suggestion["outputs"]
            if (not ports or any(port["type"] != "file" for port in ports)
                    or suggestion["invocation"].get("mode") != "unknown"):
                raise SuggestionValidationError("publication_advisory_artifacts", "dataInterface",
                    "Draft artifact analysis supports cited File ports only and cannot specify invocation")
            result = copy.deepcopy(suggestion)
            result["warnings"].insert(0, "These file requirements describe the inspected reader/writer only. This draft has no verified executable binding.")
            return result
        return suggestion
    if (set(selection) != {"kind", "configurationPort", "transportInputs"}
            or not isinstance(selection["configurationPort"], str)
            or not isinstance(selection["transportInputs"], list)
            or len(selection["transportInputs"]) > 16
            or any(not isinstance(name, str) for name in selection["transportInputs"])
            or len(set(selection["transportInputs"])) != len(selection["transportInputs"])):
        raise SuggestionValidationError("publication_configuration_selection", "dataInterface", "JSON configuration interface has an invalid selection")
    _require_citations(suggestion)
    by_name = {port["name"]: port for port in suggestion["inputs"]}
    name = selection["configurationPort"]
    transport = set(selection["transportInputs"])
    if name not in by_name or name in transport or not transport <= set(by_name):
        raise SuggestionValidationError("publication_configuration_binding", "dataInterface.configurationPort", "JSON configuration selection does not identify actual input ports")
    container = by_name[name]
    schema = container.get("nestedSchema")
    checks = [
        (container["type"] == "object", "type", "configuration.type"),
        (container["cardinality"] == "one", "cardinality", "configuration.cardinality"),
        (isinstance(schema, dict) and schema.get("type") == "object"
         and isinstance(schema.get("properties"), dict) and bool(schema["properties"]),
         "schema_shape", "configuration.nestedSchema"),
    ]
    for valid, category, location in checks:
        if not valid:
            raise SuggestionValidationError("publication_configuration_" + category, location, "JSON configuration properties cannot be projected safely")
    checks = [
        (len(schema["properties"]) <= 32 and not set(schema) - _ROOT_FIELDS,
         "schema_fields", "configuration.nestedSchema"),
        (type(schema.get("additionalProperties", True)) is bool,
         "additional_properties", "configuration.additionalProperties"),
        (container.get("nullable") is not True, "nullable", "configuration.nullable"),
        ("defaultValue" not in container, "default", "configuration.defaultValue"),
        (not _has_scoped_reference(schema["properties"]), "references", "configuration.properties"),
    ]
    for valid, category, location in checks:
        if not valid:
            raise SuggestionValidationError("publication_configuration_" + category, location, "JSON configuration properties cannot be projected safely")
    required = schema.get("required", [])
    if (not isinstance(required, list) or any(not isinstance(key, str) for key in required)
            or not set(required) <= set(schema["properties"])):
        raise SuggestionValidationError("publication_configuration_required", "configuration.required", "JSON configuration requirements are not established")
    parents = [row for row in suggestion["evidence"] if row["direction"] == "input" and row["name"] == name]
    result = copy.deepcopy(suggestion)
    result["inputs"] = [port for port in result["inputs"] if port["name"] not in transport | {name}]
    result["evidence"] = [row for row in result["evidence"] if row["direction"] != "input" or row["name"] not in transport | {name}]
    names = {port["name"] for direction in ("inputs", "outputs") for port in result[direction]}
    projected = []
    for index, (field, value) in enumerate(schema["properties"].items()):
        if not isinstance(field, str) or not isinstance(value, dict) or field in names:
            raise SuggestionValidationError("publication_configuration_field", f"configuration.properties[{index}]", "JSON configuration fields need distinct supported names")
        dtype = value.get("type")
        nullable = isinstance(dtype, list) and "null" in dtype
        types = [item for item in dtype if item != "null"] if isinstance(dtype, list) else [dtype]
        if len(types) != 1 or not isinstance(types[0], str) or types[0] not in _PHYSICAL_TYPES:
            raise SuggestionValidationError("publication_configuration_field_type", f"configuration.properties[{index}]", "JSON configuration field type is not established")
        description = value.get("description")
        if not isinstance(description, str) or not description:
            description = "The " + field + " field of the documented JSON configuration."
        port = {"name": field, "type": types[0], "required": container["required"] and field in required,
                "cardinality": "one", "description": description, "nestedSchema": copy.deepcopy(value)}
        if nullable:
            port["nullable"] = True
        if "default" in value:
            port["defaultValue"] = copy.deepcopy(value["default"])
        try:
            projected.append(variable(port, "Configuration data field"))
        except ValidationError:
            raise SuggestionValidationError("publication_configuration_field_schema", f"configuration.properties[{index}].nestedSchema", "JSON configuration field schema is not supported") from None
        names.add(field)
        # At most three actual container citations are repeated per child.
        # Their inspected line ranges remain unchanged, rather than invented
        # narrower source positions for the derived display metadata.
        result["evidence"].extend({**copy.deepcopy(row), "name": field} for row in parents[:3])
    if len(result["inputs"]) + len(projected) > 32:
        raise SuggestionValidationError("publication_port_collection", "inputs", "JSON configuration exposes too many data fields")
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
        raise SuggestionValidationError("publication_port_evidence", "evidence", "Every publication data port requires an inspected-source citation")
