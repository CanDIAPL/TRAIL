"""Prepare owner-owned cutout planes for the published AstroPhot interface.

This adapter does not launch AstroPhot. The separate registered publication
retains authority over the image and command used for the subsequent fit.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
from pathlib import Path

from ...adapters import StepCancelled
from ...cleanup import cancel_remote_step
from ...metadata import ValidationError, identifier, json_data
from ...security import private_json, upstream_json
from .preparation_contract import PREPARATION_OUTPUTS

ADAPTER_ID = "candiapl.astrophot.prepare.v1"
OUTPUTS = {"cutouts", "models", "provenance"}


def _validate_outputs(outputs, *, image_only=False):
    from ...workflows import validate_value
    fields = OUTPUTS - {"models"} if image_only else OUTPUTS
    if type(outputs) is not dict or set(outputs) != fields or type(outputs.get("provenance")) is not dict:
        required = "cutouts and provenance" if image_only else "cutouts, models, and provenance"
        raise ValidationError(f"Preparation must return {required}")
    for field in PREPARATION_OUTPUTS:
        if field["name"] in fields:
            validate_value(outputs[field["name"]], field)
    json_data(outputs, max_bytes=4_194_304)


def run_preparation(*, parameters: dict, cube: dict) -> dict:
    return _run_preparation(parameters=parameters, cube=cube, image_only=False)


def run_cutout_calibration(*, parameters: dict, cube: dict) -> dict:
    """The reviewed edge conversion prepares planes, never scene models."""
    return _run_preparation(parameters=parameters, cube=cube, image_only=True)


def _run_preparation(*, parameters: dict, cube: dict, image_only: bool) -> dict:
    directory = Path(os.environ["TRAIL_SLICE_DIR"]).resolve()
    task_id = identifier(parameters["taskId"], "Task ID")
    state_path = directory / f"{task_id}.state.json"
    completed = directory / f"{task_id}.completed.json"
    if (directory / "cancel").exists() or (directory.parent / "cancel").exists():
        raise StepCancelled("Slice cancelled before preparing AstroPhot inputs")
    url, token = os.environ.get("TRAIL_CALLBACK_URL", ""), os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if not url or len(token) < 32:
        raise RuntimeError("SILKEN callback service is not configured")
    source_id = cube.get("step_id") or cube.get("stepId") if isinstance(cube, dict) else None
    if not isinstance(source_id, str) or not re.fullmatch(r"cutout-[0-9a-f]{12}", source_id):
        raise ValidationError("Preparation requires a completed Cutout dependency")
    if type(parameters.get("calibration")) is not dict:
        raise ValidationError("Choose explicit calibration before preparing inputs")
    if not image_only and type(parameters.get("models")) is not list:
        raise ValidationError("Choose explicit scene models before preparing inputs")
    body = {
        "adapter": ADAPTER_ID, "inputs": {"cube": cube},
        "calibration": parameters["calibration"],
        **({"outputMode": "cutouts"} if image_only else {"models": parameters["models"]}),
        "idempotencyKey": hashlib.sha256((
            parameters["jobId"] + "/" + parameters["sliceId"] + "/" + task_id + "/" + ADAPTER_ID
            + ("/cutouts" if image_only else "")
        ).encode()).hexdigest(),
    }
    json_data(body, max_bytes=1_048_576)
    request_hash = hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False).encode()).hexdigest()
    headers = {"x-candiapl-subject": parameters["identity"]["subject"], "x-candiapl-issuer": parameters["identity"]["issuer"]}
    prior = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    if prior.get("preparationRequestHash") not in (None, request_hash):
        raise ValidationError("This preparation step already refers to different inputs")
    if completed.is_file():
        if prior.get("preparationRequestHash") != request_hash:
            raise ValidationError("Completed preparation has no matching request reservation")
        result = json.loads(completed.read_text(encoding="utf-8"))
        _validate_outputs(result, image_only=image_only)
        return result
    step_id = prior.get("id")
    if not step_id:
        # The server reserves this same data-bound key before creating files.
        # An uncertain response may be reconciled with the identical key only.
        private_json(state_path, {**prior, "adapter": ADAPTER_ID, "status": "pending",
                                 "preparationRequestHash": request_hash, "updatedAt": time.time()})
        created = upstream_json(url, "/api/trail/service/steps", token=token, owner_headers=headers, body=body, method="POST")
        step_id = created.get("id")
        if not isinstance(step_id, str) or not re.fullmatch(r"prepare-[0-9a-f]{12}", step_id):
            raise ValidationError("Preparation returned an invalid step ID")
        prior = {**prior, "id": step_id, "adapter": ADAPTER_ID, "preparationRequestHash": request_hash}
        private_json(state_path, {**prior, "status": created.get("status", "pending"), "updatedAt": time.time()})
    elif not isinstance(step_id, str) or not re.fullmatch(r"prepare-[0-9a-f]{12}", step_id):
        raise ValidationError("The saved preparation step ID is invalid")
    path = "/api/trail/service/steps/" + urllib.parse.quote(step_id, safe="")
    deadline = time.monotonic() + min(86400, max(60, int(os.environ.get("TRAIL_STEP_TIMEOUT_SECONDS", "21600"))))
    failures = 0
    while time.monotonic() < deadline:
        if (directory / "cancel").exists() or (directory.parent / "cancel").exists():
            cancel_remote_step(state_path, parameters["identity"], status="cancelled")
            raise StepCancelled("Slice cancelled during input preparation")
        try:
            status = upstream_json(url, path, token=token, owner_headers=headers)
            failures = 0
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            failures += 1
            if failures > 6:
                cancel_remote_step(state_path, parameters["identity"], status="failed")
                raise
            time.sleep(min(2 ** failures, 30))
            continue
        phase = status.get("status")
        if phase not in {"pending", "queued", "running", "completed", "failed", "cancelled"}:
            raise ValidationError("Preparation returned an unsupported status")
        if status.get("id") != step_id:
            raise ValidationError("Preparation returned a different step identity")
        private_json(state_path, {**prior, "id": step_id, "adapter": ADAPTER_ID,
                                 "preparationRequestHash": request_hash, "status": phase, "updatedAt": time.time()})
        if phase == "completed":
            outputs = status.get("outputs")
            if status.get("target") != cube.get("target"):
                raise ValidationError("Prepared inputs belong to a different sky target")
            _validate_outputs(outputs, image_only=image_only)
            private_json(completed, outputs)
            return outputs
        if phase == "cancelled":
            raise StepCancelled("Input preparation was cancelled")
        if phase == "failed":
            raise RuntimeError("AstroPhot input preparation failed; inspect the preparation step")
        time.sleep(float(os.environ.get("TRAIL_POLL_SECONDS", "2")))
    cancel_remote_step(state_path, parameters["identity"], status="failed")
    raise TimeoutError("Input preparation exceeded its time limit")
