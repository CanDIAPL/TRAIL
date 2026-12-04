"""Execute real Rubin quantum graphs, independently from the source generator."""

from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .compiler import compile_pipeline
from .jobs import JobStore
from .registry import catalog
from .security import private_json, public_error


def slice_state(path: Path, value: dict) -> None:
    private_json(path, value)
    private_json(path.parent / "status.json", {"status": value["status"], "updatedAt": value["updatedAt"]})


def run_slice(store: JobStore, row: dict, index: int) -> None:
    request = json.loads(row["request"])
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
    tasks = [{"id": name, "adapter": adapter.id, "description": adapter.description, "inputs": list(adapter.inputs), "outputs": list(adapter.outputs)} for name, adapter in (("cutout", entries["candiapl.cutout.v1"]), ("astrophot", entries["astrophot.joint.v1"]))]
    source, pipeline = compile_pipeline(tasks, set(entries))
    (attempt / "generated_tasks.py").write_text(source, encoding="utf-8")
    parameters = {"jobId": job_id, "sliceId": slice_id, "identity": identity, "target": request["targets"][index], "cutout": request["cutout"], "astrophot": request["astrophot"]}
    for config in pipeline["tasks"].values():
        # PEX overrides parse strings as Python literals. Quote the entire JSON
        # string as a literal so the override stays a string (not a parsed dict).
        # repr escapes every user value; nothing here is executable input code.
        config["config"] = {"config_json": repr(json.dumps(parameters, allow_nan=False))}
    private_json(attempt / "pipeline.json", pipeline)  # JSON is a strict YAML subset.
    environment = dict(os.environ)
    environment["PIPETASK_SLICE_DIR"] = str(directory)
    source_root = str(Path(__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join((str(attempt), source_root))
    # Prevent numerical libraries multiplying server concurrency by CPU count.
    environment.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    try:
        with (attempt / "worker.log").open("xb") as log:
            os.chmod(attempt / "worker.log", 0o600)
            result = subprocess.run([sys.executable, "-m", "pipetask_auto.worker", str(attempt)], cwd=attempt, env=environment, stdout=log, stderr=subprocess.STDOUT, shell=False, timeout=172800)
        if (directory / "cancel").exists():
            slice_state(state, {"status": "cancelled", "updatedAt": time.time()})
        elif result.returncode != 0:
            slice_state(state, {"status": "failed", "error": "A pipeline step failed. The downstream fit was not started unless its cutout succeeded.", "updatedAt": time.time()})
        else:
            output = directory / "astrophot.completed.json"
            if not output.exists():
                raise RuntimeError("Quantum graph completed without its declared fit output")
            slice_state(state, {"status": "completed", "outputs": json.loads(output.read_text()), "updatedAt": time.time()})
    except BaseException as exc:
        slice_state(state, {"status": "failed", "error": public_error(exc), "updatedAt": time.time()})


class JobManager:
    """One process owns this manager; persistent checkpoints recover interrupted jobs."""

    def __init__(self, store: JobStore, concurrency: int = 2):
        self.store = store
        self.concurrency = min(8, max(1, concurrency))
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="pipetask-slice")
        self.running: dict[tuple[str, int], concurrent.futures.Future] = {}
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True, name="pipetask-queue")

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=5)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def tick(self) -> None:
        for key, future in list(self.running.items()):
            if future.done():
                future.result()
                self.store.update(key[0], "running")
                del self.running[key]
        with self.store.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY created")]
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
                if slice_["status"] not in terminal and key not in self.running and len(self.running) < self.concurrency:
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
