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


def source_parameters(value: dict, output: dict) -> dict:
    if not isinstance(value, dict) or set(value) != {"sourceId"}:
        raise ValidationError("Source needs a data binding for this run; test samples are not run inputs")
    source_id = value.get("sourceId")
    if not isinstance(source_id, str) or not re.fullmatch(r"source-[a-f0-9]{24}", source_id):
        raise ValidationError("Source needs a valid owned source ID")
    return {"sourceId": source_id, "sourcePort": copy.deepcopy(variable(output, "Source output"))}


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
    validate_value(result["value"], validated["sourcePort"])
    return {"value": result["value"]}
