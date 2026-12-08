"""Portable data types and directional port compatibility; no data conversion."""

from __future__ import annotations

import copy

from .value_schema import ArrayItemsRequired, JSON_TYPE_UNION, SchemaError, check_port_schema, port_schema, schema_compatibility_error
from .scientific_contracts import canonical_unit, file_schema_compatibility_error


BASE_TYPES = {
    "string": {"label": "String", "accepts": ["string"]},
    "integer": {"label": "Integer", "accepts": ["integer"]},
    "number": {"label": "Number", "accepts": ["integer", "number"]},
    "boolean": {"label": "Boolean", "accepts": ["boolean"]},
    "object": {"label": "Object", "accepts": ["object"]},
    "array": {"label": "Array…", "accepts": ["array", "argv"]},
    "argv": {"label": "Argument list", "accepts": ["argv"]},
    "file": {"label": "File", "accepts": ["file"]},
    "directory": {"label": "Directory", "accepts": ["directory"]},
    "table": {"label": "Table", "accepts": ["table"]},
    "json": {"label": "JSON value", "accepts": ["string", "integer", "number", "boolean", "object", "array", "argv", "file", "directory", "table", "json"]},
    "any": {"label": "Any", "accepts": ["string", "integer", "number", "boolean", "object", "array", "argv", "file", "directory", "table", "json", "any"]},
}
SEMANTIC_TYPES = {
    "image": "Image", "cube": "Image cube", "spectrum": "Spectrum",
    "catalogue": "Catalogue", "light_curve": "Light curve",
    "sky_coordinate": "Sky coordinate", "region": "Sky region", "moc": "MOC",
    "fit_result": "Fit result", "time_series": "Time series",
    "quantity": "Physical quantity", "wcs": "World coordinate system",
    "mask": "Mask", "psf": "Point spread function",
}


def _preset(id_, label, category, base, semantic=None, media=None):
    port = {"type": base}
    if semantic:
        port["semanticType"] = semantic
    if media:
        port["mediaType"] = media
    return {"id": id_, "label": label, "category": category, "baseType": base, "port": port,
            **({"requiresItems": True} if base == "array" else {})}


TYPE_PRESETS = [
    *[_preset(name, item["label"], "General", name) for name, item in BASE_TYPES.items()],
    *[{"id": dtype, "label": label, "category": "General", "baseType": "number",
       "port": {"type": "number", "nestedSchema": {"type": "number", "x-trail": {"dtype": dtype}}}}
      for dtype, label in (("float32", "Float32"), ("float64", "Float64"))],
    _preset("fits_image", "FITS image", "Astronomy", "file", "image", "application/fits"),
    _preset("fits_cube", "FITS cube", "Astronomy", "file", "cube", "application/fits"),
    *[_preset("hdf5_" + name, "HDF5 " + label, "Astronomy", "file", name, "application/x-hdf5")
      for name, label in (("image", "image"), ("cube", "cube"), ("spectrum", "spectrum"), ("mask", "mask"), ("psf", "PSF"))],
    _preset("fits_spectrum", "FITS spectrum", "Astronomy", "file", "spectrum", "application/fits"),
    _preset("fits_catalogue", "FITS catalogue", "Astronomy", "file", "catalogue", "application/fits"),
    _preset("csv_catalogue", "CSV catalogue", "Astronomy", "file", "catalogue", "text/csv"),
    _preset("votable_catalogue", "VOTable catalogue", "Astronomy", "file", "catalogue", "application/x-votable+xml"),
    _preset("parquet_catalogue", "Parquet catalogue", "Astronomy", "file", "catalogue", "application/vnd.apache.parquet"),
    _preset("json_catalogue", "JSON catalogue", "Astronomy", "table", "catalogue", "application/json"),
    _preset("light_curve", "Light curve", "Astronomy", "table", "light_curve", "application/json"),
    _preset("fits_light_curve", "FITS light curve", "Astronomy", "file", "light_curve", "application/fits"),
    _preset("sky_coordinate", "Sky coordinate", "Astronomy", "object", "sky_coordinate", "application/json"),
    _preset("ds9_region", "DS9 region file", "Astronomy", "file", "region", "text/plain"),
    _preset("moc", "FITS MOC", "Astronomy", "file", "moc", "application/fits"),
    _preset("fit_result", "Fit result", "Astronomy", "object", "fit_result", "application/json"),
    _preset("time_series", "Time series", "Astronomy", "table", "time_series", "application/json"),
    _preset("quantity", "Physical quantity", "Astronomy", "object", "quantity", "application/json"),
    _preset("wcs", "WCS metadata", "Astronomy", "object", "wcs", "application/json"),
    _preset("fits_mask", "FITS mask", "Astronomy", "file", "mask", "application/fits"),
    _preset("fits_psf", "FITS PSF", "Astronomy", "file", "psf", "application/fits"),
]


def public_types() -> dict:
    """The browser can explain compatibility; the compiler remains authoritative."""
    return copy.deepcopy({
        "schemaVersion": 1,
        "types": TYPE_PRESETS,
        "baseTypes": [{"id": name, **value} for name, value in BASE_TYPES.items()],
        "semanticTypes": [{"id": name, "label": label} for name, label in SEMANTIC_TYPES.items()],
        "cardinalities": ["one", "optional", "many", "unknown"],
        "rules": {"direction": "output-to-input", "constraints": ["semanticType", "mediaType", "units", "nestedSchema", "fileSchema", "nullable"], "implicitConversions": False,
                  "arrayItems": "nestedSchema.items", "arrayCardinality": "independent-outer-multiplicity",
                  "numericDtypes": ["float32", "float64"], "precisionScope": "parsed-json-values",
                  "arrayItemsRequired": True,
                  "explicitJsonItems": {"type": JSON_TYPE_UNION, "x-trail": {"type": "json"}}},
    })


def compatibility_errors(output: dict, input_: dict) -> list[dict]:
    """Only guaranteed values flow to a narrower input; never infer conversion."""
    errors = []
    def issue(code, message):
        errors.append({"code": code, "message": message})
    for port in (output, input_):
        try:
            check_port_schema(port)
        except SchemaError as exc:
            issue("array_items_required" if isinstance(exc, ArrayItemsRequired) else "schema_invalid", str(exc))
    if errors:
        return errors
    if output["type"] not in BASE_TYPES[input_["type"]]["accepts"]:
        issue("type_mismatch", "Connected ports must have compatible types")
    if output.get("nullable") and not input_.get("nullable") and input_["type"] not in {"json", "any"}:
        issue("nullable_mismatch", "Nullable outputs need a nullable or JSON input")
    source_count, target_count = output["cardinality"], input_["cardinality"]
    if "unknown" in (source_count, target_count):
        issue("cardinality_unknown", "Choose a known cardinality before running")
    elif source_count != target_count and (source_count, target_count) != ("one", "optional"):
        issue("cardinality_mismatch", "Connected ports must have compatible cardinality")
    if (source_count == "optional" or not output["required"]) and input_["required"] and target_count != "optional":
        issue("optional_output", "Optional outputs cannot satisfy required inputs")
    labels = {"semanticType": "astronomy data types", "mediaType": "file formats", "units": "units"}
    for field, label in labels.items():
        expected, actual = input_.get(field), output.get(field)
        if field == "units":
            expected, actual = canonical_unit(expected), canonical_unit(actual)
        if expected and actual != expected:
            issue(field + "_mismatch", "Connected ports must have matching " + label)
    if input_.get("nestedSchema"):
        mismatch = schema_compatibility_error(port_schema(output), port_schema(input_))
        if mismatch:
            issue("nestedSchema_mismatch", "Connected ports have incompatible nested schemas: " + mismatch)
    mismatch = file_schema_compatibility_error(output.get("fileSchema"), input_.get("fileSchema"))
    if mismatch:
        issue("fileSchema_mismatch", mismatch)
    return errors
