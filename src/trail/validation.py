"""Non-executing graph diagnostics for the editor, backed by the real compiler."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .compiler import compile_graph
from .metadata import ADAPTER_ID, ValidationError, identifier, json_data, task_manifest
from .conversions import connection_diagnostics
from .integrations.silken.astro_calibration_edge import edge_diagnostics
from .projections import destination_assembly_issues, destination_contract, paths_overlap, projection_contract
from .workflows import enrich_registered_output_schemas, validate_registered_contracts


def validate_pipeline(request: Any, entries: dict) -> dict:
    """Keep diagnostics for every edge; no draft is installed or executed here."""
    json_data(request)
    if not isinstance(request, dict) or request.get("schemaVersion") != 1 or set(request) - {"schemaVersion", "pipeline"}:
        raise ValidationError("Expected schemaVersion 1 and pipeline")
    pipeline = enrich_registered_output_schemas(request.get("pipeline"), entries)
    if not isinstance(pipeline, dict):
        raise ValidationError("pipeline must be an object")
    raw_tasks, edges = pipeline.get("tasks", []), pipeline.get("connections", [])
    if not isinstance(raw_tasks, list) or len(raw_tasks) > 16 or not isinstance(edges, list) or len(edges) > 64:
        raise ValidationError("Pipelines support at most 16 tasks and 64 connections")
    issues, warnings, tasks = [], [], {}
    results = [{"index": index, "compatible": True, "status": "compatible", "errors": [], "warnings": []} for index in range(len(edges))]

    def issue(code, message, **location):
        value = {"code": code, "message": message, **location}
        issues.append(value)
        if "connection" in location:
            edge = results[location["connection"]]
            edge["compatible"] = False
            edge["status"] = "incompatible"
            edge["errors"].append({"code": code, "message": message})

    for index, raw in enumerate(raw_tasks):
        # Draft parsing accepts a syntactically valid adapter ID; availability is
        # still reported below and the compiler always uses the installed set.
        adapter = raw.get("adapter") if isinstance(raw, dict) else None
        allowed = {adapter} if isinstance(adapter, str) and ADAPTER_ID.fullmatch(adapter) else set()
        try:
            task = task_manifest({"schemaVersion": 1, "task": raw}, allowed)
        except ValidationError as exc:
            issue("task_invalid", str(exc), taskIndex=index)
            continue
        if task["id"] in tasks:
            issue("task_duplicate", "Task IDs must be unique", task=task["id"])
            continue
        tasks[task["id"]] = task
        if task["adapter"] not in entries:
            message = ("This published tool revision is unavailable. Refresh tools and choose its current approved revision."
                       if task["adapter"].startswith("mmp.") else "Adapter is not installed on this server")
            issue("adapter_unavailable", message, task=task["id"])
    ports = {(task["id"], kind, port["name"]): port for task in tasks.values() for kind in ("inputs", "outputs") for port in task[kind]}
    producers, links = defaultdict(list), {}
    graph = {task: set() for task in tasks}
    for index, edge in enumerate(edges):
        try:
            if not isinstance(edge, dict) or (set(edge) - {"from", "to", "conversion", "allowNumericMismatch"} or not {"from", "to"} <= edge.keys()) or not isinstance(edge["from"], dict) or (set(edge["from"]) - {"task", "output", "path", "projection"} or not {"task", "output"} <= edge["from"].keys()) or not isinstance(edge["to"], dict) or set(edge["to"]) - {"task", "input", "path"} or not {"task", "input"} <= edge["to"].keys():
                raise ValidationError("Each connection must name one source output and destination input")
            source = (identifier(edge["from"]["task"], "Source task"), identifier(edge["from"]["output"], "Source output"))
            target = (identifier(edge["to"]["task"], "Destination task"), identifier(edge["to"]["input"], "Destination input"))
            output, input_ = ports.get((source[0], "outputs", source[1])), ports.get((target[0], "inputs", target[1]))
            if output is None or input_ is None:
                raise ValidationError("Connection references a missing task or port")
            _path, selected = projection_contract(output, edge["from"])
            target_path, target_port = destination_contract(input_, edge["to"])
            if target_path and edge.get("allowNumericMismatch"):
                raise ValidationError("Nested destination fields need a compatible value or an explicit converter")
        except ValidationError as exc:
            issue("connection_invalid", str(exc), connection=index)
            continue
        diagnostics = edge_diagnostics(edge, tasks[source[0]]["adapter"], tasks[target[0]]["adapter"], selected, target_port)
        if diagnostics is None:
            diagnostics = connection_diagnostics(selected, target_port, edge)
        results[index].update({key: value for key, value in diagnostics.items() if key != "errors"})
        for error in diagnostics["errors"]:
            issue(error["code"], error["message"], connection=index)
        results[index]["status"] = diagnostics["status"]
        warnings.extend({**warning, "connection": index} for warning in diagnostics["warnings"])
        producers[target].append((index, target_path))
        links[index] = (source[0], target[0])
        graph[source[0]].add(target[0])
    for bound in producers.values():
        for index, path in bound:
            overlaps = [other for other_index, other in bound if other_index != index and paths_overlap(path, other)]
            if overlaps:
                message = "An input can receive only one connection" if not path and any(not other for other in overlaps) else "Destination bindings overlap; choose disjoint fields"
                issue("input_multiply_bound", message, connection=index)

    def reaches(start, target):
        pending, seen = [start], set()
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current not in seen:
                seen.add(current)
                pending.extend(graph[current])
        return False

    for index, (source, target) in links.items():
        if reaches(target, source):
            issue("cycle", "Pipeline connections must not contain cycles", connection=index)
    compiled = None
    try:
        compiled = compile_graph({**request, "pipeline": pipeline}, set(entries))
    except ValidationError as exc:
        if not any(item["message"] == str(exc) for item in issues):
            issue("pipeline_invalid", str(exc))
    runnable = compiled is not None
    if compiled is not None:
        assembly_issues = destination_assembly_issues(compiled["manifest"])
        issues.extend(assembly_issues)
        runnable = not assembly_issues
        try:
            validate_registered_contracts(compiled["manifest"], entries)
        except ValidationError as exc:
            runnable = False
            issue("installed_contract_mismatch", str(exc))
    return {"schemaVersion": 1, "valid": compiled is not None, "runnable": runnable, "connections": results, "errors": issues, "warnings": warnings}
