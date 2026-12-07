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

PUBLICATION_PROMPT_VERSION = "trail-publication-autofill-source-docs-v1"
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
ALLOWED_FIELDS = set(TEXT_FIELDS) | set(CHOICE_FIELDS) | URL_FIELDS | set(LIST_FIELDS) | {"runtime", "packages", "links", "distributions"}
CORE_FIELDS = ("name", "fullName", "shortName", "summary", "description", "license", "language",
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
        "catalogue": catalogue,
        "unsupportedFieldsMustBeOmitted": True,
        "executionAndPermissionsExcluded": True,
        "metadataEvidenceRequired": True,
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
    """Omit unsupported metadata claims without damaging independently valid ports."""
    if not isinstance(value, dict) or not isinstance(value.get("publication"), dict):
        raise ValidationError("Publication Auto-fill requires a metadata object")
    if set(value["publication"]) - ALLOWED_FIELDS:
        raise ValidationError("Publication Auto-fill returned forbidden metadata fields")
    citations = value.get("publicationEvidence")
    if not isinstance(citations, list) or len(citations) > 96:
        raise ValidationError("Publication evidence exceeds its supported bounds")
    inspected = {item["path"]: item for item in source["files"]}
    evidence = []
    for row in citations:
        if (not isinstance(row, dict) or set(row) != {"field", "path", "lineStart", "lineEnd", "confidence"}
                or not isinstance(row.get("field"), str) or row["field"] not in ALLOWED_FIELDS or not isinstance(row.get("path"), str)
                or row["path"] not in inspected or type(row.get("lineStart")) is not int or type(row.get("lineEnd")) is not int
                or not 1 <= row["lineStart"] <= row["lineEnd"] <= inspected[row["path"]]["content"].count("\n") + 1
                or not isinstance(row.get("confidence"), str) or row["confidence"] not in {"high", "medium", "low"}):
            raise ValidationError("Publication evidence must cite inspected source and actual line ranges")
        item = copy.deepcopy(row)
        if inspected[row["path"]].get("sourceUrl"):
            item["source"] = inspected[row["path"]]["sourceUrl"]
        evidence.append(item)
    cited = {item["field"] for item in evidence}
    publication, warnings = {}, []
    for key, item in value["publication"].items():
        if item is None or item == "" or item == []:
            continue
        # Artwork choices are aesthetic selections from the portal-owned catalogue.
        if key not in {"logoIcon", "bannerId"} and key not in cited:
            warnings.append("Review " + key + ": no inspected source citation supported this field, so it was left empty.")
            continue
        try:
            publication[key] = _metadata_value(key, item, catalogue)
        except (ValidationError, ValueError, TypeError, KeyError):
            warnings.append("Review " + key + ": the suggestion did not satisfy the publication field limits and was left empty.")
    missing = value.get("missingFields", [])
    if (not isinstance(missing, list) or len(missing) > 40
            or any(not isinstance(item, str) or item not in ALLOWED_FIELDS | {"inputs", "outputs", "logoUrl"} for item in missing)):
        raise ValidationError("Publication review fields are invalid")
    missing = list(dict.fromkeys([*missing, *(field for field in CORE_FIELDS if field not in publication and field not in {"inputs", "outputs"})]))
    missing = [field for field in missing if field not in publication]
    selected = value.get("logoCandidate")
    candidates = source.get("_brandingCandidates", [])
    if selected is not None and (not isinstance(selected, str) or not any(item["id"] == selected for item in candidates)):
        raise ValidationError("A logo must be selected from inspected source candidates")
    logo = next((copy.deepcopy(item) for item in candidates if item["id"] == selected), None)
    if logo is None and len(candidates) == 1:
        logo = copy.deepcopy(candidates[0])
    return publication, [item for item in evidence if item["field"] in publication], warnings, missing, logo
