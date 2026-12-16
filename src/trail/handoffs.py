"""Completed output selection and short-lived owner-bound SILKEN handoffs."""

from __future__ import annotations

import hashlib
import contextlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path, PurePosixPath

from .metadata import ValidationError, identifier, json_data
from .security import within
from .workflows import persisted_job


class HandoffError(Exception):
    def __init__(self, message="Completed output not found", *, status=404):
        super().__init__(message)
        self.message, self.status = message, status


def _read_record(directory: Path, name: str):
    path = within(directory, name)
    if not path.is_file():
        raise ValidationError("Output record is not a regular file")
    with path.open("rb") as stream:
        data = stream.read(4_194_305)
    if len(data) > 4_194_304:
        raise ValidationError("Output record exceeds the supported size")
    value = json.loads(data)
    json_data(value, max_bytes=4_194_304)
    return value


def _arc_path(value):
    return isinstance(value, str) and len(value) <= 4096 and value.startswith("/arc/") and "\\" not in value and not any(ord(char) < 32 for char in value) and all(part not in {"", ".", ".."} for part in value.split("/")[1:])


def _candidate(raw, port, task_id, output_name):
    value = {"path": raw} if isinstance(raw, str) else raw
    if not isinstance(value, dict):
        return None
    path = value.get("path")
    if not _arc_path(path):
        return None
    semantic = value.get("semanticType") or port.get("semanticType")
    media = value.get("mediaType") or value.get("mime_type") or port.get("mediaType")
    kind = value.get("kind")
    if kind not in {"image", "table"}:
        kind = "image" if semantic in {"image", "cube", "mask", "psf"} else "table" if semantic in {"catalogue", "light_curve", "time_series"} else None
    if kind is None:
        return None
    name = value.get("name") or PurePosixPath(path).name
    if not isinstance(name, str) or not name or len(name) > 256 or any(ord(char) < 32 for char in name):
        return None
    artifact_id = hashlib.sha256(json.dumps([task_id, output_name, path, kind, name, value.get("id")], sort_keys=True).encode()).hexdigest()
    result = {"taskId": task_id, "outputName": output_name, "artifactId": artifact_id, "name": name, "path": path, "kind": kind}
    if isinstance(media, str) and len(media) <= 128:
        result["mediaType"] = media
    if isinstance(semantic, str) and len(semantic) <= 64:
        result["semanticType"] = semantic
    return result


_IMMOBILITY_WARNING = "success by immobility. Convergence not guaranteed"


def completed_fit_summaries(request: dict, directory: Path, steps: dict) -> list[dict]:
    """Return bounded scientific fields only from the matching completed tool output."""
    from .integrations.silken.astro_calibration_edge import ASTROPHOT

    summaries = []
    for task in request["pipeline"]["tasks"]:
        adapter = task.get("adapter", "")
        if not ASTROPHOT.fullmatch(adapter):
            continue
        task_id = identifier(task["id"], "Task ID")
        stage = steps.get(task_id, {})
        if stage.get("status") != "completed" or stage.get("adapter") != adapter:
            continue
        if not any(port["name"] == "results" and port.get("type") == "object" for port in task["outputs"]):
            continue
        try:
            values = _read_record(directory, task_id + ".outputs.json")
        except (ValidationError, ValueError, OSError):
            continue
        report = values.get("results") if isinstance(values, dict) else None
        if not isinstance(report, dict):
            continue
        summary = {"taskId": task_id}
        if type(report.get("fit_converged")) is bool:
            summary["converged"] = report["fit_converged"]
        if report.get("message") == _IMMOBILITY_WARNING:
            summary["warning"] = "convergence_not_guaranteed"
        chi = report.get("chi2_ndf")
        if type(chi) in (int, float) and 0 <= chi <= 1e15 and math.isfinite(chi):
            summary["chi2Ndf"] = chi
        iterations = report.get("iterations")
        if type(iterations) is int and 0 <= iterations <= 1_000_000_000:
            summary["iterations"] = iterations
        if len(summary) > 1:
            summaries.append(summary)
    return summaries


def completed_output_candidates(request: dict, directory: Path, steps: dict) -> tuple[list[dict], list[dict]]:
    """Only trusted completion records supply descriptors; callers supply names."""
    candidates, options = [], []
    for task in request["pipeline"]["tasks"]:
        task_id = identifier(task["id"], "Task ID")
        stage = steps.get(task_id, {})
        if stage.get("status") != "completed":
            continue
        outputs = None
        for suffix in ("outputs.json", "completed.json"):
            try:
                outputs = _read_record(directory, task_id + "." + suffix)
                break
            except FileNotFoundError:
                continue
            except (ValidationError, ValueError, OSError):
                break
        outputs = outputs if isinstance(outputs, dict) else {}
        for port in task["outputs"]:
            output_name, raw = port["name"], outputs.get(port["name"])
            values = [raw]
            if isinstance(raw, dict):
                for field in ("files", "artifacts"):
                    if isinstance(raw.get(field), list):
                        values.extend(raw[field])
            elif isinstance(raw, list) and port.get("cardinality") == "many":
                values.extend(raw)
            # Existing SILKEN steps declare one output manifest whose artifacts
            # are recorded on the trusted completed stage, not inside the value.
            if len(task["outputs"]) == 1 and isinstance(stage.get("artifacts"), list):
                values.extend(stage["artifacts"])
            selected, seen = [], set()
            for value in values:
                candidate = _candidate(value, port, task_id, output_name)
                if candidate is not None and candidate["artifactId"] not in seen:
                    selected.append(candidate)
                    seen.add(candidate["artifactId"])
            candidates.extend(selected)
            if selected:
                options.extend({"taskId": task_id, "outputName": output_name, "artifactId": value["artifactId"], "label": value["name"], "kind": value["kind"], "available": True} for value in selected)
            else:
                options.append({"taskId": task_id, "outputName": output_name, "artifactId": None, "label": output_name, "kind": None, "available": False, "reason": "No supported shared ARC file is available for this completed output"})
    return candidates, options


class HandoffStore:
    ttl_seconds = 900

    def __init__(self, store):
        self.store, self.path = store, store.root / "handoffs.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS handoffs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL, created REAL NOT NULL, selection TEXT NOT NULL, descriptor TEXT NOT NULL)")

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _select(self, owner, job_id, selection):
        row = self.store.row(owner, job_id)
        if row is None:
            raise HandoffError()
        if not isinstance(selection, dict) or selection.get("schemaVersion") != 1 or set(selection) - {"schemaVersion", "sliceId", "taskId", "outputName", "artifactId"}:
            raise ValidationError("Select a completed slice, task, and output")
        slice_id = selection.get("sliceId")
        if not isinstance(slice_id, str) or not re.fullmatch(r"slice-[0-9]{5}", slice_id):
            raise ValidationError("Select a valid slice ID")
        task_id = identifier(selection.get("taskId"), "Task ID")
        output_name = identifier(selection.get("outputName"), "Output name")
        artifact_id = selection.get("artifactId")
        if artifact_id is not None and (not isinstance(artifact_id, str) or not 1 <= len(artifact_id) <= 256 or any(ord(char) < 32 for char in artifact_id)):
            raise ValidationError("Select a valid output artifact")
        request = persisted_job(json.loads(row["request"]))
        if int(slice_id.removeprefix("slice-")) >= len(request["slices"]):
            raise HandoffError()
        try:
            directory = within(self.store.root, job_id + "/" + slice_id)
            stage = _read_record(directory, task_id + ".state.json")
            if not isinstance(stage, dict):
                raise ValidationError("Completed step record must be an object")
            candidates, _ = completed_output_candidates(request, directory, {task_id: stage})
        except (FileNotFoundError, ValidationError, ValueError, OSError):
            raise HandoffError() from None
        matches = [item for item in candidates if item["taskId"] == task_id and item["outputName"] == output_name and (artifact_id is None or item["artifactId"] == artifact_id)]
        if not matches:
            raise HandoffError()
        if len(matches) != 1:
            raise ValidationError("Choose one completed output artifact")
        return {"schemaVersion": 1, "jobId": job_id, "sliceId": slice_id, **matches[0]}

    def create(self, owner, job_id, selection):
        json_data(selection, max_bytes=4096)
        descriptor = self._select(owner, job_id, selection)
        now, handoff_id = time.time(), secrets.token_hex(32)
        expires = now + self.ttl_seconds
        bound = {"jobId": job_id, **selection, "artifactId": descriptor["artifactId"]}
        with self.connect() as db:
            db.execute("DELETE FROM handoffs WHERE expires<=?", (now,))
            db.execute("INSERT INTO handoffs VALUES(?,?,?,?,?,?)", (handoff_id, owner, expires, now, json.dumps(bound, sort_keys=True), json.dumps(descriptor, sort_keys=True)))
            db.execute("DELETE FROM handoffs WHERE id IN (SELECT id FROM handoffs WHERE owner=? ORDER BY created DESC LIMIT -1 OFFSET 128)", (owner,))
            db.execute("DELETE FROM handoffs WHERE id IN (SELECT id FROM handoffs ORDER BY created DESC LIMIT -1 OFFSET 1024)")
        return {"schemaVersion": 1, "id": handoff_id, "expiresAt": expires, "kind": descriptor["kind"]}

    def resolve(self, owner, handoff_id):
        if not isinstance(handoff_id, str) or not re.fullmatch(r"[0-9a-f]{64}", handoff_id):
            raise HandoffError()
        with self.connect() as db:
            row = db.execute("SELECT selection,descriptor,expires FROM handoffs WHERE id=? AND owner=? AND expires>?", (handoff_id, owner, time.time())).fetchone()
        if row is None:
            raise HandoffError()
        selection = json.loads(row[0])
        job_id = selection.pop("jobId")
        current = self._select(owner, job_id, selection)
        if current != json.loads(row[1]):
            raise HandoffError("The completed output changed; select it again", status=409)
        return {**current, "id": handoff_id, "expiresAt": row[2]}
