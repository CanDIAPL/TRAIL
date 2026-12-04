"""SILKEN AstroPhot compatibility preset; the core scheduler has no sky semantics."""

import math
from typing import Any
from ...metadata import ValidationError, json_data


def validate_astrophot_job(value: Any) -> dict:
    json_data(value, max_bytes=1_048_576)
    if not isinstance(value, dict) or set(value) - {"schemaVersion", "pipeline", "name", "targets", "cutout", "astrophot"}:
        raise ValidationError("Unsupported pipeline request fields")
    if value.get("schemaVersion") != 1 or value.get("pipeline") != "astrophot":
        raise ValidationError("The supported pipeline is schemaVersion 1 astrophot")
    name = value.get("name", "AstroPhot")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValidationError("Job name must contain 1–120 characters")
    targets = value.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= 1000:
        raise ValidationError("Choose between 1 and 1000 sky coordinates per job")
    normalized = []
    ids = set()
    for index, target in enumerate(targets):
        if not isinstance(target, dict) or set(target) - {"id", "ra", "dec", "width_arcsec", "height_arcsec"}:
            raise ValidationError("Unsupported sky target fields")
        entry = dict(target)
        for key, lower, upper in (("ra", 0, 360), ("dec", -90, 90), ("width_arcsec", 0.01, 3600), ("height_arcsec", 0.01, 3600)):
            number = entry.get(key)
            if type(number) not in (int, float) or not math.isfinite(number) or number < lower or number > upper or (key == "ra" and number == 360):
                raise ValidationError(f"Invalid {key} for target {index + 1}")
        entry["id"] = entry.get("id", f"target-{index + 1}")
        if not isinstance(entry["id"], str) or not entry["id"] or len(entry["id"]) > 128 or entry["id"] in ids or any(ord(c) < 32 for c in entry["id"]):
            raise ValidationError("Target IDs must be unique bounded strings")
        ids.add(entry["id"])
        normalized.append(entry)
    cutout = value.get("cutout")
    astrophot = value.get("astrophot")
    if not isinstance(cutout, dict) or not isinstance(astrophot, dict):
        raise ValidationError("Cutout and AstroPhot configuration are required")
    if set(cutout) - {"images", "pixels"} or not isinstance(cutout.get("images"), list) or not 1 <= len(cutout["images"]) <= 16:
        raise ValidationError("Choose between 1 and 16 image sources")
    if type(cutout.get("pixels", 256)) is not int or not 16 <= cutout.get("pixels", 256) <= 2048:
        raise ValidationError("Cutout pixels must be an integer between 16 and 2048")
    if set(astrophot) - {"models", "calibration"}:
        raise ValidationError("Unsupported AstroPhot configuration")
    models = astrophot.get("models")
    if not isinstance(models, list) or not 1 <= len(models) <= 32:
        raise ValidationError("Choose between 1 and 32 scene models")
    for model in models:
        if not isinstance(model, dict) or set(model) - {"name", "type", "params", "offset_ra_arcsec", "offset_dec_arcsec"}:
            raise ValidationError("Unsupported scene model fields")
        if not isinstance(model.get("name"), str) or not 1 <= len(model["name"]) <= 80 or not isinstance(model.get("type"), str) or not 1 <= len(model["type"]) <= 100:
            raise ValidationError("Each model needs a name and registered AstroPhot type")
    calibration = astrophot.get("calibration")
    if not isinstance(calibration, dict) or calibration.get("mode") not in {"estimated", "provided"}:
        raise ValidationError("Choose provided or explicitly estimated calibration")
    if calibration["mode"] == "estimated":
        fwhm = calibration.get("psf_fwhm_arcsec")
        if calibration.get("acknowledged") is not True or type(fwhm) not in (int, float) or not 0 < fwhm <= 3600:
            raise ValidationError("Estimated calibration requires acknowledgement and a positive PSF FWHM")
    return {"schemaVersion": 1, "pipeline": "astrophot", "name": name.strip(), "targets": normalized, "cutout": {**cutout, "pixels": cutout.get("pixels", 256)}, "astrophot": astrophot}



def expand(request, entries):
    """Expand one task per sky coordinate into a generic graph and slice list."""
    tasks = [{"id": name, "adapter": adapter.id, "description": adapter.description, "inputs": list(adapter.inputs), "outputs": list(adapter.outputs)} for name, adapter in (("cutout", entries["candiapl.cutout.v1"]), ("astrophot", entries["astrophot.joint.v1"]))]
    graph = {"id": "astrophot", "description": "Cutout images followed by their own AstroPhot fit", "tasks": tasks, "connections": [{"from": {"task": "cutout", "output": "cube"}, "to": {"task": "astrophot", "input": "cube"}}], "externalInputs": []}
    slices = []
    for target in request["targets"]:
        parameters = {"target": target}
        slices.append({"id": target["id"], "target": target, "parameters": {task["id"]: parameters for task in tasks}, "inputs": {}})
    return {"schemaVersion": 1, "pipeline": graph, "name": request["name"], "slices": slices, "preset": "astrophot", "sharedParameters": {task["id"]: {"cutout": request["cutout"], "astrophot": request["astrophot"]} for task in tasks}}


def prepare(request, entries):
    return expand(validate_astrophot_job(request), entries)
