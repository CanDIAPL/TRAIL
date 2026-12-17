"""Additive schemas for the existing authenticated SILKEN step response.

The fit metrics come from SILKEN AstroPhotRuntime.get; artifacts are the same
response's validated descriptors grouped by kind by this integration adapter.
Fitted model parameters remain in the actual CSV artifact, not invented fields.
"""

import copy


TARGET_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "ra": {"type": "number", "units": "deg"},
        "dec": {"type": "number", "units": "deg"},
        "width_arcsec": {"type": "number", "units": "arcsec"},
        "height_arcsec": {"type": "number", "units": "arcsec"},
    },
    "required": ["id", "ra", "dec", "width_arcsec", "height_arcsec"],
}


def _artifact_schema(semantic, media):
    annotation = {"type": "file", "semanticType": semantic, "mediaType": media}
    return {
        "type": "object", "x-trail": copy.deepcopy(annotation),
        "properties": {
            "id": {"type": "string"}, "name": {"type": "string"}, "kind": {"type": "string"},
            "path": {"type": "string", "x-trail": copy.deepcopy(annotation)},
            "url": {"type": "string"}, "role": {"type": "string"},
            "mime_type": {"type": "string"}, "target": copy.deepcopy(TARGET_SCHEMA),
            "fit_converged": {"type": ["boolean", "null"]},
            "fit_message": {"type": ["string", "null"]},
            "provenance": {"type": ["object", "null"]},
            # Existing table data is preserved verbatim; open row/value schemas
            # require an explicit projection declaration for dynamic columns.
            "table": {"type": "object", "properties": {
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "object"}},
                "row_count": {"type": "integer"}, "truncated": {"type": "boolean"},
                "ra_column": {"type": "string"}, "dec_column": {"type": "string"},
            }},
        },
        "required": ["id", "name", "kind", "path"],
    }


def _existing_aligned_ref(role):
    """A same-file ref emitted only after the owned worker verified the plane."""
    return {"type": "object", "x-trail": {"type": "file", "mediaType": "application/fits", "semanticType": role},
            "properties": {"path": {"type": "string", "minLength": 1},
                           "hdu": {"type": ["integer", "string"], "default": 0, "description": "Zero-based HDU index or extension name; omitted means primary HDU."}},
            "required": ["path", "hdu"], "additionalProperties": False}


# Orchard publishes a manifest of raw cutout artifacts, not a calibrated
# AstroPhot bundle. Physical values and paths come from the owned runtime.
CUTOUT_SCHEMA = {
    "type": "object",
    "properties": {
        "step_id": {"type": "string"}, "stepId": {"type": "string"},
        "target": copy.deepcopy(TARGET_SCHEMA),
        "files": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"}, "image_id": {"type": "string"},
                # Orchard always generates a nonempty image_N (or image_N_plane_M) name.
                "name": {"type": "string", "minLength": 1}, "filename": {"type": "string"},
                "kind": {"type": "string"}, "mime_type": {"type": "string"},
                "path": {"type": "string", "x-trail": {
                    "type": "file", "semanticType": "image", "mediaType": "application/fits",
                }, "description": "Owner-accessible raw cutout FITS path."},
                "url": {"type": "string", "description": "Owner-scoped artifact route."},
                "ra": {"type": "number", "units": "deg"},
                "dec": {"type": "number", "units": "deg"},
                "width_arcsec": {"type": "number", "units": "arcsec"},
                "height_arcsec": {"type": "number", "units": "arcsec"},
                "provenance": {"type": "object", "properties": {
                    "engine": {"type": "string"}, "source": {"type": "string"},
                    "source_image_id": {"type": "string"}, "plane": {"type": ["integer", "null"]},
                    "unit": {"type": ["string", "null"]},
                    "pixel_semantics": {"type": "string"}, "service": {"type": "string"},
                }},
            },
        }},
    },
    # Pre-existing saved graphs may omit this additive schema. Some historical
    # worker receipts omitted artifact details; declared selectors still fail
    # closed when the selected value is absent in the actual run.
}


CONNECTED_CUTOUT_SCHEMA = copy.deepcopy(CUTOUT_SCHEMA)
CONNECTED_CUTOUT_SCHEMA["properties"]["files"]["items"]["properties"].update({
    "variance": _existing_aligned_ref("image"),
    "mask": _existing_aligned_ref("mask"),
})


FIT_SCHEMA = {
    "type": "object",
    "properties": {
        "step_id": {"type": "string"}, "stepId": {"type": "string"},
        "target": copy.deepcopy(TARGET_SCHEMA),
        "converged": {"type": ["boolean", "null"]},
        "message": {"type": ["string", "null"]},
        "chi2_ndf": {"type": ["number", "null"]},
        "provenance": {"type": ["object", "null"]},
        "artifacts": {"type": "object", "properties": {
            "images": {"type": "array", "items": _artifact_schema("image", "application/fits")},
            "tables": {"type": "array", "items": _artifact_schema("catalogue", "text/csv")},
        }, "required": ["images", "tables"]},
    },
    # Historical persisted fit outputs may predate the additive artifact groups.
    "required": ["step_id", "target", "stepId"],
}
