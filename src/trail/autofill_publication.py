"""Validated publication metadata alongside the unchanged port suggestion contract.

The model supplies claims and source citations. It cannot select credentials,
execute code, grant roles, alter publication state, or invent an asset URL.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import re
import urllib.parse

from .metadata import ValidationError, json_data
from .autofill_diagnostics import SuggestionValidationError
from .autofill_interface import publication_projection_context

from .autofill_identity import refine_full_name

PUBLICATION_PROMPT_VERSION = "trail-publication-autofill-verified-fits-v6"
CATALOGUE_KEYS = {
    "icons", "banners", "categories", "languages", "licenses", "publicationKinds",
    "packageEcosystems", "accessOptions", "runtimeModes", "maturity",
    "deploymentTargets", "workflowSlugs",
}
TEXT_FIELDS = {
    "name": 80, "fullName": 160, "shortName": 32, "summary": 240,
    "description": 4000, "version": 40, "notes": 2000,
}
CHOICE_FIELDS = {
    "license": "licenses", "language": "languages", "category": "categories",
    "status": None, "maturity": "maturity", "logoIcon": "icons", "bannerId": "banners",
}
URL_FIELDS = {"websiteUrl", "documentationUrl"}
LIST_FIELDS = {
    "accessRequirements": (16, "accessOptions"), "deploymentTargets": (12, "deploymentTargets"),
    "workflowSlugs": (5, "workflowSlugs"), "tags": (24, None), "useCases": (24, None),
}
ALLOWED_FIELDS = set(TEXT_FIELDS) | set(CHOICE_FIELDS) | URL_FIELDS | set(LIST_FIELDS) | {"headless", "runtime", "packages", "links", "distributions", "authors", "affiliations"}
CORE_FIELDS = ("name", "fullName", "shortName", "summary", "description", "headless", "license", "language",
               "category", "version", "documentationUrl", "runtime", "inputs", "outputs")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _text(value, maximum, *, required=True):
    if not isinstance(value, str) or len(value.strip()) > maximum or CONTROL.search(value):
        raise ValidationError("Publication suggestion text is invalid")
    value = value.strip()
    if required and not value:
        raise ValidationError("Publication suggestion text is empty")
    return value


def public_url(value):
    value = _text(value, 2048)
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in (None, 443) or "." not in parsed.hostname
            or "\\" in value or re.search(r"[\x00-\x20\x7f]", value)):
        raise ValidationError("Publication suggestion URL is not public HTTPS")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
        raise ValidationError("Publication suggestion URL is not public HTTPS")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global or address.is_multicast:
            raise ValidationError("Publication suggestion URL is not public HTTPS")
    return value


def publication_configuration(request):
    if not isinstance(request, dict):
        raise ValidationError("Autofill request must be an object")
    if request.get("mode", "ports") == "ports" and "catalogue" not in request:
        return None
    if request.get("mode") != "publication" or not isinstance(request.get("catalogue"), dict):
        raise ValidationError("Publication Auto-fill requires its bounded catalogue choices")
    catalogue = request["catalogue"]
    json_data(catalogue, max_bytes=24576)
    if set(catalogue) != CATALOGUE_KEYS:
        raise ValidationError("Publication catalogue choices have an unsupported shape")
    result = {}
    for key in sorted(CATALOGUE_KEYS):
        values = catalogue[key]
        if not isinstance(values, list) or not 1 <= len(values) <= 128:
            raise ValidationError("Publication catalogue choices are outside their bounds")
        if key in {"icons", "banners"}:
            identifier = "key" if key == "icons" else "id"
            normalized = []
            for item in values:
                if not isinstance(item, dict) or set(item) != {identifier, "label"}:
                    raise ValidationError("Publication artwork choices have an unsupported shape")
                name = _text(item[identifier], 80)
                if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", name):
                    raise ValidationError("Publication artwork identifier is invalid")
                normalized.append({identifier: name, "label": _text(item["label"], 120)})
            if len({item[identifier] for item in normalized}) != len(normalized):
                raise ValidationError("Publication artwork choices must be distinct")
            result[key] = normalized
        else:
            normalized = [_text(item, 120) for item in values]
            if len(set(normalized)) != len(normalized):
                raise ValidationError("Publication catalogue choices must be distinct")
            result[key] = normalized
    return result


def publication_identity(catalogue):
    return hashlib.sha256(json.dumps(catalogue, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def publication_context(catalogue):
    return {
        "fields": sorted(ALLOWED_FIELDS),
        "textLimits": TEXT_FIELDS,
        "limits": {"responseBytes": 131072, "portsPerDirection": 32, "portEvidence": 64,
                   "publicationEvidence": 96, "citationsPerClaim": 8, "warnings": 16, "warningCharacters": 512},
        "listLimits": {key: maximum for key, (maximum, _) in LIST_FIELDS.items()},
        "collectionLimits": {"packages": 40, "links": 12, "distributions": 18, "authors": 20, "affiliations": 12},
        "projection": publication_projection_context(),
        "headless": {
            "type": "boolean", "evidenceRequired": True,
            "meaning": "Supports documented noninteractive execution with scientific data inputs and outputs.",
            "notImplied": ["A ready container", "Publication approval", "Execution permissions", "An installed adapter"],
            "unestablished": "Omit headless and list it in missingFields; do not guess true or false.",
        },
        "numericUnits": {
            "requiredForHeadlessPublication": True, "dimensionless": "1",
            "inheritance": "Only homogeneous array items may inherit declared array/port units; never object properties.",
            "unknown": "Leave units omitted and explain the review gap. Do not invent dimensionless or a physical unit.",
            "coverage": "Every declared numeric scalar, array item, nested property and numeric binary payload.",
        },
        "fileSchema": {
            "separateFromNestedSchema": True, "schemaVersion": 1,
            "nestedLocations": ["fileSchema", "x-trail.fileSchema"],
            "duplicateDeclarations": "Two declarations on the same node must be equal.",
            "limits": {"bytes": 32768, "members": 64, "axes": 32},
            "dtype": ["bool", "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64",
                      "float16", "float32", "float64", "complex64", "complex128", "string"],
            "data": {"required": ["dtype", "shape"], "optional": ["units"],
                     "shapeAxis": "A nonnegative integer, null for unknown extent, or an object with minimum/maximum nonnegative integer bounds."},
            "fits": {
                "required": ["schemaVersion", "format", "hdus"], "format": "fits",
                "hdu": {"required": ["selector", "kind", "required"],
                        "optional": ["data", "header", "columns"],
                        "selector": "Exactly name plus optional positive extver, or nonnegative index; unique, names case-insensitive.",
                        "kind": ["image", "table", "header"],
                        "rules": "image requires data; table requires columns; header has no payload. required is boolean.",
                        "headerAndColumns": "JSON Schema objects preserving documented properties, required members, constants and enums."},
            },
            "hdf5": {
                "required": ["schemaVersion", "format", "datasets"], "optional": ["groups"], "format": "hdf5",
                "dataset": {"required": ["path", "required", "data"], "optional": ["attributes"]},
                "group": {"required": ["path", "required"], "optional": ["attributes"]},
                "paths": "Unique absolute internal group/dataset paths; not filesystem or network paths.",
                "attributes": "JSON Schema objects preserving documented required members, constants and enums.",
            },
            "sourceSupport": "Only declare inspected-source-supported file structure, dtype, shape, header/dataset requirements and units. Missing structure stays missing for review.",
        },
        "catalogue": catalogue,
        "unsupportedFieldsMustBeOmitted": True,
        "executionAndPermissionsExcluded": True,
        "metadataEvidenceRequired": True,
        "claimFormat": {
            "type": "object", "additionalProperties": False,
            "required": ["value", "evidence"],
            "properties": {
                "value": {"description": "The actual typed field value, using its catalogue choices and bounds."},
                "evidence": {"type": "array", "maxItems": 8, "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["path", "lineStart", "lineEnd", "confidence"],
                    "properties": {"path": {"type": "string"}, "lineStart": {"type": "integer", "minimum": 1},
                                   "lineEnd": {"type": "integer", "minimum": 1},
                                   "confidence": {"enum": ["high", "medium", "low"]}},
                }},
            },
        },
        "factualClaimEvidenceMinimum": 1,
        "aestheticFieldsWithoutEvidence": ["logoIcon", "bannerId"],
        "creditLimits": {"authors": 20, "affiliations": 12, "nameCharacters": 160},
        "dataInterfaceKinds": ["direct", "json-configuration", "unknown"],
        "logoSelection": "Select an inspected brandingCandidates id; never invent or supply an image URL.",
    }


def _choice(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValidationError("Publication suggestion choice is not permitted")
    return value


def _number(value, maximum, minimum=0):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValidationError("Publication suggestion resource is outside its bounds")
    return value


def _list(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValidationError("Publication suggestion list is outside its bounds")
    return value


def _metadata_value(key, value, catalogue):
    if key == "headless":
        if type(value) is not bool:
            raise ValidationError("Headless capability must be an evidence-backed boolean")
        return value
    if key in TEXT_FIELDS:
        return _text(value, TEXT_FIELDS[key])
    if key in URL_FIELDS:
        return public_url(value)
    if key in CHOICE_FIELDS:
        collection = CHOICE_FIELDS[key]
        choices = ["available", "private-beta", "coming-soon", "docs-only"] if collection is None else catalogue[collection]
        if collection in {"icons", "banners"}:
            choices = [item["key" if collection == "icons" else "id"] for item in choices]
        return _choice(value, choices)
    if key in LIST_FIELDS:
        maximum, collection = LIST_FIELDS[key]
        rows = _list(value, maximum)
        output = [_choice(item, catalogue[collection]) if collection else _text(item, 40 if key == "tags" else 240) for item in rows]
        return list(dict.fromkeys(output))
    if key == "runtime":
        if not isinstance(value, dict) or "mode" not in value or set(value) - {"mode", "cpus", "gpus", "minimumMemoryMiB", "duration"}:
            raise ValidationError("Publication runtime shape is invalid")
        result = {"mode": _choice(value["mode"], catalogue["runtimeModes"])}
        for name, maximum, minimum in (("cpus", 1024, .1), ("gpus", 128, 0), ("minimumMemoryMiB", 1048576, 0)):
            if name in value:
                result[name] = _number(value[name], maximum, minimum)
        if "duration" in value:
            row = value["duration"]
            if not isinstance(row, dict) or set(row) - {"quantity", "unit", "basis"} or not {"unit", "basis"} <= set(row):
                raise ValidationError("Publication duration shape is invalid")
            result["duration"] = {"unit": _choice(row["unit"], ["seconds", "minutes", "hours", "days"]),
                                  "basis": _choice(row["basis"], ["per-task", "per-input", "total", "unknown", "not-applicable"])}
            if "quantity" in row:
                result["duration"]["quantity"] = _number(row["quantity"], 1000000)
        return result
    if key in {"authors", "affiliations"}:
        result = []
        for row in _list(value, 20 if key == "authors" else 12):
            allowed = {"name", "url", "affiliations"} if key == "authors" else {"name", "url"}
            if not isinstance(row, dict) or "name" not in row or set(row) - allowed:
                raise ValidationError("Documented credit shape is invalid")
            item = {"name": _text(row["name"], 160)}
            if "url" in row:
                item["url"] = public_url(row["url"])
            if "affiliations" in row:
                item["affiliations"] = [_text(name, 160) for name in _list(row["affiliations"], 12)]
            result.append(item)
        return result
    if key == "packages":
        result = []
        for row in _list(value, 40):
            if not isinstance(row, dict) or set(row) - {"ecosystem", "name", "version"}:
                raise ValidationError("Publication package shape is invalid")
            item = {"ecosystem": _choice(row.get("ecosystem"), catalogue["packageEcosystems"]), "name": _text(row.get("name"), 120)}
            if row.get("version"):
                item["version"] = _text(row["version"], 80)
            result.append(item)
        return result
    if key == "links":
        result = []
        for row in _list(value, 12):
            if not isinstance(row, dict) or set(row) != {"label", "url", "kind"}:
                raise ValidationError("Publication link shape is invalid")
            result.append({"label": _text(row["label"], 60), "url": public_url(row["url"]),
                           "kind": _choice(row["kind"], ["docs", "repo", "package", "image", "external"])})
        return result
    if key == "distributions":
        result = []
        for row in _list(value, 18):
            if not isinstance(row, dict) or set(row) - {"type", "url", "primary", "label"} or type(row.get("primary")) is not bool:
                raise ValidationError("Publication distribution shape is invalid")
            item = {"type": _choice(row.get("type"), catalogue["publicationKinds"]), "url": public_url(row.get("url")), "primary": row["primary"]}
            if row.get("label"):
                item["label"] = _text(row["label"], 60)
            result.append(item)
        if result and sum(item["primary"] for item in result) != 1:
            raise ValidationError("Publication distributions need one primary choice")
        return result
    raise ValidationError("Publication field is not supported")


def validate_publication(value, source, catalogue):
    """Validate each claim together with its own inspected-source citations.

    A missing/misbound citation is a malformed inference, not successful empty
    metadata. Unsupported field values remain explicit partial suggestions.
    """
    if not isinstance(value, dict) or not isinstance(value.get("publication"), dict):
        raise SuggestionValidationError("publication_response_shape", "publication", "Publication Auto-fill requires cited claim objects")
    if set(value["publication"]) - ALLOWED_FIELDS:
        raise SuggestionValidationError("publication_field", "publication", "Publication Auto-fill returned forbidden metadata fields")
    inspected = {item["path"]: item for item in source["files"]}
    publication, evidence, warnings = {}, [], []
    for key, claim in value["publication"].items():
        if not isinstance(claim, dict) or set(claim) != {"value", "evidence"}:
            raise SuggestionValidationError("publication_claim_shape", "publication." + key, "Publication claims require their value and evidence together")
        item, citations = claim["value"], claim["evidence"]
        if not isinstance(citations, list) or len(citations) > 8:
            raise SuggestionValidationError("publication_evidence_collection", "publication." + key + ".evidence", "Publication claim evidence exceeds its bounds")
        empty = item is None or item == "" or item == []
        if not empty and key not in {"logoIcon", "bannerId"} and not citations:
            raise SuggestionValidationError("publication_evidence_required", "publication." + key + ".evidence", "Factual publication claims require inspected-source evidence")
        checked = []
        for index, row in enumerate(citations):
            if (not isinstance(row, dict) or set(row) != {"path", "lineStart", "lineEnd", "confidence"}
                    or not isinstance(row.get("path"), str) or row["path"] not in inspected
                    or type(row.get("lineStart")) is not int or type(row.get("lineEnd")) is not int
                    or not 1 <= row["lineStart"] <= row["lineEnd"] <= inspected[row["path"]]["content"].count("\n") + 1
                    or not isinstance(row.get("confidence"), str) or row["confidence"] not in {"high", "medium", "low"}):
                raise SuggestionValidationError("publication_evidence_reference", f"publication.{key}.evidence[{index}]", "Publication evidence must cite inspected source and actual line ranges")
            citation = {"field": key, **copy.deepcopy(row)}
            if inspected[row["path"]].get("sourceUrl"):
                citation["source"] = inspected[row["path"]]["sourceUrl"]
            checked.append(citation)
        if empty:
            continue
        try:
            publication[key] = _metadata_value(key, item, catalogue)
        except (ValidationError, ValueError, TypeError, KeyError):
            warnings.append("Review " + key + ": the suggestion did not satisfy the publication field limits and was left empty.")
        else:
            evidence.extend(checked)
        if len(evidence) > 96:
            raise SuggestionValidationError("publication_evidence_collection", "publication", "Publication evidence exceeds its supported bounds")
    refine_full_name(publication, evidence, source["files"])
    missing = value.get("missingFields", [])
    if (not isinstance(missing, list) or len(missing) > 40
            or any(not isinstance(item, str) or item not in ALLOWED_FIELDS | {"inputs", "outputs", "logoUrl"} for item in missing)):
        raise SuggestionValidationError("publication_missing_fields", "missingFields", "Publication review fields are invalid")
    missing = list(dict.fromkeys([*missing, *(field for field in CORE_FIELDS if field not in publication and field not in {"inputs", "outputs"})]))
    missing = [field for field in missing if field not in publication]
    selected = value.get("logoCandidate")
    candidates = source.get("_brandingCandidates", [])
    if selected is not None and (not isinstance(selected, str) or not any(item["id"] == selected for item in candidates)):
        raise SuggestionValidationError("publication_logo_candidate", "logoCandidate", "A logo must be selected from inspected source candidates")
    logo = next((copy.deepcopy(item) for item in candidates if item["id"] == selected), None)
    if logo is None and len(candidates) == 1:
        logo = copy.deepcopy(candidates[0])
    return publication, evidence, warnings, missing, logo


def publication_cacheable(publication):
    """Do not durably reuse an inference that recovered no useful identity/text."""
    return bool(publication.get("name") and (publication.get("summary") or publication.get("description")))
