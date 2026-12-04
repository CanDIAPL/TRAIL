"""Persistent, owner-scoped jobs; actual work is run by Rubin pipetask processes."""

from __future__ import annotations

import json
import hashlib
import math
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .metadata import ValidationError, json_data
from .security import private_json


class IdempotencyConflict(ValidationError):
    pass


def validate_job(value: Any) -> dict:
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


class JobStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.db = self.root / "jobs.sqlite3"
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL, identity TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner, created)")
            db.execute("CREATE TABLE IF NOT EXISTS idempotency (owner TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL, job TEXT NOT NULL, PRIMARY KEY(owner,key))")
        os.chmod(self.db, 0o600)

    def connect(self):
        db = sqlite3.connect(self.db, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def create(self, owner: str, identity: dict, request: dict, idempotency_key: str | None = None) -> dict:
        request = validate_job(request)
        if idempotency_key is not None and (not idempotency_key or len(idempotency_key) > 128 or any(not 33 <= ord(char) <= 126 for char in idempotency_key)):
            raise ValidationError("Idempotency-Key must contain 1–128 visible ASCII characters")
        digest = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        job_id = str(uuid.uuid4())
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                prior = db.execute("SELECT digest,job FROM idempotency WHERE owner=? AND key=?", (owner, idempotency_key)).fetchone()
                if prior is not None:
                    if prior["digest"] != digest:
                        raise IdempotencyConflict("This Idempotency-Key was already used for a different job request")
                    return self.get(owner, prior["job"], limit=100)
            active = db.execute("SELECT COUNT(*) FROM jobs WHERE owner=? AND status IN ('queued','running')", (owner,)).fetchone()[0]
            if active >= 10:
                raise ValidationError("At most 10 active pipeline jobs are allowed per user")
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)", (job_id, owner, now, now, "queued", json.dumps(request), json.dumps(identity)))
            if idempotency_key:
                db.execute("INSERT INTO idempotency VALUES(?,?,?,?)", (owner, idempotency_key, digest, job_id))
        directory = self.root / job_id
        directory.mkdir(mode=0o700)
        private_json(directory / "request.json", {"request": request, "identity": identity})
        return self.get(owner, job_id, limit=100)

    def row(self, owner: str, job_id: str):
        if not isinstance(job_id, str) or len(job_id) != 36:
            return None
        with self.connect() as db:
            return db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()

    def get(self, owner: str, job_id: str, *, offset: int = 0, limit: int | None = None) -> dict | None:
        row = self.row(owner, job_id)
        if row is None:
            return None
        request = json.loads(row["request"])
        directory = self.root / job_id
        slices = []
        counts = {key: 0 for key in ("queued", "running", "completed", "failed", "cancelled")}
        page_bytes = 0
        next_offset = None
        for index, target in enumerate(request["targets"]):
            slice_id = f"slice-{index:05d}"
            location = directory / slice_id
            state_file = location / "state.json"
            status_file = location / "status.json"
            summary = json.loads(status_file.read_text()) if status_file.exists() else json.loads(state_file.read_text()) if state_file.exists() else {"status": "queued"}
            counts[summary["status"]] += 1
            if index < offset:
                continue
            if limit is not None and (len(slices) >= limit or next_offset is not None):
                next_offset = next_offset if next_offset is not None else index
                continue
            state = json.loads(state_file.read_text()) if state_file.exists() else {"status": "queued"}
            state = {"id": slice_id, "target": target, **state}
            state["steps"] = {}
            state["artifacts"] = []
            for step in ("cutout", "astrophot"):
                file = location / f"{step}.state.json"
                if file.exists():
                    stage = json.loads(file.read_text())
                    state["steps"][step] = stage
                    state["artifacts"].extend(stage.get("artifacts", []))
            encoded_size = len(json.dumps(state).encode())
            if limit is not None and slices and page_bytes + encoded_size > 1_500_000:
                next_offset = index
                continue
            slices.append(state)
            page_bytes += encoded_size
        return {"id": job_id, "pipeline": request["pipeline"], "name": request["name"], "status": row["status"], "createdAt": row["created"], "updatedAt": row["updated"], "counts": counts, "totalSlices": len(request["targets"]), "sliceOffset": offset, "sliceLimit": limit, "nextOffset": next_offset, "slices": slices}

    def list(self, owner: str, limit: int = 50) -> list[dict]:
        with self.connect() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM jobs WHERE owner=? ORDER BY created DESC LIMIT ?", (owner, min(100, max(1, limit))))]
        result = []
        for job_id in ids:
            snapshot = self.get(owner, job_id, limit=0)
            result.append({key: value for key, value in snapshot.items() if key not in {"slices", "sliceOffset", "sliceLimit", "nextOffset"}})
        return result

    def update(self, job_id: str, status: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE jobs SET status=?, updated=? WHERE id=?", (status, time.time(), job_id))

    def cancel(self, owner: str, job_id: str) -> dict | None:
        row = self.row(owner, job_id)
        if row is None:
            return None
        if row["status"] in {"queued", "running"}:
            directory = self.root / job_id
            (directory / "cancel").touch(mode=0o600)
            request = json.loads(row["request"])
            for index in range(len(request["targets"])):
                slice_dir = directory / f"slice-{index:05d}"
                slice_dir.mkdir(mode=0o700, exist_ok=True)
                (slice_dir / "cancel").touch(mode=0o600)
        return self.get(owner, job_id, limit=100)
