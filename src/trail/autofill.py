"""Owner-scoped, revision-cached suggestions from static source context only."""

from __future__ import annotations

import asyncio
import copy
import contextlib
import hashlib
import json
import keyword
import os
import re
import sqlite3
import time
from pathlib import Path

from .autofill_sources import AutofillError, GitHubSourceReader, source_revision
from .autofill_diagnostics import SuggestionValidationError
from .autofill_fits_profiles import recipe_files, recipe_cache_revision, verified_fits_recipe, verified_fits_metadata
from .autofill_identity import identity_files, refine_full_name
from .autofill_fits_header_evidence import verified_header_observations
from .autofill_provider import ProviderResult
from .autofill_recovery import (PUBLICATION_REQUEST_SECONDS, PUBLICATION_FINALIZE_RESERVE_SECONDS, configuration_binding_facts,
    PUBLICATION_CORRECTION_MIN_SECONDS, PUBLICATION_MODEL_SECONDS, correction_feedback, correction_context)
from .autofill_publication import (PUBLICATION_PROMPT_VERSION, publication_configuration,
                                   publication_context, publication_identity, validate_publication, publication_cacheable)
from .autofill_documents import DocumentError, collect_publication_context
from .autofill_interface import publication_interface
from .metadata import IDENTIFIER, RESERVED, ValidationError, json_data, variable
from .type_catalog import public_types
from .value_schema import ArrayItemsRequired, SchemaError
from .scientific_contracts import ScientificContractError

PROMPT_VERSION = "trail-port-autofill-strict-arrays-v3"


def _port_error(exc: ValidationError, location: str) -> SuggestionValidationError:
    # Inspect only our validator's fixed prefixes. Never return its interpolated
    # field names or values, which can contain private repository/model text.
    message = str(exc)
    category = "port_metadata"
    if isinstance(exc.__cause__, ScientificContractError):
        category, location = "file_schema_contract", location + ".fileSchema"
    elif isinstance(exc.__cause__, SchemaError):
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
        result.append({**{key: value for key, value in item.items() if key != "content" and not key.startswith("_")},
                       "lineNumbering": "original-1-based-prefix-before-first-pipe",
                       "lineCount": len(lines),
                       "numberedContent": "\n".join(f"{index}|{line}" for index, line in enumerate(lines, 1))})
    return result


# Navigation cues, not declarations or validation. The model must follow the
# selected executable path and cite the underlying immutable source lines.
_FILE_IO_CUES = (
    ("open_or_read", re.compile(r"\b(?:fits\s*\.\s*(?:open|getdata|getheader)|(?:read|load)_(?:fits|cube)|fits_(?:open_file|read_pix\w*|read_key\w*)|ft(?:open|dkopn|giou|gk\w*|gpv\w*|gsv\w*|ghpr))\b", re.I)),
    ("hdu_or_header", re.compile(r"\b(?:hdus?|hdul(?:ist)?|headers?)\s*\[|\bWCS\s*\(|\b(?:has_celestial|WCSAXES|NAXIS[1-9]?|CTYPE[1-9]?|BUNIT|EXTNAME|BITPIX)\b", re.I)),
    ("shape_or_conversion", re.compile(r"\.\s*(?:ndim|shape|dtype|astype)\b|\b(?:np|numpy)\s*\.\s*(?:array|asarray)\b", re.I)),
    ("create_or_write", re.compile(r"\b(?:PrimaryHDU|ImageHDU|BinTableHDU|HDUList|writeto|write_fits|fits_write_pix\w*|fits_update_key\w*|ft(?:init|crhd|phpr|ppr\w*|pky\w*))\s*\(", re.I)),
)
_FITS_SIGNAL = re.compile(r"\b(?:fits|astropy|cfitsio|fitsio|PrimaryHDU|ImageHDU|HDUList|writeto|ftopen|ftghpr|ftgpv\w*)\b", re.I)


def fits_source_anchors(files: list[dict]) -> list[dict]:
    """Locate bounded code lines worth inspecting; never infer a file schema here."""
    anchors = []
    for item in files:
        lines = item["content"].split("\n")
        if not _FITS_SIGNAL.search(item["path"]) and not any(_FITS_SIGNAL.search(line) for line in lines):
            continue
        for kind, pattern in _FILE_IO_CUES:
            hits = [i for i, line in enumerate(lines, 1) if pattern.search(line)]
            if hits:
                # Sample both ends so a reader at the top does not hide a writer
                # or an output-header operation later in the same module.
                selected = hits if len(hits) <= 6 else hits[:3] + hits[-3:]
                anchors.append({"path": item["path"], "kind": kind, "lines": selected})
            if len(anchors) == 48:
                return anchors
    return anchors


def validate_suggestion(value: dict, source: dict, *, configuration_port: str | None = None) -> dict:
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
                if kind == "inputs" and name == configuration_port:
                    raise SuggestionValidationError("publication_configuration_array_items", location + ".nestedSchema",
                        "The selected configuration has an incomplete recursive Array item type") from None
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


def _request_clock():
    return time.monotonic()


def _scientific_review_warning(issue):
    path = issue["path"]
    if len(path) > 360:
        path = path[:357] + "..."
    messages = {
        "units_missing": "Add source-supported numeric units; use 1 only for an established dimensionless quantity.",
        "file_structure_missing": "Describe source-supported FITS/HDF5 contents and payload units.",
    }
    message = messages.get(issue["code"], issue["message"][:120])
    return ("Review " + path + ": " + message)[:512]


def _publication_timeout():
    return AutofillError("provider_timeout", "Publication Auto-fill exceeded its bounded request deadline", 504)


async def _within_request(factory, deadline):
    """Stop waiting on one caller while owned shielded reads retain their slots."""
    if deadline is None:
        return await factory()
    remaining = deadline - _request_clock()
    if remaining <= 0:
        raise _publication_timeout()
    try:
        return await asyncio.wait_for(factory(), timeout=remaining)
    except asyncio.TimeoutError:
        raise _publication_timeout() from None


def _model_budget(deadline):
    if deadline is None:
        return None
    return min(PUBLICATION_MODEL_SECONDS,
               deadline - _request_clock() - PUBLICATION_FINALIZE_RESERVE_SECONDS)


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
    def __init__(self, root: Path, provider, *, source_reader=None, document_reader=None, max_pending=8, max_parallel=2):
        self.provider = provider
        self.source_reader = source_reader or GitHubSourceReader()
        self.document_reader = document_reader
        self.cache = SuggestionCache(root)
        self._pending = {}
        self._max_pending = max_pending
        self._slots = asyncio.Semaphore(max_parallel)
        self._authorization_slots = asyncio.Semaphore(max_parallel)
        self._authorizations = set()

    def status(self):
        return {"schemaVersion": 1, **self.provider.status(), "reviewRequired": True, "inferenceContract": PROMPT_VERSION, "cacheScope": "owner/repository-id/repository/visibility/immutable-commit/subdirectory/schema/prompt/provider", "sourceMode": "bounded-static-read", "executionAllowed": False,
                "publicationInferenceContract": PUBLICATION_PROMPT_VERSION, "supportedModes": ["ports", "publication"]}

    async def availability(self):
        check = getattr(self.provider, "availability", None)
        if check:
            await check()
        return self.status()

    async def analyze(self, owner: str, request: dict, bound_repository: str | None, *, source_access=None):
        revision = source_revision(request, bound_repository)
        publication = publication_configuration(request)
        deadline = _request_clock() + PUBLICATION_REQUEST_SECONDS if publication else None
        prompt_version = PUBLICATION_PROMPT_VERSION if publication else PROMPT_VERSION
        reader = self.source_reader.for_access(source_access)
        authorization = await _within_request(lambda: self._authorize(reader, revision), deadline)
        config = self.provider.cache_identity()
        identity = {"owner": owner, **revision.public(), **authorization.cache_identity(), "prompt": prompt_version, "schemaVersion": 1, "provider": config}
        if publication:
            identity["catalogue"] = publication_identity(publication)
            audit_cache_revision = recipe_cache_revision(revision)
            if audit_cache_revision is not None:
                identity["auditedRecipe"] = audit_cache_revision
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        cached = self.cache.get(owner, key)
        if cached is not None and publication and time.time() - cached.get("_publicationObservedAt", 0) > 3600:
            cached = None
        if cached is not None:
            return await _within_request(lambda: self._result(cached, reader, revision, authorization, cached=True), deadline) if publication else {**cached, "cached": True}
        task = self._pending.get(key)
        shared = task is not None
        if task is None:
            if not self.provider.status().get("available") and not (publication and recipe_files(revision)):
                raise AutofillError("provider_unavailable", "The configured Copilot model and effort are unavailable")
            if len(self._pending) >= self._max_pending:
                raise AutofillError("autofill_busy", "Autofill is busy; retry shortly", 429)
            task = asyncio.create_task(self._generate(owner, key, revision, config, reader, authorization, publication, deadline))
            self._pending[key] = task
            def finished(done):
                if self._pending.get(key) is done:
                    self._pending.pop(key, None)
                if not done.cancelled():
                    done.exception()  # Retrieve failures even if all consumers disconnect.
            task.add_done_callback(finished)
        result = await _within_request(lambda: asyncio.shield(task), deadline)
        # A long model call or shared task must not outlive revoked GitHub access.
        current = await _within_request(lambda: self._authorize(reader, revision), deadline)
        if current.cache_identity() != authorization.cache_identity():
            raise AutofillError("repository_not_authorized", "Repository access changed during analysis; try again", 403)
        return await _within_request(lambda: self._result(result, reader, revision, current, cached=shared), deadline) if publication else {**copy.deepcopy(result), "cached": shared}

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

    async def _result(self, result, reader, revision, authorization, *, cached):
        value = copy.deepcopy(result)
        candidate = value.pop("_logoCandidate", None)
        value.pop("_publicationObservedAt", None)
        cacheable = value.pop("_publicationCacheable", True)
        if candidate:
            if len(self._authorizations) >= self._max_pending:
                value["warnings"].append("Logo import was busy; a permitted icon remains available for review.")
            else:
                async def read():
                    async with self._bounded_slot(self._authorization_slots):
                        return await asyncio.to_thread(reader.read_logo, candidate, revision, authorization)
                task = asyncio.create_task(read())
                self._authorizations.add(task)
                def finished(done):
                    self._authorizations.discard(done)
                    if not done.cancelled():
                        done.exception()
                task.add_done_callback(finished)
                try:
                    value["logoAsset"] = await asyncio.shield(task)
                except (AutofillError, DocumentError, OSError, ValueError, TypeError, KeyError):
                    value["warnings"].append("The inspected logo could not be fetched safely as PNG, JPEG or WebP; review the permitted icon instead.")
        value["cached"] = cached and cacheable
        return value

    async def _verified_publication(self, owner, key, revision, config, source, publication, deadline, recipe):
        """Validate file contracts separately; variable model metadata cannot erase them."""
        name, raw_science, selection = recipe
        suggestion = publication_interface(validate_suggestion(raw_science, source), selection)
        from .scientific_contracts import headless_interface_issues
        warnings = list(suggestion["warnings"])
        issues = headless_interface_issues(suggestion["inputs"], suggestion["outputs"])
        warnings.extend(_scientific_review_warning(row) for row in issues[:15])
        if len(issues) > 15:
            warnings.append("Additional file or unit declarations require review.")
        source_urls = {item["path"]: item.get("sourceUrl") for item in source["files"]}
        evidence = [{**item, **({"source": source_urls[item["path"]]} if source_urls.get(item["path"]) else {})}
                    for item in suggestion["evidence"]]
        identity = {"name": name}
        missing = ["summary", "description", "headless", "license", "runtime"]
        observation = {"scientificContract": "exact-source-audit", "metadataModelVerified": False, "validationAttempts": 0}
        budget = min(38, _model_budget(deadline))
        if budget >= 5 and self.provider.status().get("available") and self.provider.cache_identity() == config:
            # Include bounded overview docs, not the scientific implementation.
            metadata_files = identity_files(source["files"])
            context = {"schemaVersion": 1, "promptVersion": PUBLICATION_PROMPT_VERSION, "mode": "publication",
                       "revision": revision.public(), "types": public_types(), "files": numbered_source_files(metadata_files),
                       "verifiedFitsMetadataOnly": True,
                       "portNames": {"pattern": IDENTIFIER.pattern, "reserved": sorted(RESERVED | set(keyword.kwlist))},
                       "publication": publication_context(publication), "brandingCandidates": []}
            meta_source = {"files": metadata_files}
            # Keep both calls in the same metadata budget. Do not replay a
            # rejected model payload or ask it to revisit audited scientific I/O.
            stop = _request_clock() + budget
            for attempt in range(2):
                remaining = min(stop - _request_clock(), _model_budget(deadline))
                if remaining <= 0 or (attempt and remaining < PUBLICATION_CORRECTION_MIN_SECONDS):
                    break
                observation["validationAttempts"] = attempt + 1
                try:
                    raw = await asyncio.wait_for(self.provider.suggest(copy.deepcopy(context)), timeout=remaining)
                    observed = raw.observation if isinstance(raw, ProviderResult) else {}
                    raw = raw.suggestion if isinstance(raw, ProviderResult) else raw
                    json_data(raw, max_bytes=131072)
                    identity, citations, review, missing, _ = validate_publication(raw, meta_source, publication)
                except (AutofillError, asyncio.TimeoutError, ValidationError, TypeError, ValueError) as exc:
                    feedback = correction_feedback(exc)
                    diag = getattr(exc, "diagnostic", {})
                    if not isinstance(diag, dict):
                        diag = {}
                    malformed = (isinstance(exc, AutofillError) and exc.code == "suggestion_invalid"
                                 and diag.get("stage") == "helper" and diag.get("phase") == "response"
                                 and diag.get("category") == "response_invalid_json")
                    if (attempt or not (feedback or malformed)
                            or min(stop - _request_clock(), _model_budget(deadline)) < PUBLICATION_CORRECTION_MIN_SECONDS
                            or self.provider.cache_identity() != config):
                        break
                    if malformed:
                        context = {**context, "compactJsonRetry": True}
                    else:
                        context = {**context, "verifiedMetadataCorrection": feedback}
                    observation["initialValidation"] = ({"stage": "helper", "category": "response_invalid_json", "location": "$"}
                                                        if malformed else {k: v for k, v in feedback.items() if k != "expectedRule"})
                    continue
                identity["name"] = name
                evidence.extend(citations)
                warnings.extend(review)
                observation.update({**observed, "scientificContract": "exact-source-audit",
                                    "metadataModelVerified": True, "validationAttempts": attempt + 1})
                break
            if not observation["metadataModelVerified"]:
                warnings.append("Luna publication metadata did not validate; the independently confirmed scientific fields are still included.")
        else:
            warnings.append("Luna publication metadata was unavailable; the independently confirmed scientific fields are still included.")
        if not any(row.get("field") == "name" for row in evidence):
            readme = next((x for x in source["files"] if x["path"] == "README.md"), None)
            if readme:
                hit = next((i for i, line in enumerate(readme["content"].split("\n")[:20], 1)
                            if name.casefold() in line.casefold()), None)
                if hit:
                    entry = {"field": "name", "path": "README.md", "lineStart": hit, "lineEnd": hit, "confidence": "high"}
                    if source_urls.get("README.md"):
                        entry["source"] = source_urls["README.md"]
                    evidence.append(entry)
        added = verified_fits_metadata(source, revision, identity, evidence)
        if added:
            observation["auditedMetadataFields"] = added
            missing = [field for field in missing if field not in added]
            warnings.append("Publication metadata was reconciled with the source audit for this exact revision. Review the citations.")
        if "fullName" not in added:
            refine_full_name(identity, evidence, source["files"])
        for field in ("fullName", "shortName"):
            if field not in identity:
                missing.append(field)
            else:
                missing = [item for item in missing if item != field]
        credits = {field: identity.pop(field) for field in ("authors", "affiliations") if field in identity}
        cacheable = observation["metadataModelVerified"] and publication_cacheable(identity)
        result = {"schemaVersion": 1, "reviewRequired": True, "inferenceContract": PUBLICATION_PROMPT_VERSION,
                  "source": {k: v for k, v in source.items() if k != "files" and not k.startswith("_")},
                  "provider": {**config, **observation}, "suggestion": {**identity,
                      **{k: suggestion[k] for k in ("inputs", "outputs", "invocation")}},
                  "evidence": evidence, "warnings": warnings[:32],
                  "missingFields": [field for field in dict.fromkeys(missing) if field not in {"inputs", "outputs", "name"}],
                  "_publicationObservedAt": time.time(), "_publicationCacheable": cacheable}
        header_observations = verified_header_observations(source, revision)
        if header_observations:
            result["fitsHeaderObservations"] = header_observations
        if credits:
            result["creditSuggestions"] = credits
        if cacheable:
            self.cache.put(owner, key, result)
        return result

    async def _generate(self, owner, key, revision, config, reader, authorization, publication=None, deadline=None):
        async with self._bounded_slot():
            if deadline is not None and _model_budget(deadline) <= 0:
                raise _publication_timeout()
            if publication:
                source = await asyncio.to_thread(reader.read, revision, authorization, publication=True)
                recipe = verified_fits_recipe(source, revision)
                if recipe is not None:
                    return await self._verified_publication(owner, key, revision, config, source, publication, deadline, recipe)
                if deadline is not None and _model_budget(deadline) <= 0:
                    raise _publication_timeout()
                source = await asyncio.to_thread(collect_publication_context, source, revision, reader=self.document_reader)
            else:
                source = await asyncio.to_thread(reader.read, revision, authorization)
            prompt_version = PUBLICATION_PROMPT_VERSION if publication else PROMPT_VERSION
            context = {"schemaVersion": 1, "promptVersion": prompt_version, "revision": revision.public(), "types": public_types(), "files": numbered_source_files(source["files"]),
                       "portNames": {"pattern": IDENTIFIER.pattern, "reserved": sorted(RESERVED | set(keyword.kwlist))}}
            if publication:
                context.update(mode="publication", publication=publication_context(publication),
                    fitsSourceAnchors=fits_source_anchors(source["files"]),
                    brandingCandidates=[{key: item[key] for key in ("id", "sourceUrl", "sourcePath", "description")}
                                        for item in source.get("_brandingCandidates", [])])
            correction = None
            attempts = 0
            try:
                for attempt in range(2 if publication else 1):
                    budget = _model_budget(deadline)
                    if budget is not None and budget <= 0:
                        raise _publication_timeout()
                    if publication and self.provider.cache_identity() != config:
                        raise AutofillError("provider_unavailable", "The selected provider changed during analysis", 503)
                    attempts += 1
                    try:
                        # Providers receive independent copies. Correction cannot
                        # mutate the original snapshot/catalogue through its first input.
                        operation = self.provider.suggest(copy.deepcopy(context))
                        raw = await asyncio.wait_for(operation, timeout=budget) if budget is not None else await operation
                    except asyncio.TimeoutError:
                        raise _publication_timeout() from None
                    except AutofillError as exc:
                        diagnostic = getattr(exc, "diagnostic", {})
                        if (not publication or attempt != 0 or exc.code != "suggestion_invalid"
                                or diagnostic.get("stage") != "helper" or diagnostic.get("phase") != "response"
                                or diagnostic.get("category") != "response_invalid_json"
                                or _model_budget(deadline) < PUBLICATION_CORRECTION_MIN_SECONDS):
                            raise
                        # No malformed model text is replayed or loosely parsed.
                        correction = {"stage": "helper", "category": "response_invalid_json", "location": "$"}
                        context = {**context, "compactJsonRetry": True}
                        continue
                    if deadline is not None and _request_clock() >= deadline:
                        raise _publication_timeout()
                    observation = raw.observation if isinstance(raw, ProviderResult) else {}
                    raw = raw.suggestion if isinstance(raw, ProviderResult) else raw
                    normalized_inputs = None
                    try:
                        if publication:
                            json_data(raw, max_bytes=131072)
                            if not isinstance(raw, dict) or set(raw) != {"inputs", "outputs", "invocation", "evidence", "warnings",
                                                                       "publication", "dataInterface", "logoCandidate", "missingFields"}:
                                raise SuggestionValidationError("publication_response_shape", "$", "Autofill returned an unsupported publication shape")
                            selection = raw["dataInterface"]
                            prior = context.get("correction", {}).get("previousSuggestion", {})
                            prior_selection = prior.get("dataInterface") if isinstance(prior, dict) else None
                            if (correction is not None and isinstance(prior_selection, dict)
                                    and prior_selection.get("kind") == "json-configuration"
                                    and isinstance(selection, dict) and selection.get("kind") == "direct"):
                                raise SuggestionValidationError("publication_configuration_reclassification", "dataInterface",
                                    "A correction cannot evade configuration projection by selecting a direct interface")
                            configuration_port = selection.get("configurationPort") if isinstance(selection, dict) and selection.get("kind") == "json-configuration" else None
                            suggestion = validate_suggestion(
                                {key: raw[key] for key in ("inputs", "outputs", "invocation", "evidence", "warnings")},
                                source, configuration_port=configuration_port)
                            normalized_inputs = suggestion["inputs"]
                            suggestion = publication_interface(suggestion, selection)
                            metadata, citations, warnings, missing, logo = validate_publication(raw, source, publication)
                            if (not (set(metadata) - {"logoIcon", "bannerId"})
                                    and not suggestion["inputs"] and not suggestion["outputs"]):
                                raise SuggestionValidationError("publication_no_factual_content", "publication",
                                    "Auto-fill did not establish any cited publication facts or scientific I/O")
                            if selection.get("kind") == "unknown":
                                warnings.insert(0, "A supported scientific data interface was not established from the inspected sources. Review inputs and outputs before publication.")
                            if metadata.get("headless") is True:
                                # Missing scientific details are reviewable gaps in a
                                # draft, not grounds to discard validated metadata.
                                from .scientific_contracts import headless_interface_issues
                                issues = headless_interface_issues(suggestion["inputs"], suggestion["outputs"])
                                review_warnings = [_scientific_review_warning(item) for item in issues[:15]]
                                if len(issues) > 15:
                                    review_warnings.append("Additional scientific I/O details need review before headless publication.")
                                warnings = review_warnings + warnings
                            source_urls = {item["path"]: item.get("sourceUrl") for item in source["files"]}
                            for item in suggestion["evidence"]:
                                if source_urls.get(item["path"]):
                                    item["source"] = source_urls[item["path"]]
                            suggestion["evidence"].extend(citations)
                            suggestion["warnings"].extend(warnings + source.get("_publicationWarnings", []))
                        else:
                            suggestion = validate_suggestion(raw, source)
                    except ValidationError as exc:
                        feedback = correction_feedback(exc) if publication and attempt == 0 else None
                        if feedback is None or _model_budget(deadline) < PUBLICATION_CORRECTION_MIN_SECONDS:
                            raise
                        # A rejected oversized/non-JSON candidate is never put back
                        # into a prompt. Every retry uses the complete strict validator.
                        json_data(raw, max_bytes=131072)
                        binding_facts = (
                            configuration_binding_facts(normalized_inputs, selection)
                            if feedback["category"] == "publication_configuration_binding" and normalized_inputs is not None
                            else None
                        )
                        candidate_context = correction_context(context, copy.deepcopy(raw), feedback, binding_facts=binding_facts)
                        if len(json.dumps(candidate_context, allow_nan=False).encode()) > 900000:
                            raise exc
                        correction = feedback
                        context = candidate_context
                        continue
                    break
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
            if publication:
                observation = {**observation, "validationAttempts": attempts}
                if correction is not None:
                    observation["initialValidation"] = {key: correction[key] for key in ("stage", "category", "location")}
                    suggestion["warnings"].append("An initial AI draft failed validation. One corrected draft was checked against the same inspected sources; review the suggestions for accuracy.")
            if source["truncated"]:
                suggestion["warnings"].append("Analysis used a bounded subset of source files; review uncovered entry points manually.")
            identity_cacheable = not publication or publication_cacheable(metadata)
            corrected_unknown = bool(publication and correction is not None and raw["dataInterface"]["kind"] == "unknown")
            cacheable = identity_cacheable and not corrected_unknown
            if publication and not cacheable:
                message = ("Publication metadata was recovered, but a safe scientific I/O contract remains unestablished after correction. This partial result was not cached."
                           if identity_cacheable else
                           "Only partial publication metadata could be established from the inspected sources. Identity or descriptive text remains missing; this incomplete result was not cached.")
                suggestion["warnings"].insert(0, message)
            result = {"schemaVersion": 1, "reviewRequired": True, "inferenceContract": prompt_version,
                      "source": {key: value for key, value in source.items() if key != "files" and not key.startswith("_")},
                      "provider": {**config, **observation}, "suggestion": {key: suggestion[key] for key in ("inputs", "outputs", "invocation")},
                      "evidence": suggestion["evidence"], "warnings": suggestion["warnings"][:32]}
            if publication:
                credits = {key: metadata.pop(key, []) for key in ("authors", "affiliations")}
                if credits["authors"] or credits["affiliations"]:
                    result["creditSuggestions"] = credits
                result["suggestion"].update(metadata)
                result["missingFields"] = list(dict.fromkeys([*missing, *(key for key in ("inputs", "outputs") if not suggestion[key])]))
                result["_publicationObservedAt"] = time.time()
                result["_publicationCacheable"] = cacheable
                if logo:
                    result["_logoCandidate"] = logo
            # Cache only metadata/candidate provenance; image bytes are fetched
            # separately under current source authorization on every response.
            if cacheable:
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
