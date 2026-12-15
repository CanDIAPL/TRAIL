"""Reviewed Cutout-manifest to calibrated AstroPhot input edge.

This stays a conversion on the wire: no arbitrary executable, no generic
object/array coercion, and no inference of science-model inputs.
"""
from __future__ import annotations

import copy
import math
import re

from ...metadata import ValidationError
from ...type_catalog import compatibility_errors
from .preparation_contract import PREPARATION_OUTPUTS

KIND = "astrophot-calibration"
CUTOUT_ADAPTER = "candiapl.cutout.v1"
ASTROPHOT = re.compile(r"mmp\.5334d965-7286-465b-ad58-161bc0a598c1\.[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
OUTPUT = next(port for port in PREPARATION_OUTPUTS if port["name"] == "cutouts")


def approved_edge(edge, source_adapter, target_adapter, source, target):
    """Check identities and complete port contracts; not inferred from labels."""
    return (source_adapter == CUTOUT_ADAPTER
            and isinstance(target_adapter, str) and ASTROPHOT.fullmatch(target_adapter) is not None
            and edge["from"]["output"] == "cube" and not edge["from"].get("path")
            and "projection" not in edge["from"]
            and edge["to"]["input"] == "cutouts" and not edge["to"].get("path")
            and "allowNumericMismatch" not in edge
            and source["type"] == "object" and source["cardinality"] == "one"
            and target["type"] == "array" and target["cardinality"] == "one"
            and isinstance(target.get("nestedSchema"), dict)
            and not compatibility_errors(OUTPUT, target)
            and not compatibility_errors(target, OUTPUT))


def conversion_settings(descriptor):
    """Return only bounded, explicitly acknowledged estimate settings.

    Measured paths belong in owner-resolved run inputs, not a shared edge
    descriptor. The measured-calibration UI can add that separately.
    """
    if (type(descriptor) is not dict or set(descriptor) != {"kind", "version", "execution", "settings"}
            or descriptor["kind"] != KIND or type(descriptor["version"]) is not int
            or descriptor["version"] != 1 or descriptor["execution"] != "per-slice"):
        raise ValidationError("Use the built-in AstroPhot calibration converter")
    options = descriptor["settings"]
    if (type(options) is not dict or set(options) - {"mode", "acknowledged", "psf_fwhm_arcsec", "noise_sigma"}
            or options.get("mode") != "estimated" or options.get("acknowledged") is not True):
        raise ValidationError("Explicitly acknowledge the estimated noise and PSF")
    fwhm = options.get("psf_fwhm_arcsec")
    if type(fwhm) not in (int, float) or not .01 <= fwhm <= 600:
        raise ValidationError("Choose a PSF width between 0.01 and 600 arcsec")
    if "noise_sigma" in options:
        noise = options["noise_sigma"]
        if type(noise) not in (int, float) or not 0 < noise <= 1e150 or not math.isfinite(noise):
            raise ValidationError("Choose a positive finite noise sigma")
    return copy.deepcopy(options)

def edge_diagnostics(edge, source_adapter, target_adapter, source, target):
    """A specific offer may coexist with an incompatible raw wire."""
    descriptor = edge.get("conversion")
    requested = isinstance(descriptor, dict) and descriptor.get("kind") == KIND
    approved = approved_edge(edge, source_adapter, target_adapter, source, target)
    if (descriptor is not None and not requested) or (not requested and not approved):
        return None
    offer = {"available": approved, "numericOnly": False, "errors": [], "warnings": [],
             "descriptor": {"kind": KIND, "version": 1, "execution": "per-slice"} if approved else None,
             "sourceLabel": "Cutout manifest", "targetLabel": "Calibrated images"}
    message = "Raw Cutout is not an AstroPhot image bundle. Add calibration on this wire."
    if requested:
        if not approved:
            message = "This converter needs a registered Cutout Cube and AstroPhot cutouts input"
        else:
            try:
                conversion_settings(descriptor)
                message = None
            except ValidationError as error:
                message = str(error)
    errors = [{"code": "astro_calibration_required" if not requested else "astro_calibration_invalid",
               "message": message}] if message else []
    return {"compatible": not errors, "status": "incompatible" if errors else "compatible",
            "errors": errors, "warnings": [], "offer": offer}
