"""Bounded structural JSON contracts and explicit, nonconverting float precision.

This is the supported TRAIL schema subset, not a general JSON Schema engine.
Opaque/advanced schemas remain data; they are never fetched or flattened to an
invented item type. Unsupported constraints fail clearly when execution needs
them. Numeric dtype checks inspect parsed JSON values, never file contents.
"""

from __future__ import annotations

import copy
import json
import math
import struct
from typing import Any


JSON_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
JSON_TYPE_UNION = ["null", "boolean", "integer", "number", "string", "object", "array"]
FLOAT_DTYPES = {"float32": 32, "float64": 64}
ANNOTATIONS = {"title", "description", "$comment", "default", "examples", "$schema", "$id"}
SUPPORTED = {"type", "nullable", "items", "prefixItems", "properties", "required",
             "additionalProperties", "x-trail", "units", "semanticType", "mediaType",
             "minItems", "maxItems", "minLength", "maxLength"} | ANNOTATIONS
TRAIL_FIELDS = {"type", "nullable", "units", "semanticType", "mediaType", "dtype"}


class SchemaError(ValueError):
    """A schema is malformed, unsupported at execution, or rejects a value."""


class ArrayItemsRequired(SchemaError):
    """A declared array is incomplete until its recursive item type is chosen."""


def explicit_json_type(schema: Any) -> str | None:
    """Recognize only an intentional complete JSON/Any wildcard contract."""
    if type(schema) is not dict or set(schema) - ({"type", "x-trail"} | ANNOTATIONS):
        return None
    types, annotation = schema.get("type"), schema.get("x-trail")
    if (type(types) is list and len(types) == len(JSON_TYPE_UNION)
            and all(type(item) is str for item in types) and set(types) == JSON_TYPES
            and type(annotation) is dict and set(annotation) == {"type"}
            and type(annotation["type"]) is str
            and annotation["type"] in {"json", "any"}):
        return annotation["type"]
    return None


def schema_type(schema: Any) -> tuple[str | None, bool]:
    if type(schema) is not dict or any(key in schema for key in ("$ref", "$dynamicRef", "anyOf", "oneOf", "allOf", "not", "if", "then", "else")):
        return None, False
    dtype, nullable = schema.get("type"), schema.get("nullable") is True
    if type(dtype) is list:
        if len(dtype) != 2 or "null" not in dtype or len(set(map(str, dtype))) != 2:
            return None, False
        dtype = next(item for item in dtype if item != "null")
        nullable = True
    if dtype is None and type(schema.get("properties")) is dict:
        dtype = "object"
    if dtype is None and ("items" in schema or "prefixItems" in schema):
        dtype = "array"
    if type(dtype) is not str or dtype not in JSON_TYPES:
        return None, False
    return dtype, nullable or dtype == "null"


def check_port_schema(port: dict) -> None:
    if "nestedSchema" not in port:
        if port["type"] == "array":
            raise ArrayItemsRequired("Array requires an explicit recursive items schema")
        return
    schema = port["nestedSchema"]
    if explicit_json_type(schema):
        if port["type"] not in {"json", "any"}:
            raise SchemaError("An explicit JSON/Any wildcard requires a JSON/Any port")
        return
    physical, _ = schema_type(schema)
    representations = {"file": {"string", "object"}, "directory": {"string", "object"},
                       "table": {"object", "array"}, "argv": {"array"},
                       "number": {"integer", "number"}, "json": JSON_TYPES, "any": JSON_TYPES}
    allowed = representations.get(port["type"], {port["type"]})
    if physical and physical not in allowed and not (physical == "null" and port.get("nullable")):
        raise SchemaError("nestedSchema physical JSON type conflicts with its port type")
    check_schema(schema, force_array=port["type"] == "array")


def check_schema(schema: Any, path: str = "nestedSchema", *, item=False, force_array=False) -> None:
    """Check known field shapes without rewriting legacy or advanced schemas."""
    if type(schema) is bool:
        if item:
            raise ArrayItemsRequired(f"{path} requires an explicit item type; a boolean schema is not an item selection")
        return
    if type(schema) is not dict:
        raise SchemaError(f"{path} must be a schema object or boolean")
    if explicit_json_type(schema):
        return
    if item and (not schema or ("type" not in schema and schema_type(schema)[0] is None)):
        raise ArrayItemsRequired(f"{path} requires an explicit item type; choose a concrete type or deliberate JSON/Any")
    if "type" in schema:
        declared = schema["type"]
        types = declared if type(declared) is list else [declared]
        if not types or any(type(item) is not str or item not in JSON_TYPES for item in types) or len(set(types)) != len(types):
            raise SchemaError(f"{path}.type must name JSON types")
    for minimum, maximum in (("minItems", "maxItems"), ("minLength", "maxLength")):
        for key in (minimum, maximum):
            if key in schema and (type(schema[key]) is not int or not 0 <= schema[key] <= 1_000_000):
                raise SchemaError(f"{path}.{key} must be a bounded nonnegative integer")
        if minimum in schema and maximum in schema and schema[minimum] > schema[maximum]:
            raise SchemaError(f"{path}.{minimum} must not exceed {maximum}")
    if "nullable" in schema and type(schema["nullable"]) is not bool:
        raise SchemaError(f"{path}.nullable must be boolean")
    if "x-trail" in schema:
        annotation = schema["x-trail"]
        if type(annotation) is not dict or set(annotation) - TRAIL_FIELDS:
            raise SchemaError(f"{path}.x-trail has unsupported fields")
        if "nullable" in annotation and type(annotation["nullable"]) is not bool:
            raise SchemaError(f"{path}.x-trail.nullable must be boolean")
        if annotation.get("nullable") is False and schema_type(schema)[1]:
            raise SchemaError(f"{path}.x-trail.nullable conflicts with its physical JSON type")
        if "dtype" in annotation:
            dtype = annotation["dtype"]
            if type(dtype) is not str or dtype not in FLOAT_DTYPES:
                raise SchemaError(f"{path}.x-trail.dtype must be float32 or float64")
            physical, _ = schema_type(schema)
            if physical != "number" or annotation.get("type", "number") != "number":
                raise SchemaError(f"{path}.x-trail.dtype requires physical JSON number; it does not describe file bytes")
    for key in ("properties", "patternProperties", "dependentSchemas", "$defs", "definitions"):
        if key in schema:
            if type(schema[key]) is not dict:
                raise SchemaError(f"{path}.{key} must be an object")
            for name, child in schema[key].items():
                check_schema(child, f"{path}.{key}[{json.dumps(name)}]")
    if "required" in schema:
        required = schema["required"]
        if type(required) is not list or any(type(name) is not str for name in required) or len(required) != len(set(required)):
            raise SchemaError(f"{path}.required must contain distinct string keys")
    declared_types = schema.get("type", [])
    declared_types = declared_types if type(declared_types) is list else [declared_types]
    is_array = force_array or schema_type(schema)[0] == "array" or "array" in declared_types
    if is_array:
        if "items" not in schema or schema["items"] is True or schema["items"] == {}:
            raise ArrayItemsRequired(f"{path} Array requires an explicit recursive items schema")
        if schema["items"] is False and not (type(schema.get("prefixItems")) is list and schema["prefixItems"]):
            raise ArrayItemsRequired(f"{path} items:false requires an explicit nonempty closed tuple")
    for key in ("items", "additionalProperties"):
        if key in schema:
            if key == "items" and type(schema[key]) is list:
                raise ArrayItemsRequired(f"{path}.items must name a concrete item type; use prefixItems for an explicit tuple")
            else:
                check_schema(schema[key], f"{path}.{key}", item=key == "items" and schema[key] is not False)
    if "prefixItems" in schema:
        if type(schema["prefixItems"]) is not list:
            raise SchemaError(f"{path}.prefixItems must be an array of schemas")
        for index, child in enumerate(schema["prefixItems"]):
            check_schema(child, f"{path}.prefixItems[{index}]", item=True)
    # Advanced schemas remain opaque for execution/compatibility, but their
    # schema-bearing containers cannot hide an undeclared Array item type.
    # Examples/defaults are values, not schemas, and are deliberately not walked.
    for key in ("allOf", "anyOf", "oneOf"):
        if key in schema:
            if type(schema[key]) is not list:
                raise SchemaError(f"{path}.{key} must be an array of schemas")
            for index, child in enumerate(schema[key]):
                check_schema(child, f"{path}.{key}[{index}]")
    for key in ("not", "if", "then", "else", "contains", "propertyNames", "unevaluatedProperties", "unevaluatedItems"):
        if key in schema:
            check_schema(schema[key], f"{path}.{key}")
    if "dependencies" in schema:
        if type(schema["dependencies"]) is not dict:
            raise SchemaError(f"{path}.dependencies must be an object")
        for name, child in schema["dependencies"].items():
            if type(child) is list and all(type(item) is str for item in child):
                continue
            check_schema(child, f"{path}.dependencies[{json.dumps(name)}]")


def port_schema(port: dict) -> dict:
    """Describe one port value; cardinality is handled separately by callers."""
    schema = copy.deepcopy(port.get("nestedSchema", {}))
    if "type" not in schema and port["type"] in JSON_TYPES:
        schema["type"] = port["type"]
    if port["type"] == "argv" and not schema:
        schema = {"type": "array", "items": {"type": "string"}}
    return schema


def _precision(value: Any, dtype: str, path: str) -> None:
    if type(value) not in (int, float):
        raise SchemaError(f"{path} must be a number for {dtype}")
    try:
        represented = float(value)
        if dtype == "float32":
            represented = struct.unpack("!f", struct.pack("!f", represented))[0]
    except (OverflowError, struct.error):
        raise SchemaError(f"{path} is outside {dtype} range") from None
    if not math.isfinite(represented) or represented != value:
        raise SchemaError(f"{path} is not exactly representable as {dtype}; implicit rounding is not allowed")


def _json_value(value: Any, path: str, depth=0) -> None:
    if depth > 320:
        raise SchemaError(f"{path} exceeds the supported JSON depth")
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise SchemaError(f"{path} must be finite JSON data")
        return
    if type(value) is list:
        for index, child in enumerate(value):
            _json_value(child, f"{path}[{index}]", depth + 1)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for key, child in value.items():
            _json_value(child, f"{path}[{json.dumps(key)}]", depth + 1)
        return
    raise SchemaError(f"{path} must contain only JSON data")


def validate_schema_value(value: Any, schema: Any, path: str = "$", *, _checked=False) -> None:
    """Validate known JSON shapes recursively and preserve every input value."""
    if not _checked:
        check_schema(schema)
    if explicit_json_type(schema):
        _json_value(value, path)
        return
    if schema is True or schema == {}:
        return
    if schema is False:
        raise SchemaError(f"{path} is forbidden by its schema")
    unsupported = set(schema) - SUPPORTED
    if unsupported:
        raise SchemaError(f"{path} has unsupported schema constraint {sorted(unsupported)[0]}; use an explicit supported contract")
    dtype, nullable = schema_type(schema)
    if value is None and (nullable or schema.get("x-trail", {}).get("nullable") is True):
        return
    matches = {
        "string": type(value) is str, "integer": type(value) is int,
        "number": type(value) in (int, float), "boolean": type(value) is bool,
        "object": type(value) is dict, "array": type(value) is list, "null": value is None,
    }
    if "type" in schema and dtype is None:
        alternatives = schema["type"]
        primitives = {"string", "integer", "number", "boolean", "null"}
        if (type(alternatives) is not list or len(alternatives) < 2
                or any(kind not in primitives for kind in alternatives)):
            raise SchemaError(f"{path} has an unsupported union schema; no implicit type choice is allowed")
        if not any(matches[kind] for kind in alternatives):
            raise SchemaError(f"{path} does not match its declared {' or '.join(alternatives)} types")
    elif dtype and not matches[dtype]:
        raise SchemaError(f"{path} does not match its declared {dtype} type")
    if type(value) is float and not math.isfinite(value):
        raise SchemaError(f"{path} must be finite")
    bounds = ("minLength", "maxLength") if type(value) is str else ("minItems", "maxItems") if type(value) is list else None
    if bounds:
        minimum, maximum = bounds
        if minimum in schema and len(value) < schema[minimum]:
            raise SchemaError(f"{path} is shorter than its declared {minimum}")
        if maximum in schema and len(value) > schema[maximum]:
            raise SchemaError(f"{path} exceeds its declared {maximum}")
    precision = schema.get("x-trail", {}).get("dtype")
    if precision:
        _precision(value, precision, path)
    if type(value) is list:
        items = schema.get("items", True)
        if type(items) is list:
            raise SchemaError(f"{path} uses unsupported legacy tuple items; use explicit prefixItems")
        prefix = schema.get("prefixItems", [])
        for index, item in enumerate(value):
            child = prefix[index] if index < len(prefix) else items
            validate_schema_value(item, child, f"{path}[{index}]", _checked=True)
    if type(value) is dict:
        for name in schema.get("required", []):
            if name not in value:
                raise SchemaError(f"{path}[{json.dumps(name)}] is missing its required object key")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            child = properties[name] if name in properties else extra
            validate_schema_value(item, child, f"{path}[{json.dumps(name)}]", _checked=True)


def schema_compatibility_error(source: Any, target: Any, path: str = "$") -> str | None:
    """Prove only supported directional guarantees; do not infer conversions."""
    if explicit_json_type(target):
        return None
    if explicit_json_type(source):
        return f"{path} deliberately allows any JSON value and cannot guarantee a concrete destination item type"
    if target is True or target == {}:
        return None
    if target is False:
        return None if source is False else f"{path} does not guarantee a forbidden/empty value"
    if type(source) is not dict or type(target) is not dict:
        return f"{path} has unspecified or unsupported item types"
    # Advanced/legacy contracts keep their exact comparison. They never gain a
    # fabricated homogeneous item type, and execution still checks support.
    if (set(target) | set(source)) - SUPPORTED:
        return None if source == target else f"{path} requires matching opaque schemas"
    source_type, source_null = schema_type(source)
    target_type, target_null = schema_type(target)
    source_null |= source.get("x-trail", {}).get("nullable") is True
    target_null |= target.get("x-trail", {}).get("nullable") is True
    if target_type is None and target.get("type") is not None:
        return None if source == target else f"{path} requires matching union schemas"
    if target_type and (source_type is None or (source_type != target_type and (source_type, target_type) != ("integer", "number"))):
        return f"{path} has unspecified or incompatible item type; expected {target_type}"
    if source_null and not target_null:
        return f"{path} allows null but its destination item does not"
    for minimum, maximum in (("minItems", "maxItems"), ("minLength", "maxLength")):
        if minimum in target and source.get(minimum, 0) < target[minimum]:
            return f"{path} does not guarantee the destination's {minimum}"
        if maximum in target and (maximum not in source or source[maximum] > target[maximum]):
            return f"{path} does not guarantee the destination's {maximum}"
    source_annotation, target_annotation = source.get("x-trail", {}), target.get("x-trail", {})
    expected_precision = target_annotation.get("dtype")
    actual_precision = source_annotation.get("dtype")
    if expected_precision and (actual_precision, expected_precision) not in {(expected_precision, expected_precision), ("float32", "float64")}:
        return f"{path} does not guarantee {expected_precision}; unspecified precision or narrowing is not allowed"
    for key, expected in target_annotation.items():
        if key not in {"dtype", "nullable"} and source_annotation.get(key) != expected:
            return f"{path} requires matching x-trail {key}"
    for key in ("units", "semanticType", "mediaType"):
        if key in target and source.get(key) != target[key]:
            return f"{path} requires matching {key}"
    if source_type == "array" or target_type == "array":
        if "prefixItems" in source or "prefixItems" in target or type(source.get("items")) is list or type(target.get("items")) is list:
            return None if source == target else f"{path} requires matching tuple schemas; no homogeneous item type is inferred"
        if "items" in target:
            return schema_compatibility_error(source.get("items", True), target["items"], path + "[]")
    # Keep previously exact object/property constraints; widening an object's
    # schema is a different proof problem from homogeneous array elements.
    object_fields = ("properties", "required", "additionalProperties")
    if any(key in target for key in object_fields) and any(source.get(key) != target.get(key) for key in object_fields):
        return f"{path} requires matching object properties and presence constraints"
    return None
