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
