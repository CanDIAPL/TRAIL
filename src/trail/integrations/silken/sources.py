"""Resolve a source through the existing owner-authenticated SILKEN bridge.

Only an opaque source ID is stored in run parameters. Paths, remote credentials
and downloads are handled by the source service, never by generated user code.
"""
from __future__ import annotations

import copy
import os
import re
import urllib.parse

from ...metadata import ValidationError, variable
from ...security import upstream_json
from ...workflows import validate_value
from ...scientific_contracts import canonical_unit


def source_parameters(value: dict, output: dict) -> dict:
    if not isinstance(value, dict) or set(value) != {"sourceId"}:
        raise ValidationError("Source needs a data binding for this run; test samples are not run inputs")
    source_id = value.get("sourceId")
    if not isinstance(source_id, str) or not re.fullmatch(r"source-[a-f0-9]{24}", source_id):
        raise ValidationError("Source needs a valid owned source ID")
    return {"sourceId": source_id, "sourcePort": copy.deepcopy(variable(output, "Source output"))}


def orchard_sky_source_columns(graph: dict, parameters: dict) -> dict[str, list[str]]:
    """Select only direct, untransformed owner table dependencies of Orchard v2."""
    adapters = {task["id"]: task["adapter"] for task in graph["tasks"]}
    required = {}
    for edge in graph["connections"]:
        origin, target = edge["from"], edge["to"]
        source_id, target_id = origin["task"], target["task"]
        if (adapters[source_id] != "candiapl.source.v1" or adapters[target_id] != "candiapl.cutout.v2"
                or target["input"] != "targetTable" or origin.get("path") or target.get("path")
                or edge.get("conversion")):
            continue
        columns = parameters[target_id].get("targetColumns", {})
        if not all(isinstance(columns.get(axis), str) and columns[axis] for axis in ("ra", "dec")):
            raise ValidationError("Choose exact RA and Dec columns for Orchard.")
        required.setdefault(source_id, set()).update((columns["ra"], columns["dec"]))
    return {source: sorted(columns) for source, columns in required.items()}


def _verify_orchard_sky_resolution(result, source_id, columns):
    source = result.get("source") or {}
    inspection = result.get("inspection") or {}
    digest, fingerprint = source.get("contentSHA256"), source.get("fingerprint")
    if (source.get("id") != source_id or source.get("snapshot") is not True
            or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not isinstance(fingerprint, dict) or not fingerprint
            or inspection.get("fingerprint") != fingerprint or inspection.get("format") != "table"):
        raise ValidationError("Orchard needs the matching owned table snapshot. Select the table again.")
    observed = inspection.get("columns")
    if not isinstance(observed, list):
        observed = []
    for column in columns:
        evidence = [item for item in observed if isinstance(item, dict) and item.get("name") == column]
        if (len(evidence) != 1 or evidence[0].get("unitStatus") not in {"declared", "asserted"}
                or canonical_unit(evidence[0].get("units")) != "deg"):
            raise ValidationError("Orchard needs both selected sky columns in verified degrees. Confirm known units or choose converted data.")


def run_source(parameters: dict) -> dict:
    source_id, port = parameters.get("sourceId"), parameters.get("sourcePort")
    if not isinstance(port, dict):
        raise ValidationError("Source output contract was not supplied by the server")
    validated = source_parameters({"sourceId": source_id}, port)
    token = os.environ.get("TRAIL_CALLBACK_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("SILKEN source service is not configured")
    identity = parameters["identity"]
    result = upstream_json(os.environ.get("TRAIL_CALLBACK_URL", ""),
        "/api/trail/service/sources/" + urllib.parse.quote(source_id, safe="") + "/resolve",
        token=token, owner_headers={"x-candiapl-subject": identity["subject"], "x-candiapl-issuer": identity["issuer"]},
        body={"expectedPort": validated["sourcePort"]}, method="POST")
    if "value" not in result or result.get("compatibility", {}).get("status") != "compatible":
        raise ValidationError("Source inspection did not produce a validated value")
    if parameters.get("_orchardSkyColumns"):
        _verify_orchard_sky_resolution(result, source_id, parameters["_orchardSkyColumns"])
    validate_value(result["value"], validated["sourcePort"])
    return {"value": result["value"]}
