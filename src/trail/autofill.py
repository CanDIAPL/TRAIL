"""Owner-scoped, revision-cached suggestions from static source context only."""

from __future__ import annotations

import asyncio
import copy
import contextlib
import hashlib
import json
import keyword
import os
import sqlite3
import time
from pathlib import Path

from .autofill_sources import AutofillError, GitHubSourceReader, source_revision
from .autofill_provider import ProviderResult
from .metadata import IDENTIFIER, RESERVED, ValidationError, json_data, variable
from .type_catalog import public_types
from .value_schema import ArrayItemsRequired, SchemaError

PROMPT_VERSION = "trail-port-autofill-strict-arrays-v3"


class SuggestionValidationError(ValidationError):
    """Fixed categories and structural locations, never model/source values."""
    def __init__(self, category: str, location: str, message: str):
        super().__init__(message)
        self.diagnostic = {"stage": "validation", "category": category, "location": location}


def _port_error(exc: ValidationError, location: str) -> SuggestionValidationError:
    # Inspect only our validator's fixed prefixes. Never return its interpolated
    # field names or values, which can contain private repository/model text.
    message = str(exc)
    category = "port_metadata"
    if isinstance(exc.__cause__, SchemaError):
        category, location = "schema_contract", location + ".nestedSchema"
    elif message.startswith("Suggested port.name must"):
        category, location = "port_identifier", location + ".name"
    elif message.startswith("Suggested port.dataset must"):
        category, location = "port_identifier", location + ".dataset"
    elif message.startswith("Unsupported type or cardinality"):
        category = "port_type_or_cardinality"
    elif message.startswith("Unknown Suggested port field:"):
        category = "unsupported_port_field"
    elif message == "nestedSchema must be a JSON object":
        category, location = "schema_shape", location + ".nestedSchema"
    return SuggestionValidationError(category, location, "Autofill returned invalid port metadata")


def numbered_source_files(files: list[dict]) -> list[dict]:
    """Add original 1-based citation labels without mutating verified source."""
    result = []
    for item in files:
        # split("\n") matches validate_suggestion's original line-count rule,
        # including blank lines and a final empty line after a trailing LF.
        lines = item["content"].split("\n")
        result.append({**{key: value for key, value in item.items() if key != "content"},
                       "lineNumbering": "original-1-based-prefix-before-first-pipe",
                       "lineCount": len(lines),
                       "numberedContent": "\n".join(f"{index}|{line}" for index, line in enumerate(lines, 1))})
    return result


def validate_suggestion(value: dict, source: dict) -> dict:
    """Model output can propose data contracts; it cannot introduce execution."""
    try:
        json_data(value, max_bytes=131072)
    except ValidationError:
        raise SuggestionValidationError("data_bounds", "$", "Autofill returned invalid bounded JSON data") from None
    if not isinstance(value, dict) or set(value) != {"inputs", "outputs", "invocation", "evidence", "warnings"}:
        raise SuggestionValidationError("response_shape", "$", "Autofill returned an unsupported suggestion shape")
    result, names, omitted = {}, set(), set()
    for kind in ("inputs", "outputs"):
        raw = value[kind]
        if not isinstance(raw, list) or len(raw) > 32:
            raise SuggestionValidationError("port_collection", kind, "Autofill suggestions support at most 32 ports per direction")
        result[kind] = []
        for index, item in enumerate(raw):
            location = f"{kind}[{index}]"
            try:
                port = variable(item, "Suggested port")
            except ValidationError as exc:
                if not isinstance(exc.__cause__, ArrayItemsRequired):
                    raise _port_error(exc, location) from None
                # Name/shape checks precede schema validation. Keep other valid
                # suggestions; never turn uncertain arrays into implicit Any.
                name = item["name"]
                if name in names:
                    raise SuggestionValidationError("duplicate_port", location + ".name", "Suggested port names must be distinct") from None
                names.add(name)
                omitted.add((kind.removesuffix("s"), name))
                continue
            if port["name"] in names:
                raise SuggestionValidationError("duplicate_port", location + ".name", "Suggested port names must be distinct")
            names.add(port["name"])
            result[kind].append(port)
    invocation = value["invocation"]
    if not isinstance(invocation, dict) or set(invocation) != {"mode"} or not isinstance(invocation["mode"], str) or invocation["mode"] not in {"json", "argv", "files", "unknown"}:
        raise SuggestionValidationError("invocation_shape", "invocation", "Autofill invocation must describe JSON, argv, files, or unknown")
    evidence, warnings = value["evidence"], value["warnings"]
    if not isinstance(evidence, list) or len(evidence) > 64:
        raise SuggestionValidationError("evidence_collection", "evidence", "Autofill evidence exceeds the supported bounds")
    if not isinstance(warnings, list) or len(warnings) > 16:
        raise SuggestionValidationError("warning_collection", "warnings", "Autofill warnings exceed the supported bounds")
    for index, item in enumerate(warnings):
        if not isinstance(item, str) or len(item) > 512:
            raise SuggestionValidationError("warning_value", f"warnings[{index}]", "Autofill warnings exceed the supported bounds")
    files = {item["path"]: item["content"].count("\n") + 1 for item in source["files"]}
    ports = {(direction.removesuffix("s"), port["name"]) for direction in ("inputs", "outputs") for port in result[direction]}
    for index, item in enumerate(evidence):
        allowed = {"direction", "name", "path", "lineStart", "lineEnd", "confidence"}
        if not isinstance(item, dict) or set(item) != allowed or not isinstance(item["direction"], str) or not isinstance(item["name"], str) or (item["direction"], item["name"]) not in ports | omitted or not isinstance(item["path"], str) or item["path"] not in files or type(item["lineStart"]) is not int or type(item["lineEnd"]) is not int or not 1 <= item["lineStart"] <= item["lineEnd"] <= files[item["path"]] or not isinstance(item["confidence"], str) or item["confidence"] not in {"high", "medium", "low"}:
            raise SuggestionValidationError("evidence_reference", f"evidence[{index}]", "Autofill evidence must identify an inspected file and valid line range")
    evidence = [item for item in evidence if (item["direction"], item["name"]) in ports]
    warnings = list(warnings)
    if omitted:
        labels = [direction + "." + name for direction, name in sorted(omitted)]
        warning = f"Omitted {len(omitted)} ports with incomplete Array item types: " + ", ".join(labels[:4])
        warning += ". Choose explicit recursive item types during review; no Any/JSON fallback was inferred."
        warnings = warnings[:15] + [warning[:512]]
    result.update(invocation=copy.deepcopy(invocation), evidence=copy.deepcopy(evidence), warnings=warnings)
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

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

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
        self.source_reader = source_reader or GitHubSourceReader()
        self.cache = SuggestionCache(root)
        self._pending = {}
        self._max_pending = max_pending
        self._slots = asyncio.Semaphore(max_parallel)
        self._authorization_slots = asyncio.Semaphore(max_parallel)
        self._authorizations = set()

    def status(self):
        return {"schemaVersion": 1, **self.provider.status(), "reviewRequired": True, "inferenceContract": PROMPT_VERSION, "cacheScope": "owner/repository-id/repository/visibility/immutable-commit/subdirectory/schema/prompt/provider", "sourceMode": "bounded-static-read", "executionAllowed": False}

    async def availability(self):
        check = getattr(self.provider, "availability", None)
        if check:
            await check()
        return self.status()

    async def analyze(self, owner: str, request: dict, bound_repository: str | None, *, source_access=None):
        revision = source_revision(request, bound_repository)
        reader = self.source_reader.for_access(source_access)
        authorization = await self._authorize(reader, revision)
        config = self.provider.cache_identity()
        identity = {"owner": owner, **revision.public(), **authorization.cache_identity(), "prompt": PROMPT_VERSION, "schemaVersion": 1, "provider": config}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        cached = self.cache.get(owner, key)
        if cached is not None:
            return {**cached, "cached": True}
        task = self._pending.get(key)
        shared = task is not None
        if task is None:
            if not self.provider.status().get("available"):
                raise AutofillError("provider_unavailable", "The configured Copilot model and effort are unavailable")
            if len(self._pending) >= self._max_pending:
                raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429)
            task = asyncio.create_task(self._generate(owner, key, revision, config, reader, authorization))
            self._pending[key] = task
            def finished(done):
                if self._pending.get(key) is done:
                    self._pending.pop(key, None)
                if not done.cancelled():
                    done.exception()  # Retrieve failures even if all consumers disconnect.
            task.add_done_callback(finished)
        result = await asyncio.shield(task)
        # A long model call or shared task must not outlive revoked GitHub access.
        current = await self._authorize(reader, revision)
        if current.cache_identity() != authorization.cache_identity():
            raise AutofillError("repository_not_authorized", "Repository access changed during analysis; try again", 403)
        return {**copy.deepcopy(result), "cached": shared}

    async def _authorize(self, reader, revision):
        if len(self._authorizations) >= self._max_pending:
            raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429)

        async def check():
            async with self._bounded_slot(self._authorization_slots):
                return await asyncio.to_thread(reader.authorize, revision)

        # Shield the bounded read, not its response. A disconnected caller cannot
        # release a concurrency slot while its GitHub network read still runs.
        task = asyncio.create_task(check())
        self._authorizations.add(task)

        def finished(done):
            self._authorizations.discard(done)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def _generate(self, owner, key, revision, config, reader, authorization):
        async with self._bounded_slot():
            source = await asyncio.to_thread(reader.read, revision, authorization)
            context = {"schemaVersion": 1, "promptVersion": PROMPT_VERSION, "revision": revision.public(), "types": public_types(), "files": numbered_source_files(source["files"]),
                       "portNames": {"pattern": IDENTIFIER.pattern, "reserved": sorted(RESERVED | set(keyword.kwlist))}}
            try:
                raw = await self.provider.suggest(context)
                observation = raw.observation if isinstance(raw, ProviderResult) else {}
                raw = raw.suggestion if isinstance(raw, ProviderResult) else raw
                suggestion = validate_suggestion(raw, source)
            except ValidationError as exc:
                diagnostic = exc.diagnostic if isinstance(exc, SuggestionValidationError) else {"stage": "validation", "category": "invalid_contract", "location": "$"}
                error = AutofillError("suggestion_invalid", f"Copilot returned an invalid suggestion ({diagnostic['category']} at {diagnostic['location']}); review this field's contract", 502)
                error.diagnostic = diagnostic
                raise error from None
            except AutofillError:
                raise
            except Exception:
                # SDK exceptions can include request content or authentication details.
                raise AutofillError("provider_failed", "Copilot could not complete this analysis", 502) from None
            if source["truncated"]:
                suggestion["warnings"].append("Analysis used a bounded subset of source files; review uncovered entry points manually.")
            result = {"schemaVersion": 1, "reviewRequired": True, "inferenceContract": PROMPT_VERSION, "source": {key: value for key, value in source.items() if key != "files"}, "provider": {**config, **observation}, "suggestion": {key: suggestion[key] for key in ("inputs", "outputs", "invocation")}, "evidence": suggestion["evidence"], "warnings": suggestion["warnings"]}
            self.cache.put(owner, key, result)
            return result

    @contextlib.asynccontextmanager
    async def _bounded_slot(self, slots=None):
        slots = self._slots if slots is None else slots
        try:
            await asyncio.wait_for(slots.acquire(), timeout=5)
        except asyncio.TimeoutError:
            raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429) from None
        try:
            yield
        finally:
            slots.release()

    async def close(self):
        # A clean shutdown waits for owned bounded operations, not unrelated jobs.
        pending = [*self._pending.values(), *self._authorizations]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        close = getattr(self.provider, "close", None)
        if close:
            await close()
