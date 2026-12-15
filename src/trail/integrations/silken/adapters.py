"""SILKEN integration adapters: fixed owner-authenticated remote step lifecycle."""

from __future__ import annotations

import hashlib
import copy
import json
import os
import time
import urllib.error
import urllib.parse
from pathlib import Path

from ...adapters import StepCancelled
from ...cleanup import cancel_remote_step
from ...metadata import ValidationError, identifier, json_data
from ...security import private_json, upstream_json

_SILKEN_OWNER_WAIT_SECONDS = 15 * 60
_SILKEN_OWNER_WAIT_MESSAGES = {
    409: "The job owner needs an active SILKEN sign-in to continue this pipeline",
    503: "The owner's CANFAR workspace is still starting.",
}


def _silken_owner_not_ready(exc: BaseException) -> bool:
    if not isinstance(exc, urllib.error.HTTPError):
        return False
    message = _SILKEN_OWNER_WAIT_MESSAGES.get(exc.code)
    if message is None:
        return False
    try:
        raw = exc.read(4097)
        payload = json.loads(raw) if len(raw) <= 4096 else None
    except (OSError, ValueError):
        return False
    finally:
        exc.close()
    return isinstance(payload, dict) and payload.get("error") == "pipeline_unavailable" and payload.get("message") == message


def _fit_artifacts(artifacts: object) -> dict:
    """Reuse the authenticated response's paths; never fetch or open artifacts."""
    if type(artifacts) is not list:
        raise ValidationError("Completed AstroPhot artifacts must be an array")
    groups = {"images": [], "tables": []}
    for item in artifacts:
        if type(item) is not dict:
            raise ValidationError("Completed AstroPhot artifact must be an object")
        kind = item.get("kind")
        if kind not in {"image", "table"}:
            raise ValidationError("Completed AstroPhot artifact has an unsupported kind")
        for key in ("id", "name", "path"):
            if type(item.get(key)) is not str or not item[key] or any(ord(c) < 32 for c in item[key]):
                raise ValidationError(f"Completed AstroPhot artifact is missing a valid {key}")
        path = item["path"]
        if not path.startswith("/arc/") or "\\" in path or any(part in {".", "..", ""} for part in path[1:].split("/")):
            raise ValidationError("Completed AstroPhot artifact path must be an absolute ARC file path")
        if kind == "image":
            if item.get("mime_type") != "application/fits" or not path.lower().endswith(".fits"):
                raise ValidationError("Completed AstroPhot image artifact must declare its FITS path and MIME type")
            groups["images"].append(copy.deepcopy(item))
        else:
            if not path.lower().endswith(".csv") or item.get("mime_type", "text/csv") != "text/csv":
                raise ValidationError("Completed AstroPhot table artifact must declare its CSV path")
            groups["tables"].append(copy.deepcopy(item))
    json_data(groups, max_bytes=4_194_304)
    return groups


def _step(adapter: str, parameters: dict, inputs: dict) -> dict:
    workdir = Path(os.environ["TRAIL_SLICE_DIR"]).resolve()
    output_name = "cube" if adapter == "candiapl.cutout.v1" else "fit"
    key = identifier(parameters.get("taskId") or ("cutout" if adapter == "candiapl.cutout.v1" else "astrophot"), "Task ID")
    state_path = workdir / f"{key}.state.json"
    completed = workdir / f"{key}.completed.json"
    if (workdir / "cancel").exists():
        raise StepCancelled("Slice was cancelled before remote submission")
    if completed.exists():
        return json.loads(completed.read_text(encoding="utf-8"))
    url = os.environ.get("TRAIL_CALLBACK_URL", "")
    token = os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if not url or len(token) < 32:
        raise RuntimeError("SILKEN callback service is not configured")
    owner_headers = {"x-candiapl-subject": parameters["identity"]["subject"], "x-candiapl-issuer": parameters["identity"]["issuer"]}
    idempotency_key = hashlib.sha256((parameters["jobId"] + "/" + parameters["sliceId"] + "/" + key + "/" + adapter).encode()).hexdigest()
    body = {"adapter": adapter, "target": parameters["target"], "cutout": parameters["cutout"], "astrophot": parameters.get("astrophot", {}), "inputs": inputs, "idempotencyKey": idempotency_key}
    last = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    step_id = last.get("id")
    if not step_id:
        created = upstream_json(url, "/api/trail/service/steps", token=token, owner_headers=owner_headers, body=body, method="POST")
        step_id = created.get("id")
        if not isinstance(step_id, str) or not step_id or len(step_id) > 200:
            raise ValidationError("Cutout worker returned an invalid step ID")
        private_json(state_path, {"id": step_id, "adapter": adapter, "status": "pending", "startedAt": time.time()})
    path = "/api/trail/service/steps/" + urllib.parse.quote(step_id, safe="")
    deadline = time.monotonic() + min(86400, max(60, int(os.environ.get("TRAIL_STEP_TIMEOUT_SECONDS", "21600"))))
    failures = 0
    owner_wait_until = None
    while time.monotonic() < deadline:
        if (workdir / "cancel").exists():
            cancel_remote_step(state_path, parameters["identity"], status="cancelled")
            raise StepCancelled("Slice was cancelled")
        try:
            status = upstream_json(url, path, token=token, owner_headers=owner_headers)
            failures = 0
            owner_wait_until = None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if _silken_owner_not_ready(exc):
                # The submitted worker may still finish while the owner is away.
                # Only poll its existing ID; never resubmit or change identity.
                now = time.monotonic()
                if owner_wait_until is None:
                    owner_wait_until = min(deadline, now + _SILKEN_OWNER_WAIT_SECONDS)
                remaining = owner_wait_until - now
                if remaining <= 0:
                    cancel_remote_step(state_path, parameters["identity"], status="failed")
                    raise TimeoutError("SILKEN owner workspace was not ready before the wait limit") from None
                failures = 0
                time.sleep(min(30, remaining))
                continue
            failures += 1
            if failures > 6:
                cancel_remote_step(state_path, parameters["identity"], status="failed")
                raise
            time.sleep(min(2 ** failures, 30))
            continue
        phase = status.get("status")
        if phase not in {"pending", "queued", "running", "completed", "failed", "cancelled"}:
            raise ValidationError("Worker returned an unsupported step status")
        state = {"id": step_id, "adapter": adapter, "status": phase, "updatedAt": time.time()}
        artifacts = status.get("artifacts", [])
        if isinstance(artifacts, list):
            state["artifacts"] = artifacts
        private_json(state_path, state)
        if phase == "completed":
            outputs = status.get("outputs")
            if not isinstance(outputs, dict) or set(outputs) != {output_name}:
                raise ValidationError("Worker omitted the declared output manifest")
            json_data(outputs, max_bytes=4_194_304)
            # A cutout output must stay bound to its specific input coordinate.
            # SILKEN validates ownership again when consuming this manifest.
            output = outputs[output_name]
            if not isinstance(output, dict):
                raise ValidationError("Worker output manifest must be an object")
            output.setdefault("stepId", step_id)
            output.setdefault("target", parameters["target"])
            if output.get("target") != parameters["target"]:
                raise ValidationError("Worker output belongs to a different target")
            if output_name == "fit" and "artifacts" not in output:
                output["artifacts"] = _fit_artifacts(status.get("artifacts"))
            json_data(outputs, max_bytes=4_194_304)
            private_json(completed, outputs)
            return outputs
        if phase in {"failed", "cancelled"}:
            raise StepCancelled("Upstream step was cancelled") if phase == "cancelled" else RuntimeError("Upstream astronomy step failed")
        time.sleep(float(os.environ.get("TRAIL_POLL_SECONDS", "2")))
    cancel_remote_step(state_path, parameters["identity"], status="failed")
    raise TimeoutError("Astronomy step exceeded its configured time limit")


def run_cutout(parameters: dict) -> dict:
    return _step("candiapl.cutout.v1", parameters, {})


def run_connected_cutout(parameters: dict, targetTable: dict | None = None, imageFile: dict | None = None) -> dict:
    from .orchard_inputs import connected_inputs
    parameters, inputs = connected_inputs(parameters, targetTable, imageFile)
    return _step("candiapl.cutout.v1", parameters, inputs)


def run_astrophot(parameters: dict, cube: dict) -> dict:
    if cube.get("target") != parameters["target"]:
        raise ValidationError("Cutout manifest belongs to a different sky slice")
    return _step("astrophot.joint.v1", parameters, {"cube": cube})


def cancel_step(*, state: dict, identity: dict) -> str:
    """Cancel only the opaque step selected by the owner-scoped core lifecycle."""
    token = os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("SILKEN callback authentication unavailable")
    result = upstream_json(
        os.environ.get("TRAIL_CALLBACK_URL", ""),
        "/api/trail/service/steps/" + urllib.parse.quote(state["id"], safe=""),
        token=token,
        owner_headers={"x-candiapl-issuer": identity["issuer"], "x-candiapl-subject": identity["subject"]},
        method="DELETE", timeout=10,
    )
    return result.get("status")
