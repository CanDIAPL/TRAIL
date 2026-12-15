"""Persistent owner-private drafts and explicitly published immutable pipelines.

This module stores data only. Authentication belongs to the existing internal
service boundary; compiling a public graph never submits or executes a job.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from urllib.parse import urlsplit
from pathlib import Path

from .metadata import ADAPTER_ID, ValidationError, identifier, json_data, task_manifest, variable

SOURCE_ADAPTER = "candiapl.source.v1"
PUBLIC_COLLECTIONS = {"candiapl", "community"}
ALL_COLLECTIONS = PUBLIC_COLLECTIONS | {"private"}
MAX_PRIVATE_PIPELINES = 200
MAX_DOCUMENT_BYTES = 768 * 1024
MAX_INPUTS = 64
_SECRET_KEY = re.compile(r"(?i)^(?:password|passwd|secret|token|auth|clientsecret|privateconfig|privateconfiguration|credentials?|authorization|bearer|accesstoken|refreshtoken|idtoken|apikey|privatekey|cookie|sourceid|owner|ownerid|issuer|subject)$")
_PRIVATE_TEXT = re.compile(r"""(?i)(?:/arc(?:/|$)|/home/|/users/|/work(?:space)?/|vos://|file://|(?:^|[\s"'=(])[a-z]:[\\/]|\\\\[a-z0-9]|bearer\s+\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{12,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.)""")
_URL_SECRET = re.compile(r"(?i)(?:https?://[^/\s:@]+:[^/\s@]+@|[?&](?:token|key|secret|password|signature|sig|credential|access_token)=)")
_PATH_KEY = re.compile(r"(?i)(?:path|paths|file[_-]?name|dir(?:ectory)?|work[_-]?space)$")
_DROP = object()
_MISSING = object()


class PipelineLibraryError(Exception):
    _ERRORS = {
        "pipeline_not_found": (404, "Pipeline or revision not found."),
        "pipeline_revision_conflict": (409, "This pipeline changed. Reload its latest revision before saving."),
        "pipeline_forbidden": (403, "This account cannot publish to the CanDIAPL collection."),
        "pipeline_invalid": (400, "The pipeline document or input declarations are invalid."),
        "pipeline_fork_attempt_conflict": (409, "This save attempt already belongs to a different copy. Check My pipelines before retrying."),
        "pipeline_limit_reached": (409, "The private pipeline limit has been reached."),
        "pipeline_origin_mismatch": (400, "The run does not match the selected immutable pipeline and its declared inputs."),
    }

    def __init__(self, code="pipeline_invalid"):
        self.code = code if code in self._ERRORS else "pipeline_invalid"
        self.status, self.message = self._ERRORS[self.code]
        super().__init__(self.message)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _clone(value):
    return copy.deepcopy(value)


def _revision(value):
    if type(value) is not int or not 1 <= value <= 2_147_483_647:
        raise PipelineLibraryError()
    return value


def _id(value):
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (ValueError, AttributeError):
        parsed = None
    if parsed is None or str(parsed) != value:
        raise PipelineLibraryError("pipeline_not_found")
    return value


def _text(value, limit, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()) or any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise PipelineLibraryError()
    return value.strip()


def _opaque_source(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 256 or any(not 33 <= ord(c) <= 126 for c in value) or "/" in value or "\\" in value:
        raise PipelineLibraryError()
    return value


def trusted_profile(headers):
    """Call only after internal bearer and owner identity have been verified.

    MMP derives these headers from its session/profile and reviewer database.
    Neither role nor author is accepted in a library JSON body.
    """
    encoded = headers.get("x-candiapl-author-name", "")
    label = "Community member"
    if encoded:
        if len(encoded) > 512 or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
            raise PipelineLibraryError()
        try:
            label = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise PipelineLibraryError() from None
        if not label or len(label) > 80 or any(ord(c) < 32 or ord(c) == 127 for c in label):
            raise PipelineLibraryError()
        label = label.strip() or "Community member"
        if _PRIVATE_TEXT.search(label) or _URL_SECRET.search(label):
            label = "Community member"
    role = headers.get("x-candiapl-pipeline-curator", "0")
    if role not in {"0", "1"}:
        raise PipelineLibraryError()
    return {"authorLabel": label, "canPublishCanDIAPL": role == "1"}


def _document(value):
    try:
        json_data(value, max_bytes=MAX_DOCUMENT_BYTES, max_depth=96)
        if not isinstance(value, dict) or value.get("schemaVersion") != 1 or set(value) - {"schemaVersion", "pipeline", "layout", "configuration", "samples"}:
            raise PipelineLibraryError()
        pipeline = value.get("pipeline")
        if not isinstance(pipeline, dict) or set(pipeline) - {"id", "description", "tasks", "connections", "externalInputs"}:
            raise PipelineLibraryError()
        identifier(pipeline.get("id"), "Pipeline ID")
        _text(pipeline.get("description", ""), 2048, empty=True)
        tasks, connections = pipeline.get("tasks", []), pipeline.get("connections", [])
        if not isinstance(tasks, list) or len(tasks) > 16 or not isinstance(connections, list) or len(connections) > 64:
            raise PipelineLibraryError()
        seen, sources = set(), set()
        for task in tasks:
            adapter = task.get("adapter") if isinstance(task, dict) else None
            if not isinstance(adapter, str) or not ADAPTER_ID.fullmatch(adapter):
                raise PipelineLibraryError()
            parsed = task_manifest({"schemaVersion": 1, "task": task}, {adapter})
            if parsed["id"] in seen:
                raise PipelineLibraryError()
            seen.add(parsed["id"])
            if adapter == SOURCE_ADAPTER:
                if parsed["inputs"] or len(parsed["outputs"]) != 1 or parsed["outputs"][0]["name"] != "value" or parsed["outputs"][0]["cardinality"] != "one" or not parsed["outputs"][0]["required"]:
                    raise PipelineLibraryError()
                sources.add(parsed["id"])
        external = pipeline.get("externalInputs", [])
        if not isinstance(external, list) or len(external) > 64:
            raise PipelineLibraryError()
        for edge in connections:
            if not isinstance(edge, dict) or set(edge) - {"from", "to", "conversion", "allowNumericMismatch"} or not {"from", "to"} <= edge.keys():
                raise PipelineLibraryError()
            if not isinstance(edge["from"], dict) or set(edge["from"]) - {"task", "output", "path", "projection"} or not {"task", "output"} <= edge["from"].keys():
                raise PipelineLibraryError()
            if not isinstance(edge["to"], dict) or set(edge["to"]) - {"task", "input", "path"} or not {"task", "input"} <= edge["to"].keys():
                raise PipelineLibraryError()
            if "path" in edge["to"]:
                from .projections import path_tokens
                path_tokens(edge["to"]["path"])
            for node, field in ((edge["from"], "task"), (edge["from"], "output"), (edge["to"], "task"), (edge["to"], "input")):
                identifier(node[field], field)
        for item in external:
            if not isinstance(item, dict) or set(item) != {"task", "input"}:
                raise PipelineLibraryError()
            identifier(item["task"], "External task")
            identifier(item["input"], "External input")
        layout = value.get("layout", {})
        if not isinstance(layout, dict):
            raise PipelineLibraryError()
        json_data(layout, max_bytes=32768, max_depth=32)
        configuration = value.get("configuration", {})
        if not isinstance(configuration, dict) or set(configuration) - {"parameters", "inputs"}:
            raise PipelineLibraryError()
        for field in ("parameters", "inputs"):
            mapping = configuration.get(field, {})
            if not isinstance(mapping, dict) or set(mapping) - seen:
                raise PipelineLibraryError()
            for task_id, parameters in mapping.items():
                if not isinstance(parameters, dict):
                    raise PipelineLibraryError()
                if field == "parameters":
                    if {"identity", "jobId", "sliceId", "taskId", "sourcePort"} & parameters.keys():
                        raise PipelineLibraryError()
                    if task_id in sources and (set(parameters) - {"sourceId"}):
                        raise PipelineLibraryError()
                    if task_id in sources and "sourceId" in parameters:
                        _opaque_source(parameters["sourceId"])
        samples = value.get("samples", {})
        if not isinstance(samples, dict) or set(samples) - sources:
            raise PipelineLibraryError()
        for sample in samples.values():
            if not isinstance(sample, dict) or set(sample) - {"sourceId", "label"} or "sourceId" not in sample:
                raise PipelineLibraryError()
            _opaque_source(sample["sourceId"])
            _text(sample.get("label", ""), 120, empty=True)
        result = _clone(value)
        result.setdefault("layout", {})
        result.setdefault("configuration", {})
        result["configuration"].setdefault("parameters", {})
        result["configuration"].setdefault("inputs", {})
        return result
    except (ValidationError, TypeError, ValueError, RecursionError):
        raise PipelineLibraryError() from None


def _config_descriptor(key, label, task, path, dtype, schema):
    return {"key": key, "label": label, "type": dtype, "required": True,
            "binding": {"kind": "configuration", "taskId": task, "parameterPath": path},
            "nestedSchema": schema}


def _builtin_inputs(tasks, connections=()):
    """Configuration grammar of installed scientific integrations, not AI guesses."""
    from .integrations.silken.schemas import TARGET_SCHEMA
    result = []
    for task in tasks:
        task_id, adapter = task["id"], task["adapter"]
        if adapter == "candiapl.cutout.v1":
            target = _clone(TARGET_SCHEMA)
            target["properties"]["id"]["minLength"] = 1
            target["properties"]["ra"].update(minimum=0, exclusiveMaximum=360)
            target["properties"]["dec"].update(minimum=-90, maximum=90)
            for field in ("width_arcsec", "height_arcsec"):
                target["properties"][field].update(minimum=0.01, maximum=3600)
            result.append(_config_descriptor("target", "Sky target", task_id, ["target"], "object", target))
            image = {"type": "object", "properties": {
                "id": {"type": "string", "minLength": 1},
                "type": {"type": "string", "enum": ["fits", "hips"]},
                "path": {"type": "string", "minLength": 1},
                "hdu": {"type": ["integer", "string"], "units": "1"},
                "hips_id": {"type": "string", "minLength": 1},
                "url": {"type": "string", "minLength": 1, "maxLength": 2048}},
                "required": ["type"]}
            result.append(_config_descriptor("cutout", "Cutout images and size", task_id, ["cutout"], "object",
                {"type": "object", "properties": {
                    "images": {"type": "array", "minItems": 1, "maxItems": 16, "items": image},
                    "pixels": {"type": "integer", "units": "1", "minimum": 16, "maximum": 2048}},
                 "required": ["images", "pixels"]}))
        if adapter == "candiapl.cutout.v2":
            wired = {edge["to"]["input"] for edge in connections if edge.get("to", {}).get("task") == task_id}
            target = _clone(TARGET_SCHEMA)
            if "targetTable" in wired:
                for key in ("ra", "dec"):
                    target["properties"].pop(key)
                    target["required"].remove(key)
                result.append(_config_descriptor("targetColumns", "Sky table columns (degrees)", task_id,
                    ["targetColumns"], "object", {"type": "object", "properties": {
                        "ra": {"type": "string"}, "dec": {"type": "string"}}, "required": ["ra", "dec"]}))
                result.append({**_config_descriptor("targetRow", "Table row index (zero-based)", task_id,
                    ["targetRow"], "integer", {"type": "integer", "minimum": 0, "units": "1"}), "required": False})
            result.append(_config_descriptor("target", "Sky target", task_id, ["target"], "object", target))
            if "imageFile" in wired:
                result.append({**_config_descriptor("imageSelection", "FITS selection", task_id, ["imageSelection"], "object",
                    {"type": "object", "properties": {"hdu": {"type": ["integer", "string"], "units": "1"},
                     "plane": {"type": "integer", "minimum": 0, "maximum": 99999, "units": "1"}}}), "required": False})
            else:
                result.append(_config_descriptor("cutout", "Cutout images and size", task_id, ["cutout"], "object",
                    {"type": "object", "properties": {"images": {"type": "array", "minItems": 1, "maxItems": 16,
                     "items": {"type": "object"}}, "pixels": {"type": "integer", "units": "1", "minimum": 64, "maximum": 1024}},
                     "required": ["images"]}))
        if adapter == "candiapl.astrophot.prepare.v1":
            reference = {"type": "object", "properties": {
                "path": {"type": "string", "minLength": 1},
                "hdu": {"type": ["integer", "string"], "units": "1"}}, "required": ["path"]}
            calibrated = {"type": "object", "properties": {
                name: _clone(reference) for name in ("variance", "psf", "mask")},
                "required": ["variance", "psf"]}
            calibration = {"type": "object", "properties": {
                "mode": {"type": "string", "enum": ["provided", "estimated"]},
                "per_image": {"type": "object", "additionalProperties": calibrated},
                "acknowledged": {"type": "boolean"},
                "psf_fwhm_arcsec": {"type": "number", "units": "arcsec", "exclusiveMinimum": 0, "maximum": 3600}},
                "required": ["mode"]}
            result.append(_config_descriptor("calibration", "Variance, PSF and mask", task_id, ["calibration"], "object", calibration))
            models = {"type": "array", "minItems": 1, "maxItems": 32, "items": {
                "type": "object", "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "type": {"type": "string", "minLength": 1},
                    "params": {"type": "object"},
                    "offset_ra_arcsec": {"type": "number", "units": "arcsec"},
                    "offset_dec_arcsec": {"type": "number", "units": "arcsec"}},
                "required": ["name", "type"]}}
            result.append(_config_descriptor("models", "Scene models", task_id, ["models"], "array", models))
    counts = {}
    for item in result:
        counts[item["key"]] = counts.get(item["key"], 0) + 1
    for item in result:
        if counts[item["key"]] > 1:
            item["key"] = item["binding"]["taskId"] + "_" + item["key"]
    return result


def _binding_key(binding):
    return _json(binding)


def _inputs(document, supplied=None):
    tasks = {task["id"]: task for task in document["pipeline"].get("tasks", [])}
    derived = []
    port_fields = {"type", "required", "cardinality", "units", "nestedSchema", "fileSchema", "semanticType", "mediaType", "nullable"}
    for task in tasks.values():
        if task["adapter"] == SOURCE_ADAPTER:
            port = variable(task["outputs"][0], "Source")
            derived.append({"key": task["id"], "label": (task.get("description") or task["id"])[:120],
                            **{key: _clone(value) for key, value in port.items() if key in port_fields},
                            "binding": {"kind": "source", "taskId": task["id"]}})
    for item in document["pipeline"].get("externalInputs", []):
        task = tasks.get(item["task"])
        ports = [port for port in task.get("inputs", []) if port["name"] == item["input"]] if task else []
        if len(ports) != 1:
            raise PipelineLibraryError()
        port = variable(ports[0], "External input")
        derived.append({"key": item["task"] + "_" + item["input"], "label": item["input"],
                        **{key: _clone(value) for key, value in port.items() if key in port_fields},
                        "binding": {"kind": "external", "taskId": item["task"], "input": item["input"]}})
    if supplied is None:
        raw = derived + _builtin_inputs(list(tasks.values()), document["pipeline"].get("connections", []))
        used = set()
        for item in raw:
            candidate = item["key"]
            if candidate in used:
                candidate = item["binding"]["taskId"] + "_" + candidate
            if candidate in used or len(candidate) > 128:
                raise PipelineLibraryError()
            item["key"] = candidate
            used.add(candidate)
    else:
        if not isinstance(supplied, list):
            raise PipelineLibraryError()
        raw = _clone(supplied)
        declared = {_binding_key(item.get("binding")) for item in raw if isinstance(item, dict)}
        raw.extend(item for item in derived if _binding_key(item["binding"]) not in declared)
    if len(raw) > MAX_INPUTS:
        raise PipelineLibraryError()
    result, keys, bound = [], set(), []
    try:
        for item in raw:
            allowed = {"key", "label", "binding"} | port_fields
            if not isinstance(item, dict) or set(item) - allowed or not {"key", "label", "type", "required", "binding"} <= item.keys():
                raise PipelineLibraryError()
            key = _text(item["key"], 128)
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", key) or key in keys:
                raise PipelineLibraryError()
            keys.add(key)
            label = _text(item["label"], 120)
            port = variable({"name": "value", **{name: value for name, value in item.items() if name in port_fields}}, "Pipeline input")
            binding = item["binding"]
            if not isinstance(binding, dict) or binding.get("taskId") not in tasks:
                raise PipelineLibraryError()
            kind = binding.get("kind")
            if kind == "configuration":
                path = binding.get("parameterPath")
                if set(binding) != {"kind", "taskId", "parameterPath"} or not isinstance(path, list) or not 1 <= len(path) <= 8:
                    raise PipelineLibraryError()
                for part in path:
                    if not isinstance(part, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", part) or part in {"identity", "jobId", "sliceId", "taskId", "sourcePort", "sourceId"}:
                        raise PipelineLibraryError()
                if tasks[binding["taskId"]]["adapter"] == SOURCE_ADAPTER:
                    raise PipelineLibraryError()
            elif kind in {"source", "external"}:
                target = next((entry for entry in derived if entry["binding"] == binding), None)
                if target is None:
                    raise PipelineLibraryError()
                for field in port_fields:
                    if _json(port.get(field)) != _json(target.get(field)):
                        # Both omitted cardinality and explicit one mean the same.
                        if field == "cardinality" and port.get(field) == target.get(field, "one"):
                            continue
                        raise PipelineLibraryError()
            else:
                raise PipelineLibraryError()
            for prior in bound:
                if binding == prior:
                    raise PipelineLibraryError()
                if kind == prior["kind"] == "configuration" and binding["taskId"] == prior["taskId"]:
                    a, b = binding["parameterPath"], prior["parameterPath"]
                    if a[:len(b)] == b or b[:len(a)] == a:
                        raise PipelineLibraryError()
            bound.append(binding)
            result.append({"key": key, "label": label, **{field: _clone(port[field]) for field in port_fields if field in port},
                           "binding": _clone(binding)})
        json_data(result, max_bytes=131072, max_depth=96)
    except (ValidationError, TypeError, ValueError, RecursionError):
        raise PipelineLibraryError() from None
    return result


def _reconcile_inputs(previous, document):
    """Refresh graph-derived ports while retaining compatible custom parameters."""
    old_tasks = {task["id"]: task["adapter"] for task in previous["document"]["pipeline"].get("tasks", [])}
    new_tasks = {task["id"]: task["adapter"] for task in document["pipeline"].get("tasks", [])}
    old_inputs = {_binding_key(item["binding"]): item for item in previous["inputs"]}
    fresh = _inputs(document)
    fresh_keys = {_binding_key(item["binding"]) for item in fresh}
    preserved, warnings = {}, []
    for key, item in old_inputs.items():
        task_id = item["binding"]["taskId"]
        same_task = task_id in new_tasks and new_tasks[task_id] == old_tasks.get(task_id)
        if item["binding"]["kind"] == "configuration" and same_task:
            preserved[key] = _clone(item)
        elif not same_task or key not in fresh_keys:
            warnings.append(f"Removed input {item['key']} because task {task_id} or its external port was removed or replaced.")
    result, used = [], {item["key"] for item in preserved.values()}
    for item in fresh:
        key = _binding_key(item["binding"])
        if key in preserved:
            result.append(preserved.pop(key))
            continue
        old = old_inputs.get(key)
        same_task = old and old_tasks.get(item["binding"]["taskId"]) == new_tasks.get(item["binding"]["taskId"])
        if same_task and item["binding"]["kind"] in {"source", "external"}:
            contract = lambda value: {field: content for field, content in value.items() if field not in {"key", "label", "binding"}}
            if _json(contract(old)) != _json(contract(item)):
                warnings.append(f"Input {old['key']} now uses the changed graph port contract. Review its selected data before running.")
            item = {**item, "key": old["key"], "label": old["label"]}
        base = item["key"][:128]
        chosen, suffix = base, 2
        while chosen in used:
            tail = "_" + str(suffix)
            chosen = base[:128 - len(tail)] + tail
            suffix += 1
        if chosen != item["key"]:
            warnings.append(f"Renamed a derived input key to {chosen} to keep input identifiers distinct.")
        item["key"] = chosen
        used.add(chosen)
        result.append(item)
    result.extend(preserved.values())
    return _inputs(document, result), warnings


def _public_safe(value, warnings, *, field="", schema=False, filesystem=False):
    """Remove values, not permissions; never emit removed source values in warnings."""
    if isinstance(value, str):
        sensitive = _PRIVATE_TEXT.search(value) or _URL_SECRET.search(value)
        path = filesystem and value and (_PATH_KEY.search(field) or value.startswith(("/", "~", "./", "../")))
        if sensitive or path:
            warnings.add("Private paths or credential-bearing values were removed. Rebind inputs before running.")
            return "" if filesystem and _PATH_KEY.search(field) else _DROP
        return value
    if isinstance(value, list):
        result = []
        for child in value:
            cleaned = _public_safe(child, warnings, field=field, schema=schema, filesystem=filesystem)
            if cleaned is not _DROP:
                result.append(cleaned)
        return result
    if not isinstance(value, dict):
        return value
    result = {}
    for key, child in value.items():
        if _PRIVATE_TEXT.search(key) or _URL_SECRET.search(key) or any(ord(c) < 32 for c in key):
            if schema:
                raise PipelineLibraryError()
            warnings.add("Private paths or credential-bearing values were removed. Rebind inputs before running.")
            continue
        normalized = re.sub(r"[^a-z0-9]", "", key.lower())
        if not schema and _SECRET_KEY.fullmatch(normalized):
            warnings.add("Private paths or credential-bearing values were removed. Rebind inputs before running.")
            continue
        if key in {"nestedSchema", "fileSchema"}:
            cleaned = _public_safe(child, warnings, schema=True)
        elif schema and key == "properties" and isinstance(child, dict):
            cleaned = {name: _public_safe(definition, warnings, field=name, schema=True) for name, definition in child.items()}
        elif key == "defaultValue":
            cleaned = _public_safe(child, warnings, field=field or key, filesystem=True)
        elif schema and key in {"default", "examples"}:
            cleaned = _public_safe(child, warnings, field=field or key, filesystem=True)
        elif schema and key in {"const", "enum"}:
            cleaned = _public_safe(child, warnings, field=key, schema=True)
            if cleaned is _DROP or cleaned != child:
                # Removing a private constant would weaken a scientific contract.
                raise PipelineLibraryError()
        else:
            cleaned = _public_safe(child, warnings, field=key, schema=schema, filesystem=filesystem)
        if cleaned is not _DROP:
            result[key] = cleaned
    return result


def public_document(document, inputs):
    """Return an explicit, reviewable template without private source bindings."""
    result, warnings = _clone(document), set()
    if result.pop("samples", None):
        warnings.add("Test samples were removed. Choose your own input data before running.")
    parameters = result["configuration"]["parameters"]
    if result["configuration"].get("inputs"):
        result["configuration"]["inputs"] = {}
        warnings.add("External input bindings were removed. Choose your own input data before running.")
    for task in result["pipeline"].get("tasks", []):
        task_id = task["id"]
        if task["adapter"] == SOURCE_ADAPTER:
            if parameters.pop(task_id, None):
                warnings.add("Source bindings were removed. Choose your own input data before running.")
            for port in task.get("outputs", []):
                port.pop("defaultValue", None)
        if task["adapter"] in {"candiapl.cutout.v1", "candiapl.cutout.v2"}:
            target = parameters.get(task_id, {}).get("target")
            if isinstance(target, dict) and ("ra" in target or "dec" in target):
                target.update(id="", ra=None, dec=None)
                warnings.add("Example target coordinates were cleared. Select a target before running.")
        if task["adapter"] == "candiapl.astrophot.prepare.v1":
            calibration = parameters.get(task_id, {}).get("calibration")
            if isinstance(calibration, dict) and calibration.get("mode") == "estimated":
                calibration["acknowledged"] = False
                warnings.add("Estimated calibration requires a fresh acknowledgement for each run.")
    # Data path defaults on any graph port are private, including nested defaults.
    configuration = result.pop("configuration")
    for task in result["pipeline"].get("tasks", []):
        for port in task.get("inputs", []) + task.get("outputs", []):
            if port.get("type") in {"file", "directory"} and "defaultValue" in port:
                port.pop("defaultValue")
                warnings.add("File defaults were removed. Select data for your own account before running.")
    result = _public_safe(result, warnings)
    result["configuration"] = _public_safe(configuration, warnings, filesystem=True)
    safe_inputs = _public_safe(inputs, warnings)
    if inputs:
        warnings.add("Review every declared input and rebind data for your account before running.")
    return _document(result), safe_inputs, sorted(warnings)


def _hash(document, inputs):
    return hashlib.sha256(_json({"document": document, "inputs": inputs}).encode("utf-8")).hexdigest()


def _provenance(document, forked=None):
    tools = []
    for task in document["pipeline"].get("tasks", []):
        adapter = task["adapter"]
        match = re.fullmatch(r"mmp\.([0-9a-f-]{36})\.([0-9a-f-]{36})", adapter)
        item = {"adapter": adapter}
        if match:
            item.update(publicationId=match[1], revisionId=match[2])
        if item not in tools:
            tools.append(item)
    result = {"tools": tools}
    if forked:
        result["forkedFrom"] = forked
    return result


def _validate_public(document):
    from .registry import catalog
    from .validation import validate_pipeline
    result = validate_pipeline({"schemaVersion": 1, "pipeline": document["pipeline"]}, catalog(refresh_published=True))
    if not result["valid"] or not result["runnable"]:
        raise PipelineLibraryError()


class PipelineLibrary:
    def __init__(self, root: Path, *, validate_public=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = self.root / "pipelines.sqlite3"
        descriptor = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(descriptor)
        os.chmod(self.path, 0o600)
        self.validate_public = validate_public or _validate_public
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pipelines (
                  id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision INTEGER NOT NULL,
                  active_public_revision INTEGER, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS pipelines_owner ON pipelines(owner,deleted);
                CREATE TABLE IF NOT EXISTS pipeline_private_revisions (
                  id TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
                  summary TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY(id,revision));
                CREATE TABLE IF NOT EXISTS pipeline_public_revisions (
                  id TEXT NOT NULL, revision INTEGER NOT NULL, collection TEXT NOT NULL,
                  updated REAL NOT NULL, summary TEXT NOT NULL, record TEXT NOT NULL,
                  PRIMARY KEY(id,revision));
            """)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _head(self, db, owner, pipeline_id, *, include_deleted=False):
        _id(pipeline_id)
        row = db.execute("SELECT * FROM pipelines WHERE id=? AND owner=?", (pipeline_id, owner)).fetchone()
        if row is None or (row["deleted"] and not include_deleted):
            raise PipelineLibraryError("pipeline_not_found")
        return row

    def _expect(self, row, expected):
        if row["revision"] != _revision(expected):
            raise PipelineLibraryError("pipeline_revision_conflict")

    def _private(self, db, pipeline_id, revision):
        row = db.execute("SELECT record FROM pipeline_private_revisions WHERE id=? AND revision=?", (pipeline_id, revision)).fetchone()
        if row is None:
            raise PipelineLibraryError("pipeline_not_found")
        return json.loads(row["record"])

    def _public(self, db, pipeline_id, revision):
        row = db.execute("SELECT record FROM pipeline_public_revisions WHERE id=? AND revision=?", (pipeline_id, revision)).fetchone()
        if row is None:
            raise PipelineLibraryError("pipeline_not_found")
        return json.loads(row["record"])

    def _decorate(self, db, owner, record, *, private=False):
        head = db.execute("SELECT owner,active_public_revision FROM pipelines WHERE id=?", (record["id"],)).fetchone()
        result = _clone(record)
        result["owned"] = head is not None and head["owner"] == owner
        if private:
            result["publication"] = None
            if head and head["active_public_revision"] is not None:
                public = self._public(db, record["id"], head["active_public_revision"])
                result["publication"] = {key: public[key] for key in ("id", "revision", "collection", "contentHash")}
        return result

    def _payload(self, payload, *, updating=False):
        allowed = {"name", "description", "document", "inputs"} | ({"expectedRevision"} if updating else set())
        if not isinstance(payload, dict) or set(payload) - allowed or not {"name", "document"} <= payload.keys():
            raise PipelineLibraryError()
        name = _text(payload["name"], 120)
        description = _text(payload.get("description", ""), 2048, empty=True)
        document = _document(payload["document"])
        inputs = _inputs(document, payload.get("inputs"))
        return name, description, document, inputs

    def _summary(self, record):
        return {key: value for key, value in record.items() if key not in {"document", "reviewWarnings", "provenance"}}

    def _insert_private(self, db, record):
        db.execute("INSERT INTO pipeline_private_revisions(id,revision,updated,summary,record) VALUES(?,?,?,?,?)",
                   (record["id"], record["revision"], record["updatedAt"], _json(self._summary(record)), _json(record)))
        db.execute("UPDATE pipelines SET revision=? WHERE id=?", (record["revision"], record["id"]))

    def create(self, owner, profile, payload, *, forked=None):
        return self._create_record(owner, profile, *self._payload(payload), forked=forked)

    def _create_record(self, owner, profile, name, description, document, inputs, *, forked=None, warnings=(), attempt_id=None):
        now = time.time()
        pipeline_id = (str(uuid.uuid5(uuid.NAMESPACE_URL, _json(["trail:edited-pipeline-fork:v1", owner, attempt_id])))
                       if attempt_id is not None else str(uuid.uuid4()))
        record = {"id": pipeline_id, "revision": 1, "name": name, "description": description,
                  "visibility": "private", "collection": "private", "authorLabel": profile["authorLabel"],
                  "createdAt": now, "updatedAt": now, "document": document, "inputs": inputs,
                  "contentHash": _hash(document, inputs), "reviewWarnings": list(warnings),
                  "provenance": _provenance(document, forked)}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if attempt_id is not None:
                prior = db.execute("SELECT owner,deleted FROM pipelines WHERE id=?", (pipeline_id,)).fetchone()
                if prior is not None:
                    if prior["owner"] != owner or prior["deleted"]:
                        raise PipelineLibraryError("pipeline_fork_attempt_conflict")
                    saved = self._private(db, pipeline_id, 1)
                    if any(saved[key] != record[key] for key in ("name", "description", "contentHash", "provenance")):
                        raise PipelineLibraryError("pipeline_fork_attempt_conflict")
                    return self._decorate(db, owner, saved, private=True)
            count = db.execute("SELECT COUNT(*) FROM pipelines WHERE owner=? AND deleted=0", (owner,)).fetchone()[0]
            if count >= MAX_PRIVATE_PIPELINES:
                raise PipelineLibraryError("pipeline_limit_reached")
            db.execute("INSERT INTO pipelines(id,owner,revision) VALUES(?,?,1)", (pipeline_id, owner))
            self._insert_private(db, record)
            return self._decorate(db, owner, record, private=True)

    def get(self, owner, pipeline_id, revision=None):
        with self.connect() as db:
            head = self._head(db, owner, pipeline_id, include_deleted=revision is not None)
            record = self._private(db, pipeline_id, _revision(revision) if revision is not None else head["revision"])
            return self._decorate(db, owner, record, private=True)

    def get_public(self, owner, pipeline_id, revision):
        _id(pipeline_id)
        with self.connect() as db:
            return self._decorate(db, owner, self._public(db, pipeline_id, _revision(revision)))

    def list(self, owner, profile, collection=None, *, offset=0, limit=100):
        if collection not in {None, "mine", *PUBLIC_COLLECTIONS} or type(offset) is not int or not 0 <= offset <= 100000 or type(limit) is not int or not 1 <= limit <= 200:
            raise PipelineLibraryError()
        queries, values = [], []
        if collection in {None, "mine"}:
            queries.append("SELECT r.summary,r.updated,p.id,0 AS public FROM pipelines p JOIN pipeline_private_revisions r ON r.id=p.id AND r.revision=p.revision WHERE p.owner=? AND p.deleted=0")
            values.append(owner)
        if collection != "mine":
            query = "SELECT r.summary,r.updated,p.id,1 AS public FROM pipelines p JOIN pipeline_public_revisions r ON r.id=p.id AND r.revision=p.active_public_revision WHERE p.deleted=0"
            if collection is not None:
                query += " AND r.collection=?"
                values.append(collection)
            queries.append(query)
        query = "SELECT * FROM (" + " UNION ALL ".join(queries) + ") ORDER BY updated DESC,id,public LIMIT ? OFFSET ?"
        with self.connect() as db:
            rows = db.execute(query, (*values, limit + 1, offset)).fetchall()
            selected, size = [], 0
            for row in rows[:limit]:
                record = json.loads(row["summary"])
                decorated = self._decorate(db, owner, record, private=not row["public"])
                item_bytes = len(_json(decorated).encode("utf-8"))
                if selected and size + item_bytes > 3_000_000:
                    break
                selected.append(decorated)
                size += item_bytes
            return {"pipelines": selected, "capabilities": {"canPublishCanDIAPL": profile["canPublishCanDIAPL"]},
                    "nextOffset": offset + len(selected) if len(selected) < len(rows) else None}

    def update(self, owner, profile, pipeline_id, payload):
        name, description, document, inputs = self._payload(payload, updating=True)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            head = self._head(db, owner, pipeline_id)
            self._expect(head, payload.get("expectedRevision"))
            old = self._private(db, pipeline_id, head["revision"])
            warnings = []
            if "inputs" not in payload:
                inputs, warnings = _reconcile_inputs(old, document)
            record = {**old, "revision": head["revision"] + 1, "name": name, "description": description,
                      "authorLabel": profile["authorLabel"], "updatedAt": time.time(), "document": document,
                      "inputs": inputs, "contentHash": _hash(document, inputs), "reviewWarnings": warnings,
                      "provenance": _provenance(document, old["provenance"].get("forkedFrom"))}
            self._insert_private(db, record)
            return self._decorate(db, owner, record, private=True)

    def export(self, owner, pipeline_id, payload):
        if not isinstance(payload, dict) or set(payload) - {"expectedRevision"}:
            raise PipelineLibraryError()
        record = self.get(owner, pipeline_id)
        if "expectedRevision" in payload and _revision(payload["expectedRevision"]) != record["revision"]:
            raise PipelineLibraryError("pipeline_revision_conflict")
        document, _inputs_, warnings = public_document(record["document"], record["inputs"])
        return {"document": document, "reviewWarnings": warnings}

    def publish(self, owner, profile, pipeline_id, payload):
        if not isinstance(payload, dict) or set(payload) != {"expectedRevision", "collection"} or payload["collection"] not in PUBLIC_COLLECTIONS:
            raise PipelineLibraryError()
        if payload["collection"] == "candiapl" and not profile["canPublishCanDIAPL"]:
            raise PipelineLibraryError("pipeline_forbidden")
        # Build and validate the exact reviewable snapshot outside the write lock.
        old = self.get(owner, pipeline_id)
        if _revision(payload["expectedRevision"]) != old["revision"]:
            raise PipelineLibraryError("pipeline_revision_conflict")
        document, inputs, warnings = public_document(old["document"], old["inputs"])
        inputs = _inputs(document, inputs)
        self.validate_public(document)
        name = _public_safe(old["name"], set())
        description = _public_safe(old["description"], set())
        if name is _DROP:
            raise PipelineLibraryError()
        description = "" if description is _DROP else description
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            head = self._head(db, owner, pipeline_id)
            self._expect(head, old["revision"])
            revision, now = head["revision"] + 1, time.time()
            private = self._private(db, pipeline_id, head["revision"])
            private.update(revision=revision, updatedAt=now)
            self._insert_private(db, private)
            public = {"id": pipeline_id, "revision": revision, "name": name, "description": description,
                      "visibility": "public", "collection": payload["collection"],
                      "authorLabel": profile["authorLabel"], "createdAt": private["createdAt"], "updatedAt": now,
                      "document": document, "inputs": inputs, "contentHash": _hash(document, inputs),
                      "reviewWarnings": warnings, "provenance": _provenance(document, private["provenance"].get("forkedFrom"))}
            db.execute("INSERT INTO pipeline_public_revisions(id,revision,collection,updated,summary,record) VALUES(?,?,?,?,?,?)",
                       (pipeline_id, revision, public["collection"], now, _json(self._summary(public)), _json(public)))
            db.execute("UPDATE pipelines SET active_public_revision=? WHERE id=?", (revision, pipeline_id))
            result = self._decorate(db, owner, public)
            result["privateRevision"] = revision
            return result

    def unpublish(self, owner, pipeline_id, payload):
        if not isinstance(payload, dict) or set(payload) != {"expectedRevision"}:
            raise PipelineLibraryError()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            head = self._head(db, owner, pipeline_id)
            self._expect(head, payload["expectedRevision"])
            record = self._private(db, pipeline_id, head["revision"])
            record.update(revision=head["revision"] + 1, updatedAt=time.time())
            self._insert_private(db, record)
            db.execute("UPDATE pipelines SET active_public_revision=NULL WHERE id=?", (pipeline_id,))
            return self._decorate(db, owner, record, private=True)

    def delete(self, owner, pipeline_id, payload):
        if not isinstance(payload, dict) or set(payload) != {"expectedRevision"}:
            raise PipelineLibraryError()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            head = self._head(db, owner, pipeline_id)
            self._expect(head, payload["expectedRevision"])
            record = self._private(db, pipeline_id, head["revision"])
            record.update(revision=head["revision"] + 1, updatedAt=time.time(), deleted=True)
            self._insert_private(db, record)
            db.execute("UPDATE pipelines SET deleted=1,active_public_revision=NULL WHERE id=?", (pipeline_id,))
            return self._decorate(db, owner, record, private=True)

    def fork(self, owner, profile, pipeline_id, revision, payload):
        if not isinstance(payload, dict) or set(payload) - {"name", "document", "saveAttemptId"}:
            raise PipelineLibraryError()
        attempt_id = None
        if "saveAttemptId" in payload:
            attempt_id = payload["saveAttemptId"]
            try:
                parsed = uuid.UUID(attempt_id) if type(attempt_id) is str and len(attempt_id) == 36 else None
            except ValueError:
                parsed = None
            if parsed is None or parsed.version != 4 or str(parsed) != attempt_id or "document" not in payload:
                raise PipelineLibraryError()
        public = self.get_public(owner, pipeline_id, revision)
        source = {key: public[key] for key in ("id", "revision", "contentHash", "collection")}
        name = payload.get("name", public["name"])
        if "document" not in payload:
            return self.create(owner, profile, {"name": name, "description": public["description"],
                "document": public["document"], "inputs": public["inputs"]}, forked=source)
        # Validate the assembled draft and reconcile against the immutable
        # source before creating anything. A rejected draft leaves no copy.
        name, description, document, _ = self._payload(
            {"name": name, "description": public["description"], "document": payload["document"]})
        inputs, warnings = _reconcile_inputs(public, document)
        return self._create_record(owner, profile, name, description, document, inputs, forked=source, warnings=warnings, attempt_id=attempt_id)


def _lookup(value, path):
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _remove(value, path):
    if len(path) == 1:
        if isinstance(value, dict):
            value.pop(path[0], None)
        return
    child = value.get(path[0]) if isinstance(value, dict) else None
    if isinstance(child, dict):
        _remove(child, path[1:])


def _nonempty_maps(value):
    return {key: child for key, child in value.items() if child != {}}



def _validate_builtin_values(tasks, parameters):
    """Keep conditional integration requirements explicit, without unsupported anyOf."""
    for task in tasks:
        values = parameters.get(task["id"], {})
        if task["adapter"] == "candiapl.cutout.v1" and "cutout" in values:
            images = values["cutout"].get("images", [])
            if not isinstance(images, list) or not images:
                raise PipelineLibraryError("pipeline_origin_mismatch")
            for image in images:
                kind = image.get("type") if isinstance(image, dict) else None
                if kind == "hips":
                    # The TRAIL editor emits a public URL; SILKEN also accepts a
                    # catalogue identifier. Keep the exact saved binding intact.
                    reference = image.get("hips_id")
                    if not reference:
                        reference = image.get("url")
                        try:
                            parsed = urlsplit(reference) if isinstance(reference, str) and not any(ord(c) <= 32 for c in reference) else None
                            if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
                                raise ValueError("Expected a public HTTPS HiPS URL")
                        except ValueError:
                            raise PipelineLibraryError("pipeline_origin_mismatch") from None
                else:
                    reference = image.get("path") if kind == "fits" else None
                if not isinstance(reference, str) or not reference.strip():
                    raise PipelineLibraryError("pipeline_origin_mismatch")
        if task["adapter"] == "candiapl.astrophot.prepare.v1" and "calibration" in values:
            calibration = values["calibration"]
            if not isinstance(calibration, dict):
                raise PipelineLibraryError("pipeline_origin_mismatch")
            if calibration.get("mode") == "provided":
                per_image = calibration.get("per_image")
                if not isinstance(per_image, dict) or not per_image:
                    raise PipelineLibraryError("pipeline_origin_mismatch")
                for refs in per_image.values():
                    if not isinstance(refs, dict):
                        raise PipelineLibraryError("pipeline_origin_mismatch")
                    for role in ("variance", "psf", "mask"):
                        if role == "mask" and role not in refs:
                            continue
                        ref = refs.get(role)
                        if not isinstance(ref, dict) or not isinstance(ref.get("path"), str) or not ref["path"].strip():
                            raise PipelineLibraryError("pipeline_origin_mismatch")
            elif calibration.get("mode") == "estimated":
                fwhm = calibration.get("psf_fwhm_arcsec")
                if calibration.get("acknowledged") is not True or type(fwhm) not in (int, float) or not 0 < fwhm <= 3600:
                    raise PipelineLibraryError("pipeline_origin_mismatch")
            else:
                raise PipelineLibraryError("pipeline_origin_mismatch")

def verify_library_origin(library, owner, request, entries):
    """Bind an optional provenance claim to exact graph and declared data slots."""
    reference = request.get("pipelineLibrary") if isinstance(request, dict) else None
    if reference is None:
        return
    from .compiler import compile_graph
    from .workflows import enrich_registered_output_schemas, validate_value
    try:
        if not isinstance(reference, dict) or set(reference) != {"id", "revision", "contentHash", "collection"} or reference["collection"] not in ALL_COLLECTIONS:
            raise PipelineLibraryError("pipeline_origin_mismatch")
        record = (library.get(owner, reference["id"], reference["revision"]) if reference["collection"] == "private"
                  else library.get_public(owner, reference["id"], reference["revision"]))
        if record["collection"] != reference["collection"] or record["contentHash"] != reference["contentHash"]:
            raise PipelineLibraryError("pipeline_origin_mismatch")
        def graph(value):
            return compile_graph({"schemaVersion": 1, "pipeline": enrich_registered_output_schemas(value, entries)}, set(entries))["manifest"]
        if _json(graph(record["document"]["pipeline"])) != _json(graph(request.get("pipeline"))):
            raise PipelineLibraryError("pipeline_origin_mismatch")
        slices = request.get("slices")
        if not isinstance(slices, list) or not 1 <= len(slices) <= 1000:
            raise PipelineLibraryError("pipeline_origin_mismatch")
        for slice_ in slices:
            if not isinstance(slice_, dict):
                raise PipelineLibraryError("pipeline_origin_mismatch")
            actual = {"parameters": _clone(slice_.get("parameters", {})), "inputs": _clone(slice_.get("inputs", {}))}
            expected = _clone(record["document"]["configuration"])
            if any(not isinstance(actual[key], dict) for key in actual):
                raise PipelineLibraryError("pipeline_origin_mismatch")
            for descriptor in record["inputs"]:
                binding = descriptor["binding"]
                if binding["kind"] == "source":
                    path = ["parameters", binding["taskId"], "sourceId"]
                elif binding["kind"] == "external":
                    path = ["inputs", binding["taskId"], binding["input"]]
                else:
                    path = ["parameters", binding["taskId"], *binding["parameterPath"]]
                value = _lookup(actual, path)
                if value is _MISSING:
                    if descriptor["required"]:
                        raise PipelineLibraryError("pipeline_origin_mismatch")
                elif binding["kind"] == "source":
                    _opaque_source(value)
                else:
                    port = {"name": "value", "type": descriptor["type"], "cardinality": descriptor.get("cardinality", "one"),
                            "required": descriptor["required"], **{key: descriptor[key] for key in ("nestedSchema", "fileSchema", "units", "nullable") if key in descriptor}}
                    validate_value(value, port)
                _remove(actual, path)
                _remove(expected, path)
            _validate_builtin_values(record["document"]["pipeline"]["tasks"], slice_.get("parameters", {}))
            if _json({key: _nonempty_maps(value) for key, value in actual.items()}) != _json({key: _nonempty_maps(value) for key, value in expected.items()}):
                raise PipelineLibraryError("pipeline_origin_mismatch")
    except (ValidationError, KeyError, TypeError, ValueError):
        raise PipelineLibraryError("pipeline_origin_mismatch") from None
