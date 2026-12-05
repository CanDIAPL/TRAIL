"""Owner-scoped, revision-cached suggestions from static source context only."""

from __future__ import annotations

import asyncio
import copy
import contextlib
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

from .autofill_sources import AutofillError, GitHubSourceReader, source_revision
from .autofill_provider import ProviderResult
from .metadata import ValidationError, json_data, variable
from .type_catalog import public_types

PROMPT_VERSION = "trail-port-autofill-v1"


def validate_suggestion(value: dict, source: dict) -> dict:
    """Model output can propose data contracts; it cannot introduce execution."""
    json_data(value, max_bytes=131072)
    if not isinstance(value, dict) or set(value) != {"inputs", "outputs", "invocation", "evidence", "warnings"}:
        raise ValidationError("Autofill returned an unsupported suggestion shape")
    result, names = {}, set()
    for kind in ("inputs", "outputs"):
        raw = value[kind]
        if not isinstance(raw, list) or len(raw) > 32:
            raise ValidationError("Autofill suggestions support at most 32 ports per direction")
        result[kind] = []
        for item in raw:
            port = variable(item, "Suggested port")
            if port["name"] in names:
                raise ValidationError("Suggested port names must be distinct")
            names.add(port["name"])
            result[kind].append(port)
    invocation = value["invocation"]
    if not isinstance(invocation, dict) or set(invocation) != {"mode"} or not isinstance(invocation["mode"], str) or invocation["mode"] not in {"json", "argv", "files", "unknown"}:
        raise ValidationError("Autofill invocation must describe JSON, argv, files or unknown")
    evidence, warnings = value["evidence"], value["warnings"]
    if not isinstance(evidence, list) or len(evidence) > 64 or not isinstance(warnings, list) or len(warnings) > 16 or any(not isinstance(item, str) or len(item) > 512 for item in warnings):
        raise ValidationError("Autofill evidence or warnings exceed the supported bounds")
    files = {item["path"]: item["content"].count("\n") + 1 for item in source["files"]}
    ports = {(direction.removesuffix("s"), port["name"]) for direction in ("inputs", "outputs") for port in result[direction]}
    for item in evidence:
        allowed = {"direction", "name", "path", "lineStart", "lineEnd", "confidence"}
        if not isinstance(item, dict) or set(item) != allowed or not isinstance(item["direction"], str) or not isinstance(item["name"], str) or (item["direction"], item["name"]) not in ports or not isinstance(item["path"], str) or item["path"] not in files or type(item["lineStart"]) is not int or type(item["lineEnd"]) is not int or not 1 <= item["lineStart"] <= item["lineEnd"] <= files[item["path"]] or not isinstance(item["confidence"], str) or item["confidence"] not in {"high", "medium", "low"}:
            raise ValidationError("Autofill evidence must identify an inspected file and valid line range")
    result.update(invocation=copy.deepcopy(invocation), evidence=copy.deepcopy(evidence), warnings=list(warnings))
    return result


class SuggestionCache:
    """Bounded durable suggestion data; credentials and source bodies are absent."""
    def __init__(self, root: Path, *, max_entries: int = 256):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path, self.max_entries = root / "autofill.sqlite3", max_entries
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS suggestions (key TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL, accessed REAL NOT NULL, payload TEXT NOT NULL)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def get(self, owner: str, key: str):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM suggestions WHERE owner=? AND key=?", (owner, key)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE suggestions SET accessed=? WHERE owner=? AND key=?", (time.time(), owner, key))
        return json.loads(row[0])

    def put(self, owner: str, key: str, result: dict):
        json_data(result, max_bytes=262144)
        payload, now = json.dumps(result, allow_nan=False, sort_keys=True), time.time()
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO suggestions VALUES(?,?,?,?,?)", (key, owner, now, now, payload))
            db.execute("DELETE FROM suggestions WHERE key IN (SELECT key FROM suggestions ORDER BY accessed DESC LIMIT -1 OFFSET ?)", (self.max_entries,))


class AutofillService:
    def __init__(self, root: Path, provider, *, source_reader=None, max_pending=8, max_parallel=2):
        self.provider = provider
        self.source_reader = source_reader or GitHubSourceReader.from_environment()
        self.cache = SuggestionCache(root)
        self._pending = {}
        self._max_pending = max_pending
        self._slots = asyncio.Semaphore(max_parallel)

    def status(self):
        return {"schemaVersion": 1, **self.provider.status(), "reviewRequired": True, "cacheScope": "owner/repository/immutable-commit/subdirectory/schema/provider", "sourceMode": "bounded-static-read", "executionAllowed": False}

    async def availability(self):
        check = getattr(self.provider, "availability", None)
        if check:
            await check()
        return self.status()

    async def analyze(self, owner: str, request: dict, bound_repository: str | None):
        revision = source_revision(request, bound_repository)
        config = self.provider.cache_identity()
        identity = {"owner": owner, **revision.public(), "prompt": PROMPT_VERSION, "schemaVersion": 1, "provider": config}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        cached = self.cache.get(owner, key)
        if cached is not None:
            self.source_reader.authorize_cached(revision, cached["source"])
            return {**cached, "cached": True}
        task = self._pending.get(key)
        shared = task is not None
        if task is None:
            if not self.provider.status().get("available"):
                raise AutofillError("provider_unavailable", "The configured Copilot model and effort are unavailable")
            if len(self._pending) >= self._max_pending:
                raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429)
            task = asyncio.create_task(self._generate(owner, key, revision, config))
            self._pending[key] = task
            def finished(done):
                if self._pending.get(key) is done:
                    self._pending.pop(key, None)
                if not done.cancelled():
                    done.exception()  # Retrieve failures even if all consumers disconnect.
            task.add_done_callback(finished)
        result = await asyncio.shield(task)
        return {**copy.deepcopy(result), "cached": shared}

    async def _generate(self, owner, key, revision, config):
        async with self._bounded_slot():
            source = await asyncio.to_thread(self.source_reader.read, revision)
            context = {"schemaVersion": 1, "promptVersion": PROMPT_VERSION, "revision": revision.public(), "types": public_types(), "files": source["files"]}
            try:
                raw = await self.provider.suggest(context)
                observation = raw.observation if isinstance(raw, ProviderResult) else {}
                raw = raw.suggestion if isinstance(raw, ProviderResult) else raw
                suggestion = validate_suggestion(raw, source)
            except ValidationError:
                raise AutofillError("suggestion_invalid", "Copilot returned a suggestion that needs a fresh valid response", 502) from None
            except AutofillError:
                raise
            except Exception:
                # SDK exceptions can include request content or authentication details.
                raise AutofillError("provider_failed", "Copilot could not complete this analysis", 502) from None
            if source["truncated"]:
                suggestion["warnings"].append("Analysis used a bounded subset of source files; review uncovered entry points manually.")
            result = {"schemaVersion": 1, "reviewRequired": True, "source": {key: value for key, value in source.items() if key != "files"}, "provider": {**config, **observation}, "suggestion": {key: suggestion[key] for key in ("inputs", "outputs", "invocation")}, "evidence": suggestion["evidence"], "warnings": suggestion["warnings"]}
            self.cache.put(owner, key, result)
            return result

    @contextlib.asynccontextmanager
    async def _bounded_slot(self):
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=5)
        except asyncio.TimeoutError:
            raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429) from None
        try:
            yield
        finally:
            self._slots.release()

    async def close(self):
        # A clean shutdown waits for owned bounded operations, not unrelated jobs.
        pending = list(self._pending.values())
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        close = getattr(self.provider, "close", None)
        if close:
            await close()
