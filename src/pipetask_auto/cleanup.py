"""Bounded, owner-authenticated cleanup of already-created remote science steps."""

from __future__ import annotations

import json
import os
import time
import urllib.parse
from pathlib import Path

from .security import private_json, upstream_json

CALLBACK_ADAPTERS = {"candiapl.cutout.v1", "astrophot.joint.v1"}


def cancel_remote_step(state_path: Path, identity: dict, *, status: str | None = None) -> bool:
    """Keep the remote ID and explicit outcome even if cancellation cannot reach it."""
    state = json.loads(state_path.read_text())
    if not state.get("id") or state.get("adapter") not in CALLBACK_ADAPTERS:
        return True
    token = os.environ.get("PIPETASK_CALLBACK_TOKEN", "")
    try:
        if len(token) < 32:
            raise RuntimeError("Callback authentication unavailable")
        result = upstream_json(
            os.environ.get("PIPETASK_CALLBACK_URL", ""),
            "/api/pipetask/service/steps/" + urllib.parse.quote(state["id"], safe=""),
            token=token,
            owner_headers={"x-candiapl-issuer": identity["issuer"], "x-candiapl-subject": identity["subject"]},
            method="DELETE", timeout=10,
        )
        phase = result.get("status")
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
    for index, _ in enumerate(request["slices"]):
        for task in request["pipeline"]["tasks"]:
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
