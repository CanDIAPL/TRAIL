"""Coordinate typed tool-graph jobs independently from task generation and engines."""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
import uuid
from pathlib import Path

from .execution import ExecutionRequest, get_executor
from .cleanup import retry_job_cleanup
from .jobs import JobStore
from .registry import catalog
from .workflows import persisted_job
from .security import private_json, public_error


def slice_state(path: Path, value: dict) -> None:
    private_json(path, value)
    private_json(path.parent / "status.json", {"status": value["status"], "updatedAt": value["updatedAt"]})


def run_slice(store: JobStore, row: dict, index: int) -> None:
    request = persisted_job(json.loads(row["request"]))
    identity = json.loads(row["identity"])
    job_id = row["id"]
    slice_id = f"slice-{index:05d}"
    directory = store.root / job_id / slice_id
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = directory / "state.json"
    if (directory / "cancel").exists() or (directory.parent / "cancel").exists():
        slice_state(state, {"status": "cancelled", "updatedAt": time.time()})
        return
    slice_state(state, {"status": "running", "updatedAt": time.time()})
    attempt = directory / ("attempt-" + uuid.uuid4().hex)
    attempt.mkdir(mode=0o700)
    entries = catalog()
    slice_request = request["slices"][index]
    parameters = {}
    for task in request["pipeline"]["tasks"]:
        task_id = task["id"]
        parameters[task_id] = {
            **request.get("sharedParameters", {}).get(task_id, {}),
            **slice_request["parameters"].get(task_id, {}),
            "jobId": job_id, "sliceId": slice_id, "taskId": task_id, "identity": identity,
        }
    try:
        from .integrations.silken.sources import orchard_sky_source_columns
        sky_columns = orchard_sky_source_columns(request["pipeline"], parameters)
        for task in request["pipeline"]["tasks"]:
            if task["adapter"] == "candiapl.source.v1":
                # Never interpret a caller-authored internal marker.
                parameters[task["id"]].pop("_orchardSkyColumns", None)
                if task["id"] in sky_columns:
                    parameters[task["id"]]["_orchardSkyColumns"] = sky_columns[task["id"]]
        execution = ExecutionRequest(attempt, directory, request["pipeline"], parameters, slice_request["inputs"], set(entries))
        with (attempt / "worker.log").open("xb") as log:
            os.chmod(attempt / "worker.log", 0o600)
            result = get_executor(os.environ.get("TRAIL_EXECUTOR", "pipetask")).execute(execution, log)
        if (directory / "cancel").exists():
            slice_state(state, {"status": "cancelled", "updatedAt": time.time()})
        elif result.returncode != 0:
            slice_state(state, {"status": "failed", "error": "A pipeline step failed. Dependent tasks require their declared upstream outputs.", "updatedAt": time.time()})
        else:
            slice_state(state, {"status": "completed", "outputs": result.outputs, "updatedAt": time.time()})
    except BaseException as exc:
        slice_state(state, {"status": "failed", "error": public_error(exc), "updatedAt": time.time()})


class JobManager:
    """One process owns this manager; persistent checkpoints recover interrupted jobs."""

    def __init__(self, store: JobStore, concurrency: int = 2):
        self.store = store
        self.concurrency = min(8, max(1, concurrency))
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="trail-slice")
        self.running: dict[tuple[str, int], concurrent.futures.Future] = {}
        self.cleaning: dict[str, concurrent.futures.Future] = {}
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True, name="trail-queue")

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=5)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def tick(self) -> None:
        for job_id, future in list(self.cleaning.items()):
            if future.done():
                try:
                    future.result()
                finally:
                    with self.store.connect() as db:
                        db.execute("UPDATE jobs SET cleanup_requested=0 WHERE id=?", (job_id,))
                    del self.cleaning[job_id]
        for key, future in list(self.running.items()):
            if future.done():
                future.result()
                self.store.update(key[0], "running")
                del self.running[key]
        with self.store.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY created")]
            cleanups = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE cleanup_requested=1 ORDER BY updated")]
        for row in cleanups:
            if row["id"] not in self.cleaning and not any(key[0] == row["id"] for key in self.running) and len(self.running) + len(self.cleaning) < self.concurrency:
                self.cleaning[row["id"]] = self.pool.submit(retry_job_cleanup, self.store, row)
        for row in rows:
            job = self.store.get(row["owner"], row["id"])
            if job is None:
                continue
            terminal = {"completed", "failed", "cancelled"}
            if all(s["status"] in terminal for s in job["slices"]):
                counts = job["counts"]
                status = "completed" if counts["completed"] == len(job["slices"]) else "partial" if counts["completed"] else "failed" if counts["failed"] else "cancelled"
                self.store.update(row["id"], status)
                continue
            for index, slice_ in enumerate(job["slices"]):
                key = (row["id"], index)
                if slice_["status"] not in terminal and key not in self.running and len(self.running) + len(self.cleaning) < self.concurrency:
                    self.store.update(row["id"], "running")
                    self.running[key] = self.pool.submit(run_slice, self.store, row, index)
                    break  # Let other users/jobs acquire the next free slot.

    def loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                # Persistent rows survive transient filesystem/database failures.
                import logging
                logging.getLogger(__name__).exception("Pipeline queue iteration failed")
            self.stop_event.wait(1)
