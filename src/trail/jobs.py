"""Persistent, owner-scoped generic graph runs and bounded slice views."""

from __future__ import annotations

import contextlib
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
from .workflows import persisted_job, validate_job


class IdempotencyConflict(ValidationError):
    pass




class JobStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.db = self.root / "jobs.sqlite3"
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL, identity TEXT NOT NULL)")
            if "cleanup_requested" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN cleanup_requested INTEGER NOT NULL DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner, created)")
            db.execute("CREATE TABLE IF NOT EXISTS idempotency (owner TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL, job TEXT NOT NULL, PRIMARY KEY(owner,key))")
        os.chmod(self.db, 0o600)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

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
            db.execute("INSERT INTO jobs(id,owner,created,updated,status,request,identity) VALUES(?,?,?,?,?,?,?)", (job_id, owner, now, now, "queued", json.dumps(request), json.dumps(identity)))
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
        request = persisted_job(json.loads(row["request"]))
        directory = self.root / job_id
        slices = []
        counts = {key: 0 for key in ("queued", "running", "completed", "failed", "cancelled")}
        page_bytes = 0
        next_offset = None
        for index, slice_ in enumerate(request["slices"]):
            target = slice_["target"]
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
            from .conversions import conversion_steps
            converters = {step["id"]: step for step in conversion_steps(request["pipeline"])
                          if step["execution"] == "per-slice" or (location / f"{step['id']}.state.json").exists()}
            for step in [*(task["id"] for task in request["pipeline"]["tasks"]), *converters]:
                state["steps"][step] = {"status": "pending"}
                file = location / f"{step}.state.json"
                if file.exists():
                    stage = json.loads(file.read_text())
                    state["steps"][step] = stage
                    state["artifacts"].extend(stage.get("artifacts", []))
                if step in converters:
                    state["steps"][step].update(label="Conversion", **{key: value for key, value in converters[step].items() if key != "id"})
            unresolved = [step for step in state["steps"].values() if step.get("remoteCleanup") in {"unconfirmed", "requested"}]
            if unresolved:
                state["cleanupUnconfirmed"] = True
                state["error"] = "Remote worker cleanup could not be confirmed. Retry remote cleanup before submitting a replacement."
            from .handoffs import completed_fit_summaries, completed_output_candidates
            _, state["outputOptions"] = completed_output_candidates(request, location, state["steps"])
            summaries = completed_fit_summaries(request, location, state["steps"])
            if summaries:
                state["fitSummaries"] = summaries
            encoded_size = len(json.dumps(state).encode())
            if limit is not None and slices and page_bytes + encoded_size > 1_500_000:
                next_offset = index
                continue
            slices.append(state)
            page_bytes += encoded_size
        return {"id": job_id, "pipeline": request["pipeline"]["id"], "preset": request.get("preset"), **({"pipelineLibrary": request["pipelineLibrary"]} if "pipelineLibrary" in request else {}), "name": request["name"], "status": row["status"], "cleanupRequested": bool(row["cleanup_requested"]), "createdAt": row["created"], "updatedAt": row["updated"], "counts": counts, "totalSlices": len(request["slices"]), "sliceOffset": offset, "sliceLimit": limit, "nextOffset": next_offset, "slices": slices}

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
        if row["status"] != "completed":
            directory = self.root / job_id
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            (directory / "cancel").touch(mode=0o600)
            request = persisted_job(json.loads(row["request"]))
            for index in range(len(request["slices"])):
                slice_dir = directory / f"slice-{index:05d}"
                slice_dir.mkdir(mode=0o700, exist_ok=True)
                (slice_dir / "cancel").touch(mode=0o600)
            with self.connect() as db:
                db.execute("UPDATE jobs SET cleanup_requested=1 WHERE id=? AND owner=?", (job_id, owner))
        return self.get(owner, job_id, limit=100)
