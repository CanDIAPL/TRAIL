"""Owner-bound image conversion beside SILKEN's ARC files; no cube downloads."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse

from ...adapters import StepCancelled
from ...cleanup import cancel_remote_step
from ...metadata import ValidationError, identifier, json_data
from ...security import private_json, upstream_json


def registered_conversion(parameters: dict, file):
    # This registration supplies cleanup for the fixed generated conversion
    # lifecycle. User declarations cannot invoke it with arbitrary contracts.
    raise ValidationError("Add file conversion to a connection between declared ports")


def convert_file(*, parameters: dict, value, source: dict, target: dict, descriptor: dict):
    path = value if isinstance(value, str) else value.get("path") if isinstance(value, dict) else None
    if not isinstance(path, str) or not path.startswith("/arc/"):
        return NotImplemented
    if "\\" in path or any(part in {"", ".", ".."} for part in path[1:].split("/")) or any(ord(char) < 32 for char in path):
        raise ValidationError("Conversion input must be a valid ARC file path")
    directory = Path(os.environ["TRAIL_SLICE_DIR"]).resolve()
    key = identifier(parameters.get("conversionId"), "Conversion ID")
    index = parameters.get("conversionIndex", 0)
    if type(index) is not int or not 0 <= index < 10000:
        raise ValidationError("Conversion item index is invalid")
    state_path = directory / f"{key}.state.json"
    completed = directory / f"{key}.{index}.converted.json"
    body = {"adapter": "candiapl.file.convert.v1", "inputs": {"file": value},
            "conversion": copy.deepcopy(descriptor), "sourceMediaType": source["mediaType"], "targetMediaType": target["mediaType"]}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if completed.exists():
        prior = json.loads(completed.read_text())
        if prior.get("digest") != digest:
            raise ValidationError("Persisted conversion does not match this slice's declared input")
        return prior["file"]
    url, token = os.environ.get("TRAIL_CALLBACK_URL", ""), os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if not url or len(token) < 32:
        raise RuntimeError("SILKEN callback service is not configured")
    identity = parameters["identity"]
    headers = {"x-candiapl-subject": identity["subject"], "x-candiapl-issuer": identity["issuer"]}
    body["idempotencyKey"] = hashlib.sha256((parameters["jobId"] + "/" + parameters["sliceId"] + "/" + key + "/" + str(index)).encode()).hexdigest()
    json_data(body)

    def cancelled():
        return (directory / "cancel").exists() or (directory.parent / "cancel").exists()

    if cancelled():
        raise StepCancelled("Slice cancelled before conversion")
    prior = json.loads(state_path.read_text()) if state_path.exists() else {}
    step_id = prior.get("id") if prior.get("conversionIndex") == index else None
    if not step_id:
        created = upstream_json(url, "/api/trail/service/steps", token=token, owner_headers=headers, body=body, method="POST")
        step_id = created.get("id")
        if not isinstance(step_id, str) or not step_id.startswith("convert-") or len(step_id) > 200:
            raise ValidationError("File converter returned an invalid step ID")
        private_json(state_path, {"id": step_id, "adapter": "candiapl.file.convert.v1", "status": "pending", "conversionIndex": index,
                                  "conversion": descriptor, "startedAt": time.time()})
    endpoint = "/api/trail/service/steps/" + urllib.parse.quote(step_id, safe="")
    deadline = time.monotonic() + min(86400, max(60, int(os.environ.get("TRAIL_STEP_TIMEOUT_SECONDS", "21600"))))
    failures = 0
    while time.monotonic() < deadline:
        if cancelled():
            cancel_remote_step(state_path, identity, status="cancelled")
            raise StepCancelled("Slice cancelled during conversion")
        try:
            result = upstream_json(url, endpoint, token=token, owner_headers=headers)
            failures = 0
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            failures += 1
            if failures > 6:
                cancel_remote_step(state_path, identity, status="failed")
                raise
            time.sleep(min(2 ** failures, 30))
            continue
        status = result.get("status")
        if status not in {"pending", "queued", "running", "completed", "failed", "cancelled"}:
            raise ValidationError("File converter returned an unsupported status")
        state = {"id": step_id, "adapter": "candiapl.file.convert.v1", "status": status,
                 "conversionIndex": index, "conversion": descriptor, "updatedAt": time.time()}
        if isinstance(result.get("artifacts"), list):
            state["artifacts"] = result["artifacts"]
        private_json(state_path, state)
        if status == "completed":
            outputs = result.get("outputs")
            if not isinstance(outputs, dict) or set(outputs) != {"file"}:
                raise ValidationError("File converter omitted its declared output")
            converted = outputs["file"]
            output_path = converted if isinstance(converted, str) else converted.get("path") if isinstance(converted, dict) else None
            if (not isinstance(output_path, str) or not output_path.startswith("/arc/") or "\\" in output_path
                    or any(part in {"", ".", ".."} for part in output_path[1:].split("/"))):
                raise ValidationError("File converter returned an invalid ARC output")
            json_data(converted, max_bytes=4_194_304)
            private_json(completed, {"digest": digest, "file": converted})
            return converted
        if status in {"failed", "cancelled"}:
            if status == "cancelled":
                raise StepCancelled("File conversion was cancelled")
            raise ValidationError("File conversion failed; check the file layout and selected HDF5 dataset")
        # Small conversions often complete immediately; do not impose the
        # longer science-step polling interval on the first status refresh.
        time.sleep(min(1.0, max(0.05, float(os.environ.get("TRAIL_POLL_SECONDS", "1")))))
    cancel_remote_step(state_path, identity, status="failed")
    raise TimeoutError("File conversion exceeded its configured time limit")
