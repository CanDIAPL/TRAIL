"""Portable, data-only scientific contracts for JSON values and binary files.

File schemas describe bytes inside FITS/HDF5, independently of the JSON value
used to locate a file. This module never opens paths, fetches URLs or converts
units. Missing units are never interpreted as dimensionless.
"""
from __future__ import annotations

import json
import math
import re

FILE_MEDIA = {"application/fits": "fits", "image/fits": "fits",
              "application/x-hdf5": "hdf5", "application/hdf5": "hdf5"}
DTYPES = frozenset({"bool", "string", "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64", "float16", "float32", "float64", "complex64", "complex128"})
MAX_MEMBERS = 64
MAX_AXES = 32
MAX_BYTES = 32768
UNIT_ALIASES = {"dimensionless": "1", "unitless": "1", "jansky": "Jy", "janskys": "Jy",
    "parsec": "pc", "parsecs": "pc", "lightyear": "lyr", "lightyears": "lyr", "light-year": "lyr",
    "astronomical unit": "AU", "astronomical units": "AU", "au": "AU", "solar mass": "solMass",
    "solar masses": "solMass", "m_sun": "solMass", "msun": "solMass", "degree": "deg", "degrees": "deg",
    "radian": "rad", "radians": "rad", "pixel": "pix", "pixels": "pix", "count": "ct", "counts": "ct"}
UNSPECIFIED_UNITS = {"", "unknown", "unspecified", "not specified", "not applicable", "not-applicable", "none", "n/a", "?"}


class ScientificContractError(ValueError):
    pass


def _equal(first, second):
    """JSON equality: numeric 1 and 1.0 match, booleans never equal numbers."""
    if type(first) in (int, float) and type(second) in (int, float):
        return first == second
    if type(first) is not type(second):
        return False
    if isinstance(first, dict):
        return first.keys() == second.keys() and all(_equal(first[key], second[key]) for key in first)
    if isinstance(first, list):
        return len(first) == len(second) and all(_equal(a, b) for a, b in zip(first, second))
    return first == second


def canonical_unit(value):
    if not isinstance(value, str) or len(value) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in value) or value.strip().lower() in UNSPECIFIED_UNITS:
        return None
    text = value.strip()
    return UNIT_ALIASES.get(text.lower(), text)


def _need(value, message):
    if not value:
        raise ScientificContractError(message)


def _bounded(value, depth=0):
    _need(depth <= 64, "File structure exceeds the supported depth")
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float:
        _need(math.isfinite(value), "File structure numbers must be finite")
        return
    if type(value) is str:
        _need(len(value) <= 4096, "File structure text is too long")
        return
    if type(value) is list:
        _need(len(value) <= 256, "File structure has too many values")
        for child in value:
            _bounded(child, depth + 1)
        return
    _need(type(value) is dict and len(value) <= 256 and all(type(k) is str for k in value),
          "File structure must contain bounded JSON data")
    for child in value.values():
        _bounded(child, depth + 1)


def _unit(value, location):
    _need(type(value) is str and len(value) <= 64 and not any(ord(c) < 32 or ord(c) == 127 for c in value),
          location + " must be a short unit label")


def recognized_file_format(port):
    """Match publication recognition; scientific files still need a file type."""
    if port.get("type") != "file":
        return None
    media = port.get("mediaType", "")
    media = media.lower().split(";", 1)[0].strip() if isinstance(media, str) else ""
    semantic = port.get("semanticType", "")
    semantic = semantic.lower() if isinstance(semantic, str) else ""
    if media in {"application/fits", "image/fits"} or re.search(r"(^|[_-])fits($|[_-])", semantic):
        return "fits"
    if media in {"application/x-hdf5", "application/hdf5"} or re.search(r"(^|[_-])hdf5?($|[_-])", semantic):
        return "hdf5"
    return None


def _json_schema(schema, location, depth=0):
    """Shape check the portable header/attribute/column schema subset."""
    _need(depth <= 32, location + " exceeds the supported schema depth")
    if type(schema) is bool:
        return
    _need(type(schema) is dict, location + " must be a JSON schema")
    allowed = {"type", "nullable", "properties", "required", "additionalProperties", "items", "prefixItems",
        "units", "semanticType", "mediaType", "fileSchema", "x-trail", "const", "enum", "minimum", "maximum",
        "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems", "minLength", "maxLength",
        "title", "description", "$comment", "default", "examples", "$schema", "$id"}
    _need(not set(schema) - allowed, location + " contains an unsupported schema constraint")
    if "type" in schema:
        kinds = schema["type"] if type(schema["type"]) is list else [schema["type"]]
        _need(bool(kinds) and len(set(map(str, kinds))) == len(kinds) and
              all(type(k) is str and k in {"object", "array", "string", "number", "integer", "boolean", "null"} for k in kinds),
              location + ".type must name JSON types")
    if "nullable" in schema:
        _need(type(schema["nullable"]) is bool, location + ".nullable must be boolean")
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key in schema:
            _need(type(schema[key]) is int or type(schema[key]) is float and math.isfinite(schema[key]), location + "." + key + " must be finite")
    if "minimum" in schema and "maximum" in schema:
        _need(schema["minimum"] <= schema["maximum"], location + " has reversed numeric bounds")
    if "enum" in schema:
        _need(type(schema["enum"]) is list and 1 <= len(schema["enum"]) <= 64, location + ".enum needs 1–64 values")
        _need(not any(_equal(item, earlier) for index, item in enumerate(schema["enum"]) for earlier in schema["enum"][:index]), location + ".enum has duplicate values")
    for key in ("minItems", "maxItems", "minLength", "maxLength"):
        if key in schema:
            _need(type(schema[key]) is int and 0 <= schema[key] <= 1_000_000, location + "." + key + " must be bounded")
    for lo, hi in (("minItems", "maxItems"), ("minLength", "maxLength")):
        if lo in schema and hi in schema:
            _need(schema[lo] <= schema[hi], location + " has reversed length bounds")
    annotation = schema.get("x-trail", {})
    _need(type(annotation) is dict and not set(annotation) - {"type", "nullable", "units", "semanticType", "mediaType", "dtype", "fileSchema"},
          location + ".x-trail contains unsupported fields")
    for node in (schema, annotation):
        if "units" in node:
            _unit(node["units"], location + ".units")
    file_schema = node_file_schema(schema)
    if file_schema is not None:
        check_file_schema(file_schema)
    if "properties" in schema:
        _need(type(schema["properties"]) is dict, location + ".properties must be an object")
        for name, child in schema["properties"].items():
            _json_schema(child, location + ".properties[" + json.dumps(name) + "]", depth + 1)
    if "required" in schema:
        names = schema["required"]
        _need(type(names) is list and all(type(name) is str for name in names) and len(set(names)) == len(names),
              location + ".required must contain distinct field names")
    for key in ("items", "additionalProperties"):
        if key in schema:
            _json_schema(schema[key], location + "." + key, depth + 1)
    if "prefixItems" in schema:
        _need(type(schema["prefixItems"]) is list, location + ".prefixItems must be an array")
        for index, child in enumerate(schema["prefixItems"]):
            _json_schema(child, location + f".prefixItems[{index}]", depth + 1)
    kinds = schema.get("type", [])
    if kinds == "array" or type(kinds) is list and "array" in kinds:
        _need("items" in schema and schema["items"] is not True and schema["items"] != {},
              location + " requires an explicit array item schema")


def node_file_schema(node):
    annotation = node.get("x-trail", {}) if isinstance(node, dict) else {}
    direct = node.get("fileSchema") if isinstance(node, dict) else None
    nested = annotation.get("fileSchema") if isinstance(annotation, dict) else None
    _need(direct is None or nested is None or _equal(direct, nested), "Direct and x-trail fileSchema disagree")
    return direct if direct is not None else nested


def _shape(shape, location):
    _need(type(shape) is list and len(shape) <= MAX_AXES, location + " needs at most 32 axes")
    for index, axis in enumerate(shape):
        label = location + f"[{index}]"
        if axis is None:
            continue
        if type(axis) is int:
            _need(0 <= axis <= 2**53 - 1, label + " must be a nonnegative safe integer")
            continue
        _need(type(axis) is dict and bool(axis) and not set(axis) - {"minimum", "maximum"},
              label + " needs an exact size, unknown size, or bounded size")
        _need(all(type(v) is int and 0 <= v <= 2**53 - 1 for v in axis.values()), label + " bounds must be nonnegative safe integers")
        _need(axis.get("minimum", 0) <= axis.get("maximum", 2**53 - 1), label + " has reversed bounds")


def _data(data, location, require_units):
    _need(type(data) is dict and not set(data) - {"dtype", "shape", "units"}
          and {"dtype", "shape"} <= set(data), location + " requires dtype and shape")
    _need(type(data["dtype"]) is str and data["dtype"] in DTYPES, location + ".dtype is unsupported")
    _shape(data["shape"], location + ".shape")
    if "units" in data:
        _unit(data["units"], location + ".units")
    if require_units and data["dtype"] not in {"string", "bool"}:
        _need(canonical_unit(data.get("units")) is not None, location + ".units must be specified; use 1 only for dimensionless data")


def _path(value, location):
    _need(type(value) is str and 1 <= len(value) <= 1024 and value.startswith("/") and "\\" not in value
          and not any(ord(c) < 32 or ord(c) == 127 for c in value)
          and (value == "/" or all(part not in {"", ".", ".."} for part in value.split("/")[1:])),
          location + " must be an absolute internal HDF5 path")


def check_file_schema(schema, *, require_units=False):
    _bounded(schema)
    _need(len(json.dumps(schema, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()) <= MAX_BYTES, "File structure exceeds 32 KiB")
    _need(type(schema) is dict and type(schema.get("schemaVersion")) is int and schema["schemaVersion"] == 1,
          "File structure requires schemaVersion 1")
    format_ = schema.get("format")
    _need(type(format_) is str and format_ in {"fits", "hdf5"}, "Choose FITS or HDF5 file structure")
    allowed = {"schemaVersion", "format", "hdus"} if format_ == "fits" else {"schemaVersion", "format", "datasets", "groups"}
    _need(not set(schema) - allowed, "File structure contains unsupported fields")
    collections = ("hdus",) if format_ == "fits" else ("datasets", "groups")
    count, identifiers = 0, set()
    for collection in collections:
        members = schema.get(collection, [])
        _need(type(members) is list, collection + " must be an array")
        count += len(members)
        for index, member in enumerate(members):
            where = f"{collection}[{index}]"
            _need(type(member) is dict, where + " must be an object")
            fields = ({"selector", "kind", "required", "data", "header", "columns"} if collection == "hdus" else
                      {"path", "required", "data", "attributes"} if collection == "datasets" else {"path", "required", "attributes"})
            _need(not set(member) - fields, where + " contains unsupported fields")
            _need(type(member.get("required", True)) is bool, where + ".required must be boolean")
            if collection == "hdus":
                selector = member.get("selector")
                _need(type(selector) is dict, where + " needs an HDU selector")
                if set(selector) == {"index"}:
                    _need(type(selector["index"]) is int and 0 <= selector["index"] <= 65535, where + " has an invalid HDU index")
                    identity = ("index", selector["index"])
                else:
                    _need("name" in selector and not set(selector) - {"name", "extver"}, where + " needs name/EXTVER or index")
                    name = selector["name"]
                    _need(type(name) is str and 1 <= len(name) <= 128 and not any(ord(c) < 32 for c in name), where + " has an invalid HDU name")
                    _need("extver" not in selector or type(selector["extver"]) is int and 1 <= selector["extver"] <= 2**31 - 1,
                          where + " has an invalid EXTVER")
                    identity = ("name", name.upper(), selector.get("extver"))
                kind = member.get("kind")
                _need(type(kind) is str and kind in {"image", "table", "header"}, where + ".kind must be image, table or header")
                _need(kind != "image" or "data" in member, where + " image needs data")
                _need(kind != "table" or "columns" in member, where + " table needs columns")
                _need(kind != "header" or not {"data", "columns"} & set(member), where + " header cannot declare a payload")
                _need(kind != "table" or "data" not in member, where + " table uses columns, not image data")
                _need(kind != "image" or "columns" not in member, where + " image uses data, not table columns")
            else:
                _path(member.get("path"), where + ".path")
                identity = ("path", member["path"])
                _need(collection != "datasets" or member["path"] != "/" and "data" in member, where + " dataset needs data and a non-root path")
            _need(identity not in identifiers, where + " duplicates a file member")
            identifiers.add(identity)
            if "data" in member:
                _data(member["data"], where + ".data", require_units)
            for key in ("header", "columns", "attributes"):
                if key in member:
                    _need(type(member[key]) is dict and member[key].get("type") == "object", where + "." + key + " must describe an object")
                    _json_schema(member[key], where + "." + key)
                    if require_units:
                        issues = []
                        _schema_units(member[key], where + "." + key, None, issues)
                        _need(not issues, issues[0]["message"] if issues else "")
    _need(1 <= count <= MAX_MEMBERS, "File structure needs 1–64 HDUs, datasets or groups")
    return schema


def _issue(issues, code, path, message):
    if len(issues) < 128:
        issues.append({"code": code, "path": path, "message": message})


def _schema_units(schema, path, inherited, issues):
    if not isinstance(schema, dict):
        return
    annotation = schema.get("x-trail", {})
    annotation = annotation if isinstance(annotation, dict) else {}
    units = canonical_unit(schema.get("units", annotation.get("units")))
    kind = schema.get("type")
    types = kind if isinstance(kind, list) else [kind]
    numeric = any(t in {"number", "integer"} for t in types) or type(schema.get("const")) in (int, float) or any(type(value) in (int, float) for value in schema.get("enum", []))
    if numeric and not (units or inherited):
        _issue(issues, "units_missing", path + ".units", path + ": specify numeric units (1 for dimensionless values).")
    file_schema = node_file_schema(schema)
    physical = annotation.get("type", types[0] if len(types) == 1 else None)
    file_format = recognized_file_format({"type": physical, "mediaType": schema.get("mediaType", annotation.get("mediaType")), "semanticType": schema.get("semanticType", annotation.get("semanticType"))})
    if file_format and file_schema is None:
        _issue(issues, "file_structure_missing", path + ".fileSchema", path + ": describe the file structure and payload units.")
    if file_schema is not None:
        _file_units(file_schema, path + ".fileSchema", issues)
    for key, child in schema.get("properties", {}).items():
        _schema_units(child, path + "." + key, None, issues)
    if isinstance(schema.get("additionalProperties"), dict):
        _schema_units(schema["additionalProperties"], path + ".*", None, issues)
    if isinstance(schema.get("items"), dict):
        _schema_units(schema["items"], path + "[]", units or inherited if "array" in types else None, issues)
    for index, child in enumerate(schema.get("prefixItems", [])):
        _schema_units(child, path + f"[{index}]", None, issues)


def _file_units(schema, path, issues):
    for collection in ("hdus", "datasets", "groups"):
        for index, member in enumerate(schema.get(collection, [])):
            prefix = path + f".{collection}[{index}]"
            data = member.get("data")
            if data and data.get("dtype") not in {"bool", "string"} and not canonical_unit(data.get("units")):
                _issue(issues, "units_missing", prefix + ".data.units", prefix + ": specify payload units (1 for dimensionless data).")
            for key in ("header", "columns", "attributes"):
                if key in member:
                    _schema_units(member[key], prefix + "." + key, None, issues)


def headless_interface_issues(inputs, outputs):
    """Completeness feedback for publication; drafts can retain unknown units."""
    issues = []
    for direction, ports in (("inputs", inputs), ("outputs", outputs)):
        for index, port in enumerate(ports):
            path = direction + f"[{index}]"
            schema = port.get("nestedSchema")
            schema_meta = schema.get("x-trail", {}) if isinstance(schema, dict) else {}
            schema_units = schema.get("units", schema_meta.get("units")) if isinstance(schema, dict) else None
            unit = canonical_unit(port.get("units")) or canonical_unit(schema_units)
            if port.get("type") in {"integer", "number"} and not unit:
                _issue(issues, "units_missing", path + ".units", path + ": specify numeric units (1 for dimensionless values).")
            if isinstance(schema, dict):
                _schema_units(schema, path + ".nestedSchema", unit if port.get("type") in {"array", "number", "integer"} else None, issues)
            file_schema = port.get("fileSchema")
            if recognized_file_format(port) and file_schema is None:
                _issue(issues, "file_structure_missing", path + ".fileSchema", path + ": describe the file structure and payload units.")
            if file_schema is not None:
                _file_units(file_schema, path + ".fileSchema", issues)
    return issues


def _axis_bounds(axis):
    return ((0, math.inf) if axis is None else (axis, axis) if type(axis) is int else
            (axis.get("minimum", 0), axis.get("maximum", math.inf)))


def file_schema_compatibility_error(source, target, path="fileSchema"):
    """Prove declared file guarantees without reading data or changing units."""
    if target is None:
        return None
    if source is None:
        return path + ": file structure is not specified; inspect or declare the source."
    check_file_schema(source); check_file_schema(target)
    if source["format"] != target["format"]:
        return path + ": file formats differ."
    from .value_schema import schema_compatibility_error
    for collection in ("hdus", "datasets", "groups"):
        available = source.get(collection, [])
        for wanted in target.get(collection, []):
            def key(member):
                if "path" in member:
                    return member["path"]
                selector = dict(member["selector"])
                if "name" in selector:
                    selector["name"] = selector["name"].upper()
                return selector
            matches = [member for member in available if key(member) == key(wanted)]
            label = path + "." + collection + "[" + str(key(wanted)) + "]"
            if not matches:
                if wanted.get("required", True):
                    return label + ": required member is not guaranteed."
                # Optional means its constraints still apply if it exists.
                return label + ": optional member contents are not declared."
            actual = matches[0]
            if wanted.get("required", True) and not actual.get("required", True):
                return label + ": required member is optional at the source."
            if wanted.get("kind") != actual.get("kind"):
                return label + ": member kinds differ."
            if "data" in wanted:
                first, second = actual.get("data", {}), wanted["data"]
                if first.get("dtype") != second["dtype"]:
                    return label + ": payload dtypes differ; no implicit cast is made."
                if canonical_unit(second.get("units")) and canonical_unit(first.get("units")) != canonical_unit(second["units"]):
                    return label + ": payload units differ or are not specified."
                if len(first.get("shape", [])) != len(second["shape"]):
                    return label + ": number of axes differs."
                for actual_axis, wanted_axis in zip(first.get("shape", []), second["shape"]):
                    lo, hi = _axis_bounds(actual_axis); target_lo, target_hi = _axis_bounds(wanted_axis)
                    if lo < target_lo or hi > target_hi:
                        return label + ": axis sizes do not guarantee the destination shape."
            for field in ("header", "columns", "attributes"):
                if field in wanted:
                    error = schema_compatibility_error(actual.get(field, {}), wanted[field], label + "." + field)
                    if error:
                        return error
    return None
