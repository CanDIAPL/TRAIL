"""Bounded cleanup through the registered handler for an already-created step."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .registry import catalog
from .security import private_json


def cancel_remote_step(state_path: Path, identity: dict, *, status: str | None = None) -> bool:
    """Keep the remote ID and explicit outcome even if cancellation cannot reach it."""
    state = json.loads(state_path.read_text())
    if not state.get("id") and not (state.get("cleanupAdapter") and isinstance(state.get("submission"), dict)):
        return True
    try:
        adapter = catalog().get(state.get("cleanupAdapter") or state.get("adapter"))
        if adapter is None or adapter.cancel is None:
            raise RuntimeError("Cleanup handler is not enabled for this remote step")
        phase = adapter.cancel(state=state, identity=identity)
        if phase not in {"cancelled", "completed", "failed", "pending", "queued", "running"}:
            raise RuntimeError("Cleanup response omitted a known worker status")
        state["remoteCleanup"] = "confirmed" if phase in {"cancelled", "completed", "failed"} else "requested"
        state.pop("cleanupError", None)
    except Exception:
        state["remoteCleanup"] = "unconfirmed"
        state["cleanupError"] = "Remote worker cleanup could not be confirmed; retry cancellation before submitting a replacement."
    state["cleanupAttemptedAt"] = time.time()
    if status is not None:
        state["status"] = status
    private_json(state_path, state)
    return state["remoteCleanup"] == "confirmed"


def retry_job_cleanup(store, row: dict) -> None:
    """A queued retry only cancels known steps; it never creates or reruns science."""
    from .workflows import persisted_job
    request = persisted_job(json.loads(row["request"]))
    identity = json.loads(row["identity"])
    from .conversions import conversion_steps
    steps = [*request["pipeline"]["tasks"], *conversion_steps(request["pipeline"])]
    for index, _ in enumerate(request["slices"]):
        for task in steps:
            state_path = store.root / row["id"] / f"slice-{index:05d}" / f"{task['id']}.state.json"
            if not state_path.exists():
                continue
            state = json.loads(state_path.read_text())
            if state.get("remoteCleanup") not in {"unconfirmed", "requested"} and state.get("status") not in {"pending", "queued", "running"}:
                continue
            if not cancel_remote_step(state_path, identity):
                # An outage should not turn a bulk cleanup into thousands of
                # repeated failing requests. The visible ID/state remains retryable.
                return
