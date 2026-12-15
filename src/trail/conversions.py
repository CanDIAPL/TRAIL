"""Declared, explicit casts on graph edges; no implicit conversion or data probing.

Array leaves are batched into NumPy casts while their original nesting is kept.
Exact arbitrary-size integers use a bounded Python fallback instead of int64
narrowing. Conversion errors fail the destination task before its callable runs.
"""

from __future__ import annotations

import copy
import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import re
from typing import Any

import numpy as np

from .metadata import ValidationError, json_data
from .type_catalog import compatibility_errors
from .value_schema import SUPPORTED, port_schema, schema_type

_PRIMITIVES = {"string", "integer", "number", "boolean"}
_NUMERIC = {"integer", "number"}
_CAST_SCHEMA_KEYS = SUPPORTED - {"prefixItems", "properties", "required", "additionalProperties"}
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_INTEGER = re.compile(r"[+-]?[0-9]+\Z")
_MAX_INTEGER_DIGITS = 4300
FILE_FORMATS = {"application/fits": "fits", "image/fits": "fits",
                "application/x-hdf5": "hdf5", "application/hdf5": "hdf5"}
IMAGE_SEMANTICS = {"image", "cube", "spectrum", "mask", "psf"}


def conversion_execution(descriptor: dict) -> str:
    """Legacy scalar casts stay inline; image-file conversions default to a step."""
    return descriptor.get("execution", "per-slice" if descriptor.get("kind") == "file-format" else "inline")


def conversion_task_id(edge: dict) -> str:
    """Stable internal task name, independent of layout and runtime data."""
    key = json.dumps({"from": edge["from"], "to": edge["to"]}, sort_keys=True, separators=(",", ":"))
    return "trailConvert" + hashlib.sha256(key.encode()).hexdigest()[:20]


def conversion_steps(graph: dict) -> list[dict]:
    return [{"id": conversion_task_id(edge), "from": copy.deepcopy(edge["from"]),
             "to": copy.deepcopy(edge["to"]), "execution": conversion_execution(edge["conversion"])}
            for edge in graph.get("connections", []) if isinstance(edge.get("conversion"), dict)]


def valid_hdf5_dataset(value: Any) -> bool:
    return (type(value) is str and 1 < len(value) <= 1024 and value.startswith("/")
            and "\\" not in value and not any(ord(char) < 32 or ord(char) == 127 for char in value)
            and all(part not in {"", ".", ".."} for part in value.split("/")[1:]))


def _descriptor_matches(descriptor: Any, offer: dict) -> bool:
    if type(descriptor) is not dict or type(descriptor.get("version")) is not int:
        return False
    plain = {key: value for key, value in descriptor.items() if key not in {"execution", "hdf5Dataset"}}
    expected = {key: value for key, value in offer["descriptor"].items() if key != "execution"}
    execution = conversion_execution(descriptor)
    if plain != expected or type(execution) is not str or execution not in {"inline", "per-slice"}:
        return False
    return ("hdf5Dataset" not in descriptor or (descriptor.get("kind") == "file-format"
            and offer.get("sourceFormat") == "hdf5" and valid_hdf5_dataset(descriptor["hdf5Dataset"])))


def _file_offer(source: dict, target: dict) -> dict | None:
    if source["type"] != "file" or target["type"] != "file":
        return None
    first, second = FILE_FORMATS.get(source.get("mediaType")), FILE_FORMATS.get(target.get("mediaType"))
    if first is None or second is None or first == second:
        return None
    transformed = copy.deepcopy(source)
    transformed["mediaType"] = target["mediaType"]
    schema = transformed.get("nestedSchema")
    if isinstance(schema, dict):
        if "mediaType" in schema:
            schema["mediaType"] = target["mediaType"]
        if "mediaType" in schema.get("x-trail", {}):
            schema["x-trail"]["mediaType"] = target["mediaType"]
    errors = compatibility_errors(transformed, target)
    if any(port.get("semanticType") and port["semanticType"] not in IMAGE_SEMANTICS for port in (source, target)):
        errors.append(_item("file_conversion_image_required", "This converter supports image, cube, spectrum, mask, and PSF files."))
    available = not errors
    return {"available": available, "numericOnly": False, "requiresTruncation": False,
            "descriptor": {"kind": "file-format", "version": 1, "execution": "per-slice"} if available else None,
            "sourceLabel": first.upper(), "targetLabel": second.upper(),
            "sourceFormat": first, "targetFormat": second,
            "warnings": [_item("file_format_runtime", "Converts image data and preserves FITS headers. Unsupported or ambiguous file layouts fail at run time.")] if available else [],
            "errors": errors}


def _item(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _dtype(schema: dict) -> str | None:
    return schema.get("x-trail", {}).get("dtype")


def _label(schema: Any) -> str:
    if not isinstance(schema, dict):
        return "Unspecified"
    kind, _ = schema_type(schema)
    if kind == "array":
        return "Array[" + _label(schema.get("items")) + "]"
    return _dtype(schema).title() if _dtype(schema) else (kind or "Unspecified").title()


def port_label(port: dict) -> str:
    schema = port_schema(port)
    label = "Number (Integer values)" if port["type"] == "number" and schema_type(schema)[0] == "integer" else _label(schema)
    return "Many[" + label + "]" if port.get("cardinality") == "many" else label


def _rewrite(source: Any, target: Any, leaves: list) -> Any:
    """Change only castable primitive type/dtype declarations in a source copy."""
    if not isinstance(source, dict) or not isinstance(target, dict):
        return copy.deepcopy(source)
    if (set(source) | set(target)) - _CAST_SCHEMA_KEYS:
        return copy.deepcopy(source)
    source_type, nullable = schema_type(source)
    target_type, _ = schema_type(target)
    result = copy.deepcopy(source)
    if source.get("x-trail", {}).get("type", source_type) != source_type or target.get("x-trail", {}).get("type", target_type) != target_type:
        return result
    if source_type == target_type == "array":
        # Tuples and objects retain their exact contracts; this converter changes
        # homogeneous scalar leaves, not property sets or tuple layouts.
        if "prefixItems" in source or "prefixItems" in target:
            return result
        result["items"] = _rewrite(source.get("items"), target.get("items"), leaves)
        if target.get("x-trail", {}).get("type") == "array":
            result.setdefault("x-trail", {})["type"] = "array"
    elif source_type in _PRIMITIVES and target_type in _PRIMITIVES:
        if source_type == target_type and _dtype(source) == _dtype(target):
            return result
        supported = (source_type in _NUMERIC and target_type in _NUMERIC
                     or source_type == "string" and target_type in _NUMERIC | {"boolean"}
                     or target_type == "string" and source_type in _NUMERIC | {"boolean"}
                     or source_type == "boolean" and target_type in _NUMERIC
                     or source_type in _NUMERIC and target_type == "boolean")
        if not supported:
            return result
        result["type"] = [target_type, "null"] if nullable and isinstance(source.get("type"), list) else target_type
        annotations = result.get("x-trail", {}).copy()
        if annotations.get("type") == source_type or target.get("x-trail", {}).get("type") == target_type:
            annotations["type"] = target_type
        if _dtype(target):
            annotations["dtype"] = _dtype(target)
        else:
            annotations.pop("dtype", None)
        if annotations:
            result["x-trail"] = annotations
        else:
            result.pop("x-trail", None)
        leaves.append((source_type, _dtype(source), target_type, _dtype(target)))
    return result


def conversion_offer(source: dict, target: dict) -> dict:
    """Offer casts using declarations alone; retain every non-type constraint."""
    file_offer = _file_offer(source, target)
    if file_offer is not None:
        return file_offer
    leaves: list[tuple] = []
    transformed = copy.deepcopy(source)
    allowed_roots = (source["type"] in _PRIMITIVES and target["type"] in _PRIMITIVES
                     or source["type"] == target["type"] == "array")
    if allowed_roots:
        source_schema, target_schema = port_schema(source), port_schema(target)
        changed = _rewrite(source_schema, target_schema, leaves)
        # Number may deliberately restrict its physical values to Integer.
        # Differing declared numeric port types still require an explicit choice.
        if not leaves and source["type"] in _NUMERIC and target["type"] in _NUMERIC and source["type"] != target["type"]:
            source_kind, _ = schema_type(source_schema)
            target_kind, _ = schema_type(target_schema)
            canonical = (source_kind in _NUMERIC and target_kind in _NUMERIC
                         and not ((set(source_schema) | set(target_schema)) - _CAST_SCHEMA_KEYS)
                         and source_schema.get("x-trail", {}).get("type", source_kind) == source_kind
                         and target_schema.get("x-trail", {}).get("type", target_kind) == target_kind)
            if canonical:
                leaves.append((source_kind, _dtype(source_schema), target_kind, _dtype(target_schema)))
        if leaves:
            transformed["type"] = target["type"]
            transformed["nestedSchema"] = changed
    errors = compatibility_errors(transformed, target)
    available = bool(leaves) and not errors
    numeric_only = available and all(a in _NUMERIC and b in _NUMERIC for a, _, b, _ in leaves)
    truncation = available and any(a == "number" and b == "integer" for a, _, b, _ in leaves)
    warnings = []
    if available and any(a == "boolean" and b in _NUMERIC for a, _, b, _ in leaves):
        warnings.append(_item("boolean_numeric_conversion", "Boolean values become 0 (false) or 1 (true)."))
    if available and any(a in _NUMERIC and b == "boolean" for a, _, b, _ in leaves):
        warnings.append(_item("boolean_numeric_conversion", "Zero becomes false; every other finite number becomes true."))
    if truncation:
        warnings.append(_item("integer_truncation", "Fractional values are truncated toward zero when converted to Integer."))
    if available and any(b == "number" and (a in {"string", "integer"} or a in _NUMERIC and bd == "float32" and ad != "float32")
                         for a, ad, b, bd in leaves):
        warnings.append(_item("numeric_precision", "Conversion to the destination floating-point type can round numeric values."))
    descriptor = {"kind": "cast", "version": 1} if available else None
    if truncation:
        descriptor["rounding"] = "truncate"
    return {
        "available": available, "numericOnly": bool(numeric_only),
        "requiresTruncation": bool(truncation), "descriptor": descriptor,
        "sourceLabel": port_label(source), "targetLabel": port_label(target),
        "warnings": warnings, "errors": errors,
    }


def connection_diagnostics(source: dict, target: dict, edge: dict | None = None) -> dict:
    """Classify a declared edge without reading output data or calling a tool."""
    edge = edge or {}
    offer = conversion_offer(source, target)
    strict = compatibility_errors(source, target)
    errors, warnings, status = [], [], "compatible"
    has_conversion, has_ack = "conversion" in edge, "allowNumericMismatch" in edge
    if has_conversion and has_ack:
        errors.append(_item("conversion_conflict", "Choose a converter or acknowledge a numeric mismatch, not both."))
    elif has_conversion:
        candidate = edge["conversion"]
        if isinstance(candidate, dict) and candidate.get("kind") == "operations":
            from .primitive_operations import plan_operations
            try:
                plan_operations(source, target, candidate)
            except ValidationError as exc:
                errors.append(_item("operation_stack_invalid", str(exc)))
        elif not offer["available"]:
            errors.append(_item("conversion_unavailable", "These declared contracts do not support a type conversion."))
            errors.extend(offer["errors"])
        elif not _descriptor_matches(edge["conversion"], offer):
            errors.append(_item("conversion_invalid", "The conversion descriptor must match the declared source and destination types."))
        else:
            warnings.extend(offer["warnings"])
    elif has_ack:
        if edge["allowNumericMismatch"] is not True or not offer["numericOnly"]:
            errors.append(_item("numeric_acknowledgement_invalid", "Only differing numeric contracts can use an acknowledged mismatch."))
        else:
            status = "warning"
            warnings.append(_item("numeric_mismatch", "Declared numeric types differ. Values pass through unchanged and may give incorrect results."))
    elif offer["numericOnly"]:
        status = "warning"
        errors.append(_item("numeric_mismatch_ack_required", "Add the numeric converter or acknowledge passing the mismatched numeric values unchanged."))
        warnings.append(_item("numeric_mismatch", "Declared numeric types differ."))
    else:
        errors.extend(strict)
    if errors and status != "warning":
        status = "incompatible"
    return {"compatible": not errors, "status": status, "warnings": warnings, "errors": errors, "offer": offer}


def _location(path: list[int]) -> str:
    return "$" + "".join(f"[{index}]" for index in path)


def _fail(message: str, path: list[int]) -> None:
    raise ValidationError(f"Type conversion at {_location(path)}: {message}")


def _integral_string(text: str, path: list[int]) -> int:
    try:
        value = Decimal(text)
    except InvalidOperation:
        _fail("expected a complete finite decimal numeric string", path)
    if not value.is_finite():
        _fail("expected a complete finite decimal numeric string", path)
    if not value:
        return 0
    # Check the exponent before materializing a huge integer (for example 1e999999999).
    if value.adjusted() >= _MAX_INTEGER_DIGITS:
        _fail(f"Integer output exceeds {_MAX_INTEGER_DIGITS} decimal digits", path)
    if value != value.to_integral_value(rounding=ROUND_DOWN):
        _fail("a fractional numeric string cannot be converted to Integer", path)
    return int(value)


def _batch(values: list, paths: list[list[int]], source_type: str, target: dict) -> list:
    """Cast one homogeneous leaf batch, never sampling its elements."""
    target_type, _ = schema_type(target)
    target_dtype = _dtype(target) or "float64"
    if target_type == "string":
        if source_type == "boolean":
            return np.where(np.asarray(values, dtype=np.bool_), "true", "false").tolist()
        # Object dtype preserves mixed and arbitrary-size integers before text
        # formatting; NumPy still performs the array-level conversion.
        return np.asarray(values, dtype=object).astype(str).tolist()
    if target_type == "boolean":
        if source_type in _NUMERIC:
            return np.not_equal(np.asarray(values, dtype=object), 0).tolist()
        for index, value in enumerate(values):
            if value not in {"true", "false"}:
                _fail("Boolean strings must be exactly true or false", paths[index])
        return (np.asarray(values, dtype=str) == "true").tolist()
    if source_type == "string":
        values = [value.strip() for value in values]
        for index, value in enumerate(values):
            if not _DECIMAL.fullmatch(value):
                _fail("expected a complete finite decimal numeric string", paths[index])
    if target_type == "integer":
        if source_type == "boolean":
            return np.asarray(values, dtype=np.bool_).astype(np.int64).tolist()
        if source_type == "string":
            # Fast common case, exact bounded fallback for decimals, exponents,
            # or integers outside int64. No decimal->float->integer detour.
            if all(_INTEGER.fullmatch(value) and len(value.lstrip("+-")) <= 18 for value in values):
                return np.asarray(values, dtype=np.int64).tolist()
            return [_integral_string(value, paths[index]) for index, value in enumerate(values)]
        result = list(values)
        indexes = [index for index, value in enumerate(values) if type(value) is float]
        if indexes:
            numbers = np.trunc(np.asarray([values[index] for index in indexes], dtype=np.float64))
            safe = (numbers >= -(2 ** 63)) & (numbers < 2 ** 63)
            converted = np.empty(len(numbers), dtype=object)
            converted[safe] = numbers[safe].astype(np.int64)
            # Python Integer is arbitrary precision; do not wrap at int64 limits.
            for index in np.flatnonzero(~safe):
                converted[index] = int(numbers[index])
            for index, value in zip(indexes, converted.tolist()):
                result[index] = int(value)
        return result
    limit = float(np.finfo(np.float32 if target_dtype == "float32" else np.float64).max)
    decimal_limit = Decimal.from_float(limit)
    for index, value in enumerate(values):
        if source_type == "string":
            try:
                magnitude = Decimal(value).copy_abs()
            except InvalidOperation:
                _fail("expected a complete finite decimal numeric string", paths[index])
            outside = not magnitude.is_finite() or magnitude > decimal_limit
        else:
            outside = abs(value) > limit
        if outside:
            _fail(f"value is outside finite {target_dtype} range", paths[index])
    try:
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            converted = np.asarray(values, dtype=np.float32 if target_dtype == "float32" else np.float64)
    except (ValueError, OverflowError, TypeError):
        # Find a bounded, useful location without publishing any actual data.
        for index, value in enumerate(values):
            try:
                with np.errstate(over="ignore", invalid="ignore", under="ignore"):
                    probe = np.asarray([value], dtype=np.float32 if target_dtype == "float32" else np.float64)
                if not np.isfinite(probe[0]):
                    _fail(f"value is outside finite {target_dtype} range", paths[index])
            except (ValueError, OverflowError, TypeError):
                _fail(f"value is outside finite {target_dtype} range", paths[index])
        _fail(f"values cannot be represented as {target_dtype}", paths[0])
    invalid = np.flatnonzero(~np.isfinite(converted))
    if len(invalid):
        _fail(f"value is outside finite {target_dtype} range", paths[int(invalid[0])])
    return converted.tolist()


class _IndexPaths:
    """Materialize array error paths only when an error actually needs one."""
    def __init__(self, indexes=None):
        self.indexes = indexes

    def __getitem__(self, index):
        return [self.indexes[index] if self.indexes is not None else index]


def _flat_cast(value: list, source_schema: dict, target_schema: dict) -> list:
    source_type, _ = schema_type(source_schema)
    target_type, _ = schema_type(target_schema)
    if source_type == target_type and _dtype(source_schema) == _dtype(target_schema):
        return list(value)
    if not value:
        return []
    if any(item is None for item in value):
        indexes = [index for index, item in enumerate(value) if item is not None]
        result = list(value)
        if indexes:
            converted = _batch([value[index] for index in indexes], _IndexPaths(indexes), source_type, target_schema)
            for index, item in zip(indexes, converted):
                result[index] = item
        return result
    return _batch(value, _IndexPaths(), source_type, target_schema)


def convert_value(value: Any, source: dict, target: dict, descriptor: dict, *, _source_validated=False, context: dict | None = None) -> Any:
    """Apply an approved declared cast to all actual leaves, or fail the task.

    Generated bindings have already checked the selected source contract and
    stored envelopes are bounded at ingestion. Standalone callers retain both
    source checks. Every result still passes output bounds and target validation.
    """
    diagnostics = connection_diagnostics(source, target, {"conversion": descriptor})
    if not diagnostics["compatible"]:
        raise ValidationError(diagnostics["errors"][0]["message"])
    from .workflows import validate_value
    if not _source_validated:
        json_data(value, max_bytes=4_194_304)
        validate_value(value, source)
    if descriptor["kind"] == "operations":
        from .primitive_operations import execute_operations
        converted = execute_operations(value, source, target, descriptor)
        json_data(converted, max_bytes=4_194_304)
        validate_value(converted, target)
        return converted
    if descriptor["kind"] == "file-format":
        from .file_conversions import convert_file_value
        converted = convert_file_value(value, source, target, descriptor, context=context)
        json_data(converted, max_bytes=4_194_304)
        validate_value(converted, target)
        return converted
    source_schema, target_schema = port_schema(source), port_schema(target)
    source_kind, _ = schema_type(source_schema)
    target_kind, _ = schema_type(target_schema)
    flat = None
    if isinstance(value, list):
        if source.get("cardinality") == "many" and source_kind in _PRIMITIVES and target_kind in _PRIMITIVES:
            flat = (source_schema, target_schema)
        elif source.get("cardinality") != "many" and source_kind == target_kind == "array":
            source_item, target_item = source_schema.get("items"), target_schema.get("items")
            if isinstance(source_item, dict) and isinstance(target_item, dict) and schema_type(source_item)[0] in _PRIMITIVES and schema_type(target_item)[0] in _PRIMITIVES:
                flat = (source_item, target_item)
    if flat is not None:
        converted = _flat_cast(value, *flat)
        json_data(converted, max_bytes=4_194_304)
        validate_value(converted, target)
        return converted
    result = [copy.deepcopy(value)]
    groups: dict[tuple, dict] = {}

    def collect(container, key, source_schema, target_schema, path):
        current = container[key]
        if current is None:
            return
        source_type, _ = schema_type(source_schema)
        target_type, _ = schema_type(target_schema)
        if source_type == target_type == "array":
            if "prefixItems" in source_schema or "prefixItems" in target_schema:
                return
            for index in range(len(current)):
                collect(current, index, source_schema["items"], target_schema["items"], path + [index])
        elif source_type in _PRIMITIVES and target_type in _PRIMITIVES and (
                source_type != target_type or _dtype(source_schema) != _dtype(target_schema)):
            signature = (source_type, _dtype(source_schema), target_type, _dtype(target_schema))
            group = groups.setdefault(signature, {"values": [], "paths": [], "locations": [], "target": target_schema})
            group["values"].append(current)
            group["paths"].append(path)
            group["locations"].append((container, key))

    if source.get("cardinality") == "many":
        if result[0] is not None:
            for index in range(len(result[0])):
                collect(result[0], index, source_schema, target_schema, [index])
    else:
        collect(result, 0, source_schema, target_schema, [])
    for signature, group in groups.items():
        converted = _batch(group["values"], group["paths"], signature[0], group["target"])
        for (container, key), converted_value in zip(group["locations"], converted):
            container[key] = converted_value
    json_data(result[0], max_bytes=4_194_304)
    validate_value(result[0], target)
    return result[0]


def _relax_numeric(schema: Any) -> Any:
    result = copy.deepcopy(schema)
    if not isinstance(result, dict):
        return result
    kind, nullable = schema_type(result)
    if kind in _NUMERIC:
        result["type"] = ["number", "null"] if nullable and isinstance(result.get("type"), list) else "number"
        if "x-trail" in result:
            result["x-trail"].pop("dtype", None)
    elif kind == "array" and "prefixItems" not in result:
        result["items"] = _relax_numeric(result.get("items"))
    return result


def validate_numeric_passthrough(value: Any, target: dict) -> None:
    """Validate an acknowledged numeric mismatch while preserving every value.

    Only numeric leaf type/precision is relaxed. Shape, nullability, finite
    numbers, and the destination floating-point range still have to hold.
    """
    from .workflows import validate_value
    relaxed = copy.deepcopy(target)
    if relaxed["type"] in _NUMERIC:
        relaxed["type"] = "number"
    if "nestedSchema" in relaxed:
        relaxed["nestedSchema"] = _relax_numeric(relaxed["nestedSchema"])
    json_data(value, max_bytes=4_194_304)
    validate_value(value, relaxed)

    def check(current, schema, path):
        if current is None or not isinstance(schema, dict):
            return
        kind, _ = schema_type(schema)
        if kind == "array" and "prefixItems" not in schema:
            for index, item in enumerate(current):
                check(item, schema.get("items"), path + [index])
        elif kind == "number" and _dtype(schema):
            limit = float(np.finfo(np.float32 if _dtype(schema) == "float32" else np.float64).max)
            if abs(current) > limit:
                _fail(f"value is outside finite {_dtype(schema)} range", path)
    if target.get("cardinality") == "many" and value is not None:
        for index, item in enumerate(value):
            check(item, port_schema(target), [index])
    else:
        check(value, port_schema(target), [])
