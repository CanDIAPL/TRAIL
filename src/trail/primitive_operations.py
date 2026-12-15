from __future__ import annotations

import copy
import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .metadata import ValidationError
from .type_catalog import compatibility_errors
from .value_schema import port_schema, schema_type

PRIMITIVES = {"integer", "number", "boolean", "string"}
NUMERIC = {"integer", "number"}
MODES = {"inline", "per-slice"}
MAX_STAGES = 128
MAX_OPERATIONS = 256
FITS = {"application/fits", "image/fits"}


def _valid_hdu(value):
    return (type(value) is int and 0 <= value <= 2**31-1 or
            type(value) is str and 0 < len(value) <= 128 and bool(value.strip()) and
            not any(ord(char) < 32 or ord(char) == 127 for char in value))


def validate_operations(value):
    if (type(value) is not dict or set(value) - {"kind", "version", "execution", "stages"}
            or value.get("kind") != "operations" or type(value.get("version")) is not int
            or value["version"] != 1 or type(value.get("execution", "inline")) is not str
            or value.get("execution", "inline") not in MODES):
        raise ValidationError("Use a supported operation stack and execution mode.")
    stages = value.get("stages")
    if type(stages) is not list or not 1 <= len(stages) <= MAX_STAGES:
        raise ValidationError(f"Use between 1 and {MAX_STAGES} operation stages.")
    count = 0
    for stage in stages:
        if type(stage) is not list or not stage:
            raise ValidationError("Each operation stage must contain at least one operation.")
        count += len(stage)
        if count > MAX_OPERATIONS:
            raise ValidationError(f"Use at most {MAX_OPERATIONS} operations per connector.")
        paths = []
        for operation in stage:
            if type(operation) is not dict or type(operation.get("op")) is not str:
                raise ValidationError("Use a supported operation.")
            op = operation["op"]
            keys = {"op", "path"}
            path = operation.get("path", [])
            if (type(path) is not list or len(path) > 128 or any(
                not (type(item) is str and len(item) <= 1024 or
                     type(item) is int and 0 <= item <= 1_000_000) for item in path
            )):
                raise ValidationError("Use a literal field path or a concrete array index.")
            if any(path[:len(other)] == other or other[:len(path)] == path for other in paths):
                raise ValidationError("Parallel operations must write to disjoint fields.")
            paths.append(path)
            if op == "cast":
                keys |= {"to", "dtype", "rounding"}
                target = operation.get("to")
                if (type(target) is not str or target not in PRIMITIVES
                        or "dtype" in operation and (target != "number" or
                            operation["dtype"] not in ("float32", "float64"))
                        or "rounding" in operation and (target != "integer" or operation["rounding"] != "truncate")):
                    raise ValidationError("Use an explicit primitive cast destination and supported rounding.")
            elif op in {"scale", "offset"}:
                keys.add("value")
                argument = operation.get("value")
                if type(argument) not in (int, float) or abs(argument) > 1.7976931348623157e308 or not math.isfinite(argument):
                    raise ValidationError("Scale and offset require a finite numeric value.")
            elif op == "fits-reference":
                keys.add("hdu")
                if path or "hdu" in operation and not _valid_hdu(operation["hdu"]):
                    raise ValidationError("FITS reference needs the whole File port and an optional HDU index or name.")
            elif op != "trim":
                raise ValidationError("Use a supported operation.")
            if set(operation) - keys:
                raise ValidationError("Unexpected operation setting.")


def _selected(schema, path):
    parent, key = None, None
    for index, segment in enumerate(path):
        kind, _ = schema_type(schema)
        parent, key = None, None
        if kind == "object" and type(segment) is str and segment in schema.get("properties", {}):
            parent, key = schema["properties"], segment
        elif kind == "array" and type(segment) is int and segment < len(schema.get("prefixItems", [])):
            parent, key = schema["prefixItems"], segment
        elif kind == "array" and type(segment) is int and isinstance(schema.get("items"), dict):
            # Replacing a homogeneous items schema at a single index would
            # incorrectly retag every untouched item. Value-only edits are safe.
            schema = schema["items"]
            parent, key = None, None
            child, _, _ = _selected(schema, path[index+1:])
            return child, None, None
        if parent is None or not isinstance(parent[key], dict):
            raise ValidationError("An operation field path is not declared by the source.")
        schema = parent[key]
    return schema, parent, key


def _leaf_plan(schema, operation):
    from .conversions import _CAST_SCHEMA_KEYS, _dtype, _rewrite

    kind, _ = schema_type(schema)
    op = operation["op"]
    if kind == "array" and isinstance(schema.get("items"), dict) and "prefixItems" not in schema:
        result = copy.deepcopy(schema)
        result["items"] = _leaf_plan(schema["items"], operation)
        return result
    if (kind not in PRIMITIVES or schema.get("x-trail", {}).get("type", kind) != kind
            or set(schema) - _CAST_SCHEMA_KEYS):
        raise ValidationError("Operations require declared primitive values or homogeneous arrays of them.")
    if op == "trim":
        if kind != "string":
            raise ValidationError("Trim requires strings.")
        return schema
    if op in {"scale", "offset"}:
        if kind not in NUMERIC:
            raise ValidationError("Scale and offset require numeric values.")
        if kind == "integer" and type(operation["value"]) is float and not operation["value"].is_integer():
            result = _rewrite(schema, {"type": "number"}, [])
            return result
        return schema
    target = operation["to"]
    if kind == "number" and target == "integer" and operation.get("rounding") != "truncate":
        raise ValidationError("Converting a Number to Integer requires explicit truncation.")
    desired = {"type": target}
    if "dtype" in operation:
        desired["x-trail"] = {"dtype": operation["dtype"]}
    result = _rewrite(schema, desired, [])
    if schema_type(result)[0] != target or _dtype(result) != operation.get("dtype"):
        raise ValidationError("This cast cannot preserve the source contract.")
    return result


def plan_operations(source, target, descriptor):
    validate_operations(descriptor)
    current = port_schema(source)
    packing = descriptor["stages"][0][0]["op"] == "fits-reference"
    if packing:
        if (source["type"] != "file" or source.get("mediaType") not in FITS
                or target["type"] not in {"file", "object"}):
            raise ValidationError("FITS reference packages a declared FITS File into an object reference.")
    elif not current or source["type"] not in PRIMITIVES | {"object", "array"}:
        raise ValidationError("Primitive operations cannot reinterpret files, tables, or other structured artifacts.")
    plan = []
    for stage_index, stage in enumerate(descriptor["stages"]):
        steps = []
        for operation in stage:
            path = operation.get("path", [])
            if operation["op"] == "fits-reference":
                if not packing or stage_index != 0 or len(stage) != 1:
                    raise ValidationError("FITS reference must be the first operation on a declared FITS File.")
                nullable = schema_type(current)[1]
                hdu = {"type": ["integer", "string"]}
                expected_hdu = port_schema(target).get("properties", {}).get("hdu")
                # The compatibility checker compares union schemas exactly,
                # including documentation. Copy only declarative metadata
                # for the exact Integer/String grammar this operation guarantees.
                if (isinstance(expected_hdu, dict) and expected_hdu.get("type") in
                        (["integer", "string"], ["string", "integer"])
                        and set(expected_hdu) <= {"type", "units", "description", "default", "title", "$comment"}
                        and expected_hdu.get("units") in (None, "1")):
                    hdu = copy.deepcopy(expected_hdu)
                packed = {"type": ["object", "null"] if nullable else "object",
                          "properties": {"path": {"type": "string", "minLength": 1}, "hdu": hdu},
                          "required": ["path"], "additionalProperties": False}
                if "hdu" in operation:
                    packed["required"].append("hdu")
                if target["type"] == "file":
                    packed["x-trail"] = {"type": "file", "mediaType": source["mediaType"]}
                    if source.get("semanticType"):
                        packed["x-trail"]["semanticType"] = source["semanticType"]
                steps.append((operation, current, packed))
                current = packed
                continue
            if packing:
                raise ValidationError("FITS reference is metadata-only; follow it with a wire to the reference input.")
            schema, container, key = _selected(current, path)
            result = _leaf_plan(schema, operation)
            steps.append((operation, copy.deepcopy(schema), copy.deepcopy(result)))
            if result != schema:
                if not path:
                    current = result
                elif container is not None:
                    container[key] = result
                else:
                    raise ValidationError("Change the type of the entire homogeneous array, not one item.")
        plan.append(steps)
    transformed = {**source, "type": target["type"] if packing else schema_type(current)[0], "nestedSchema": current}
    if packing and target["type"] == "object":
        transformed.pop("fileSchema", None)
    if not packing and transformed["type"] not in NUMERIC | {"array"}:
        transformed.pop("units", None)
    errors = compatibility_errors(transformed, target)
    if errors:
        raise ValidationError(errors[0]["message"])
    return plan


def _apply(value, old, new, operation):
    from .conversions import _batch, _dtype, _flat_cast

    if value is None:
        return None
    kind, _ = schema_type(old)
    target, _ = schema_type(new)
    op = operation["op"]
    if op == "fits-reference":
        path = value.get("path") if type(value) is dict else value
        if (type(path) is not str or not path.strip() or len(path) > 4096
                or any(ord(char) < 32 or ord(char) == 127 for char in path)):
            raise ValidationError("FITS File has no valid artifact path.")
        has_hdu = type(value) is dict and "hdu" in value
        observed = value["hdu"] if has_hdu else None
        if has_hdu and not _valid_hdu(observed):
            raise ValidationError("FITS source has an invalid HDU.")
        if has_hdu and "hdu" in operation and observed != operation["hdu"]:
            raise ValidationError("FITS source already selects a different HDU.")
        result = {"path": path}
        if has_hdu or "hdu" in operation:
            result["hdu"] = observed if has_hdu else operation["hdu"]
        return result
    if kind == "array":
        if op == "cast" and schema_type(old["items"])[0] in PRIMITIVES:
            return _flat_cast(value, old["items"], new["items"])
        if (op in {"scale", "offset"} and schema_type(old["items"])[0] == "number"
                and all(item is not None for item in value)):
            # Compute in float64 as for scalar JSON inputs, then round the
            # result once, using the same range limits as the scalar path.
            try:
                with np.errstate(over="ignore", invalid="ignore", under="ignore"):
                    values = np.asarray(value, dtype=np.float64)
                    computed = (np.multiply if op == "scale" else np.add)(values, float(operation["value"]))
                    single = _dtype(new["items"]) == "float32"
                    limit = np.finfo(np.float32 if single else np.float64).max
                    if not np.isfinite(computed).all() or np.any(np.abs(computed) > limit):
                        raise ValidationError("Numeric operation exceeded the finite destination range.")
                    return (computed.astype(np.float32) if single else computed).tolist()
            except (OverflowError, ValueError, TypeError) as exc:
                if isinstance(exc, ValidationError):
                    raise
                raise ValidationError("Numeric operation exceeded the finite destination range.") from None
        return [_apply(item, old["items"], new["items"], operation) for item in value]
    if op == "trim":
        return value.strip()
    if op == "cast":
        return value if kind == target and _dtype(old) == _dtype(new) else _batch([value], [[]], kind, new)[0]
    argument = operation["value"]
    if target == "integer":
        argument = int(argument)
    try:
        result = value * argument if op == "scale" else value + argument
    except OverflowError:
        raise ValidationError("Numeric operation exceeded the finite destination range.") from None
    if target == "number":
        if type(result) is float and not math.isfinite(result):
            raise ValidationError("Numeric operation exceeded the finite destination range.")
        return _batch([result], [[]], "number", new)[0]
    return result


def execute_operations(value, source, target, descriptor):
    plan = plan_operations(source, target, descriptor)
    result = copy.deepcopy(value)

    def select(root, path):
        for segment in path:
            try:
                root = root[segment]
            except (KeyError, IndexError, TypeError):
                raise ValidationError("An operation's declared field is missing from the value.") from None
        return root

    def apply_stage(root, stage):
        def compute(step):
            op, old, new = step
            path = op.get("path", [])
            return path, _apply(select(root, path), old, new, op)

        if len(stage) > 1:
            with ThreadPoolExecutor(max_workers=min(len(stage), 4)) as workers:
                changes = list(workers.map(compute, stage))
        else:
            changes = [compute(stage[0])]
        for path, value in changes:
            if not path:
                root = value
            else:
                select(root, path[:-1])[path[-1]] = value
        return root

    if result is None:
        return None
    if source.get("cardinality") == "many":
        for stage in plan:
            result = [apply_stage(item, stage) if item is not None else None for item in result]
    else:
        for stage in plan:
            result = apply_stage(result, stage)
    return result
