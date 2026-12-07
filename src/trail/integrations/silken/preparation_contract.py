"""Prepared values match the reviewed AstroPhot wrapper input grammar.

No image, registry, or executable override is stored in this adapter contract.
The registered publication still authorizes its own immutable image at execution.
"""

import json

# Wrapper CanDIAPL/AstroPhot-tool@59ea515e25eadcac808f1efc71a5eb7b90439d2e.
PREPARATION_OUTPUTS = tuple(json.loads(r'''
[
  {
    "name": "cutouts",
    "type": "array",
    "required": true,
    "cardinality": "one",
    "description": "One or more named 2D FITS cutouts, each with a science image, variance, mask, and PSF. The image must include celestial WCS; variance and mask must match its shape.",
    "nestedSchema": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "properties": {
          "name": {
            "type": "string",
            "minLength": 1,
            "description": "Unique cutout label after punctuation is replaced by underscores."
          },
          "image": {
            "type": "object",
            "x-trail": {
              "type": "file",
              "mediaType": "application/fits",
              "semanticType": "image"
            },
            "properties": {
              "path": {
                "type": "string",
                "minLength": 1,
                "description": "Owner-accessible FITS path for the science image."
              },
              "hdu": {
                "type": [
                  "integer",
                  "string"
                ],
                "default": 0,
                "description": "Zero-based HDU index or extension name; omitted means primary HDU."
              }
            },
            "required": [
              "path"
            ],
            "additionalProperties": false
          },
          "variance": {
            "type": "object",
            "x-trail": {
              "type": "file",
              "mediaType": "application/fits",
              "semanticType": "image"
            },
            "properties": {
              "path": {
                "type": "string",
                "minLength": 1,
                "description": "Owner-accessible FITS path for the variance image."
              },
              "hdu": {
                "type": [
                  "integer",
                  "string"
                ],
                "default": 0,
                "description": "Zero-based HDU index or extension name; omitted means primary HDU."
              }
            },
            "required": [
              "path"
            ],
            "additionalProperties": false
          },
          "mask": {
            "type": "object",
            "x-trail": {
              "type": "file",
              "mediaType": "application/fits",
              "semanticType": "mask"
            },
            "properties": {
              "path": {
                "type": "string",
                "minLength": 1,
                "description": "Owner-accessible FITS path for the mask; nonzero pixels are ignored."
              },
              "hdu": {
                "type": [
                  "integer",
                  "string"
                ],
                "default": 0,
                "description": "Zero-based HDU index or extension name; omitted means primary HDU."
              }
            },
            "required": [
              "path"
            ],
            "additionalProperties": false
          },
          "psf": {
            "type": "object",
            "x-trail": {
              "type": "file",
              "mediaType": "application/fits",
              "semanticType": "psf"
            },
            "properties": {
              "path": {
                "type": "string",
                "minLength": 1,
                "description": "Owner-accessible FITS path for the point spread function."
              },
              "hdu": {
                "type": [
                  "integer",
                  "string"
                ],
                "default": 0,
                "description": "Zero-based HDU index or extension name; omitted means primary HDU."
              }
            },
            "required": [
              "path"
            ],
            "additionalProperties": false
          }
        },
        "required": [
          "name",
          "image",
          "variance",
          "mask",
          "psf"
        ],
        "additionalProperties": false
      }
    },
    "dataset": "cutouts"
  },
  {
    "name": "models",
    "type": "array",
    "required": true,
    "cardinality": "one",
    "description": "One or more named AstroPhot model specifications. Structural parameters are shared across cutouts, and flux parameters are fitted separately.",
    "nestedSchema": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "properties": {
          "name": {
            "type": "string",
            "minLength": 1,
            "description": "Unique model label after sanitization."
          },
          "type": {
            "type": "string",
            "minLength": 1,
            "description": "AstroPhot model type, for example point model."
          },
          "ra": {
            "type": "number",
            "description": "Initial right ascension in degrees."
          },
          "dec": {
            "type": "number",
            "description": "Initial declination in degrees."
          },
          "params": {
            "type": "object",
            "default": {},
            "description": "Model-specific initial parameters. Lengths use arcseconds, and angles use radians on the tangent plane."
          }
        },
        "required": [
          "name",
          "type",
          "ra",
          "dec"
        ],
        "additionalProperties": false
      }
    },
    "dataset": "models"
  }
]
'''))
