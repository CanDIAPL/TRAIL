"""Approved catalogue tools executed through a fixed, owner-authenticated service.

The catalogue origin is deployment configuration. Browser graphs name an approved
revision; they never provide an image, command, registry credential, or callback.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..adapters import StepCancelled
from ..metadata import ValidationError, identifier, json_data, task_manifest
from ..registry import Adapter, Integration, port
from ..security import NoRedirect, private_json, upstream_json

CLEANUP_ADAPTER = "candiapl.headless.tool.v1"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_STEP = re.compile(r"^tool-[0-9a-f]{12}$")
_CACHE_LOCK = threading.RLock()
_CACHE: dict = {"url": None, "time": 0.0, "entries": None, "error": None}
_MAXIMUM_RESPONSE = 4_194_304


def _registry_url() -> str:
    value = os.environ.get("TRAIL_PUBLISHED_REGISTRY_URL", "")
    parsed = urllib.parse.urlsplit(value)
    if (not value or len(value) > 2048 or parsed.scheme not in {"http", "https"}
            or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or "\\" in value
            or any(ord(character) < 32 for character in value)
            or any(part in {".", ".."} for part in parsed.path.split("/"))):
        raise ValidationError("The approved tool catalogue is not configured")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValidationError("The approved tool catalogue requires HTTPS")
    return value


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError("The approved tool catalogue contains duplicate fields")
        result[key] = value
    return result


def _registry_entry(value: object) -> dict:
    if type(value) is not dict:
        raise ValidationError("The approved tool catalogue contains an invalid record")
    fields = {"id", "publicationId", "revisionId", "slug", "label", "description",
              "inputs", "outputs", "execution", "runtime", "contractHash"}
    if set(value) != fields:
        raise ValidationError("The approved tool catalogue record has unsupported fields")
    for key in ("publicationId", "revisionId"):
        if type(value[key]) is not str or not _UUID.fullmatch(value[key]):
            raise ValidationError("The approved tool catalogue has an invalid revision")
    adapter_id = "mmp." + value["publicationId"] + "." + value["revisionId"]
    if value["id"] != adapter_id or not isinstance(value["contractHash"], str) or not _HASH.fullmatch(value["contractHash"]):
        raise ValidationError("The approved tool catalogue has an invalid contract reference")
    for key, maximum in (("label", 160), ("description", 2048), ("slug", 120)):
        if type(value[key]) is not str or len(value[key]) > maximum or any(ord(c) < 32 and not (key == "description" and c in "\n\t") for c in value[key]):
            raise ValidationError("The approved tool catalogue contains invalid display metadata")
    if not value["label"].strip() or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value["slug"]):
        raise ValidationError("The approved tool catalogue contains an invalid tool name")
    execution = value["execution"]
    if (type(execution) is not dict or type(execution.get("schemaVersion")) is not int
            or execution["schemaVersion"] != 1 or execution.get("kind") != "canfar-headless"
            or execution.get("registryAccess") not in {"public", "user-credentials"}):
        raise ValidationError("Published tools require the reviewed headless container contract")
    image = execution.get("image")
    if (not isinstance(image, str) or len(image) > 512
            or not re.fullmatch(r"[a-z0-9][a-z0-9.:-]*/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", image)):
        raise ValidationError("Published tools require an immutable container image")
    command = execution.get("command")
    if (not isinstance(command, list) or not 1 <= len(command) <= 128
            or not isinstance(command[0], str) or not command[0].strip()
            or type(execution.get("outputs")) is not list or type(value["runtime"]) is not dict):
        raise ValidationError("The approved container interface is incomplete")
    # MMP validates the execution grammar on publication, and the worker validates
    # it again before launch. TRAIL does not interpret or execute these commands.
    json_data(value, max_bytes=262_144)
    manifest = task_manifest({"schemaVersion": 1, "task": {
        "id": "published", "adapter": adapter_id, "description": value["description"],
        "inputs": value["inputs"], "outputs": value["outputs"],
    }}, {adapter_id})
    if any(item["cardinality"] == "unknown" for kind in ("inputs", "outputs") for item in manifest[kind]):
        raise ValidationError("Published headless tools require known port cardinalities")
    return {**copy.deepcopy(value), "inputs": manifest["inputs"], "outputs": manifest["outputs"]}


def _fetch_registry(url: str) -> dict[str, dict]:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        if "application/json" not in response.headers.get("Content-Type", "").lower():
            raise ValidationError("The approved tool catalogue did not return JSON")
        raw = response.read(_MAXIMUM_RESPONSE + 1)
    if len(raw) > _MAXIMUM_RESPONSE:
        raise ValidationError("The approved tool catalogue exceeds its response limit")
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if (type(value) is not dict or set(value) != {"schemaVersion", "tools"}
            or type(value["schemaVersion"]) is not int or value["schemaVersion"] != 1
            or type(value["tools"]) is not list or len(value["tools"]) > 500):
        raise ValidationError("The approved tool catalogue has an unsupported format")
    entries = {}
    for raw_entry in value["tools"]:
        entry = _registry_entry(raw_entry)
        if entry["id"] in entries:
            raise ValidationError("The approved tool catalogue contains a duplicate tool")
        entries[entry["id"]] = entry
    return entries


def registry_entries(*, fresh: bool = False) -> dict[str, dict]:
    """Coalesce reads, but refresh execution decisions and never reuse stale errors."""
    url = _registry_url()
    started = time.monotonic()
    with _CACHE_LOCK:
        cached = _CACHE["url"] == url and _CACHE["time"] > 0
        age = time.monotonic() - _CACHE["time"]
        # Calls that started together may share a read completed after both began.
        reusable = cached and (_CACHE["time"] >= started or not fresh and age < (1 if _CACHE["error"] else 5))
        if not reusable:
            try:
                entries = _fetch_registry(url)
            except (OSError, ValueError, RuntimeError) as exc:
                _CACHE.update(url=url, time=time.monotonic(), entries=None, error=exc)
            else:
                _CACHE.update(url=url, time=time.monotonic(), entries=entries, error=None)
        if _CACHE["error"] is not None:
            raise ValidationError("The approved tool catalogue is temporarily unavailable") from _CACHE["error"]
        return copy.deepcopy(_CACHE["entries"])


def refresh_registry() -> None:
    """Refresh before validation, submission, or dispatch; unavailable tools fail closed."""
    try:
        registry_entries(fresh=True)
    except (ValueError, RuntimeError):
        # Built-in tools and cleanup remain usable during a catalogue outage.
        # register() projects no executable published records from a failed read.
        pass


def ready() -> bool:
    if not os.environ.get("TRAIL_CALLBACK_URL") or len(os.environ.get("TRAIL_CALLBACK_TOKEN", "")) < 32:
        return False
    try:
        registry_entries()
    except (ValueError, RuntimeError):
        return False
    return True


def _disabled(parameters, value):
    raise ValidationError("Choose an approved published tool from the tool catalogue")


def cancel_step(*, state: dict, identity: dict) -> str:
    step_id = state.get("id")
    if not step_id:
        submission = state.get("submission")
        if (type(submission) is not dict or submission.get("adapter") != CLEANUP_ADAPTER
                or submission.get("idempotencyKey") != state.get("idempotencyKey")):
            raise ValidationError("Published tool cleanup requires its recorded submission")
        lookup = upstream_json(
            os.environ.get("TRAIL_CALLBACK_URL", ""),
            "/api/trail/service/steps/lookup",
            token=os.environ.get("TRAIL_CALLBACK_TOKEN", ""),
            owner_headers={"x-candiapl-issuer": identity["issuer"], "x-candiapl-subject": identity["subject"]},
            body=submission, method="POST", timeout=10,
        )
        if lookup.get("found") is not True:
            # A missing receipt does not prove an earlier POST did not execute.
            return "pending"
        step_id = (lookup.get("step") or {}).get("id")
        state["id"] = step_id
    if type(step_id) is not str or not _STEP.fullmatch(step_id):
        raise ValidationError("Published tool cleanup requires its recorded worker ID")
    result = upstream_json(
        os.environ.get("TRAIL_CALLBACK_URL", ""),
        "/api/trail/service/steps/" + step_id,
        token=os.environ.get("TRAIL_CALLBACK_TOKEN", ""),
        owner_headers={"x-candiapl-issuer": identity["issuer"], "x-candiapl-subject": identity["subject"]},
        method="DELETE", timeout=10,
    )
    return result.get("status")


class _SubmissionRejected(ValidationError):
    """A definitive client-error response confirms that creation was refused."""


def _start_step(url, token, headers, body, *, ambiguous=False):
    for attempt in range(3):
        try:
            return upstream_json(url, "/api/trail/service/steps", token=token, owner_headers=headers, body=body, method="POST")
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500 and exc.code not in {408, 429}:
                messages = {
                    "tool_unavailable": "This tool is no longer published for headless execution. Refresh the tool catalogue.",
                    "tool_revision_mismatch": "This tool has a new approved revision. Refresh tools and update the pipeline step.",
                    "idempotency_conflict": "This submission key belongs to a different request. Check the existing job before retrying.",
                    "registry_credentials_required": "Connect your account to the image registry in SILKEN settings, then submit this tool.",
                    "registry_credentials_rejected": "The image registry rejected your credentials. Update its connection in SILKEN settings.",
                    "provider_rejected": "CANFAR rejected this container request. Check its trusted registry, image, and resources.",
                }
                try:
                    error = json.loads(exc.read(8192))
                    code = error.get("code", error.get("error")) if isinstance(error, dict) else None
                    if isinstance(code, dict):
                        code = code.get("code")
                except (ValueError, OSError):
                    code = None
                message = messages.get(code) if isinstance(code, str) else None
                error_type = ValidationError if ambiguous or code == "idempotency_conflict" else _SubmissionRejected
                raise error_type(message or "The published tool could not start. Check its approved revision and registry connection.") from exc
            ambiguous = True
            if attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            ambiguous = True
            if attempt == 2:
                raise
        time.sleep(min(2 ** attempt, 4))


def _run_tool(entry: dict, parameters: dict, inputs: dict) -> dict:
    from ..cleanup import cancel_remote_step
    from .silken.adapters import _silken_owner_not_ready, _SILKEN_OWNER_WAIT_SECONDS

    directory = Path(os.environ["TRAIL_SLICE_DIR"]).resolve()
    task_id = identifier(parameters.get("taskId"), "Task ID")
    state_path = directory / f"{task_id}.state.json"
    completed_path = directory / f"{task_id}.published.completed.json"
    identity = parameters["identity"]
    headers = {"x-candiapl-issuer": identity["issuer"], "x-candiapl-subject": identity["subject"]}
    reference = {"id": entry["publicationId"], "revisionId": entry["revisionId"], "contractHash": entry["contractHash"]}
    body = {"adapter": CLEANUP_ADAPTER, "tool": reference, "inputs": inputs}
    request_hash = hashlib.sha256(json.dumps(body, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    body["idempotencyKey"] = hashlib.sha256(
        (parameters["jobId"] + "/" + parameters["sliceId"] + "/" + task_id + "/" + entry["id"]).encode()
    ).hexdigest()
    json_data(body)

    def cancelled():
        return (directory / "cancel").exists() or (directory.parent / "cancel").exists()

    if cancelled():
        raise StepCancelled("Slice cancelled before its published tool started")
    if completed_path.exists():
        prior = json.loads(completed_path.read_text(encoding="utf-8"))
        if prior.get("requestHash") != request_hash:
            raise ValidationError("Saved tool outputs belong to a different approved request")
        return prior["outputs"]
    url, token = os.environ.get("TRAIL_CALLBACK_URL", ""), os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if not url or len(token) < 32:
        raise ValidationError("The headless execution service is not configured")
    prior = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    step_id = prior.get("id")
    if ((prior.get("requestHash") is not None and prior["requestHash"] != request_hash)
            or (step_id and not _STEP.fullmatch(str(step_id)))):
        raise ValidationError("Recorded tool execution does not match this approved request")
    base_state = {"adapter": entry["id"], "cleanupAdapter": CLEANUP_ADAPTER,
                  "tool": reference, "requestHash": request_hash, "idempotencyKey": body["idempotencyKey"]}
    if not step_id:
        pending = {**base_state, "submission": body, "status": "pending", "startedAt": time.time()}
        private_json(state_path, pending)
        try:
            created = _start_step(url, token, headers, body, ambiguous=isinstance(prior.get("submission"), dict))
            step_id = created.get("id") if isinstance(created, dict) else None
            if type(step_id) is not str or not _STEP.fullmatch(step_id):
                raise ValidationError("Headless execution returned an invalid worker ID")
        except _SubmissionRejected:
            private_json(state_path, {**base_state, "status": "failed", "updatedAt": time.time()})
            raise
        except Exception:
            # Redirect, oversized, malformed, or incomplete responses can follow
            # an accepted POST. Only a definitive refusal may discard the key.
            private_json(state_path, {**pending, "status": "failed", "remoteCleanup": "unconfirmed",
                                      "cleanupError": "Submission could not be confirmed. Retry remote cleanup before replacing this job.",
                                      "updatedAt": time.time()})
            raise
        private_json(state_path, {**base_state, "id": step_id, "status": "pending", "startedAt": time.time()})
    endpoint = "/api/trail/service/steps/" + step_id
    deadline = time.monotonic() + min(86400, max(60, int(os.environ.get("TRAIL_STEP_TIMEOUT_SECONDS", "21600"))))
    failures = 0
    owner_wait_until = None
    owner_wait_message = "The owner's SILKEN workspace did not become ready in time. Open SILKEN, sign in if needed, and wait for the CANFAR workspace to be ready before retrying."
    try:
        while time.monotonic() < deadline:
            if cancelled():
                cancel_remote_step(state_path, identity, status="cancelled")
                raise StepCancelled("Slice cancelled while its headless tool was running")
            if owner_wait_until is not None and time.monotonic() >= owner_wait_until:
                raise ValidationError(owner_wait_message)
            try:
                result = upstream_json(url, endpoint, token=token, owner_headers=headers)
                failures = 0
                owner_wait_until = None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if _silken_owner_not_ready(exc):
                    # Poll the same remote work; do not resubmit on owner reconnect.
                    now = time.monotonic()
                    if owner_wait_until is None:
                        owner_wait_until = min(deadline, now + _SILKEN_OWNER_WAIT_SECONDS)
                    remaining = owner_wait_until - now
                    if remaining <= 0:
                        raise ValidationError(owner_wait_message) from None
                    failures = 0
                    time.sleep(min(30, remaining))
                    continue
                failures += 1
                if failures > 6:
                    raise
                time.sleep(min(2 ** failures, 30))
                continue
            status = result.get("status")
            if status not in {"pending", "queued", "running", "completed", "failed", "cancelled"}:
                raise ValidationError("Headless execution returned an unsupported status")
            state = {**base_state, "id": step_id, "status": status, "updatedAt": time.time()}
            artifacts = result.get("artifacts")
            if isinstance(artifacts, list):
                json_data(artifacts, max_bytes=4_194_304)
                state["artifacts"] = artifacts
            private_json(state_path, state)
            if status == "completed":
                outputs = result.get("outputs")
                if type(outputs) is not dict or set(outputs) != {item["name"] for item in entry["outputs"]}:
                    raise ValidationError("Headless execution omitted the approved output manifest")
                from ..workflows import validate_value
                for output in entry["outputs"]:
                    validate_value(outputs[output["name"]], output)
                json_data(outputs, max_bytes=4_194_304)
                private_json(completed_path, {"requestHash": request_hash, "outputs": outputs})
                return outputs
            if status == "cancelled":
                raise StepCancelled("The headless tool was cancelled")
            if status == "failed":
                raise ValidationError("The headless tool failed. Inspect its job log and declared inputs.")
            time.sleep(min(5.0, max(0.1, float(os.environ.get("TRAIL_POLL_SECONDS", "2")))))
        if owner_wait_until is not None:
            raise ValidationError(owner_wait_message)
        raise TimeoutError("The headless tool exceeded its configured time limit")
    except StepCancelled:
        # The cancellation path above already requested exact cleanup, or the remote worker is terminal.
        raise
    except Exception:
        # Keep the durable remote ID and cleanup route after publication changes.
        current = json.loads(state_path.read_text(encoding="utf-8"))
        if current.get("status") not in {"completed", "failed", "cancelled"}:
            cancel_remote_step(state_path, identity, status="failed")
        raise


def _adapter(entry: dict) -> Adapter:
    def execute(*, parameters, **values):
        return _run_tool(entry, parameters, values)

    # No generated source or eval: introspection uses the validated port names,
    # while dispatch enforces the exact same keys before calling this closure.
    execute.__signature__ = inspect.Signature(
        [inspect.Parameter("parameters", inspect.Parameter.KEYWORD_ONLY)]
        + [inspect.Parameter(item["name"], inspect.Parameter.KEYWORD_ONLY) for item in entry["inputs"]]
    )
    return Adapter(
        entry["id"], execute, entry["description"], tuple(entry["inputs"]), tuple(entry["outputs"]),
        cancel=cancel_step, label=entry["label"], publication_id=entry["publicationId"],
        revision_id=entry["revisionId"], contract_hash=entry["contractHash"],
    )


def register() -> Integration:
    cleanup = Adapter(CLEANUP_ADAPTER, _disabled, "Internal published container lifecycle.",
                      (port("value"),), (port("result"),), cancel=cancel_step, hidden=True)
    try:
        entries = registry_entries()
    except (ValueError, RuntimeError):
        entries = {}
    return Integration(
        id="published", adapters=(cleanup, *(_adapter(entry) for entry in entries.values())),
        ready=ready, health_aliases=("publishedToolsReady",),
    )
