"""Deployment-approved callables and optional integrations, independent of tools."""

from __future__ import annotations

import importlib.metadata
import inspect
import os
from dataclasses import dataclass
from typing import Any, Callable

from .metadata import ADAPTER_ID, IDENTIFIER, ValidationError, identifier, task_manifest


@dataclass(frozen=True)
class Adapter:
    id: str
    callable: Callable[..., dict]
    description: str
    inputs: tuple[dict, ...]
    outputs: tuple[dict, ...]
    cancel: Callable[..., str] | None = None
    allow_omitted_output_schema: frozenset[str] = frozenset()
    hidden: bool = False
    label: str | None = None
    publication_id: str | None = None
    revision_id: str | None = None
    contract_hash: str | None = None
    # Installed source providers may validate an owner-bound file against the
    # graph's explicit output contract. Browser requests cannot grant this.
    configurable_outputs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Preset:
    id: str
    prepare: Callable[[Any, dict[str, Adapter]], dict]


@dataclass(frozen=True)
class Integration:
    id: str
    adapters: tuple[Adapter, ...] = ()
    presets: tuple[Preset, ...] = ()
    ready: Callable[[], bool] | None = None
    health_aliases: tuple[str, ...] = ()
    file_converter: Callable[..., Any] | None = None


def port(name: str, *, dataset: str | None = None, description: str = "", dtype: str = "object") -> dict:
    return {"name": name, "dataset": dataset or name, "type": dtype, "required": True, "cardinality": "one", "description": description}


def _signature(function: Callable, expected: set[str], label: str) -> None:
    if not callable(function):
        raise ValidationError(f"Installed {label} must be callable")
    signature = inspect.signature(function)
    if set(signature.parameters) != expected or any(p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL, p.POSITIONAL_ONLY) for p in signature.parameters.values()):
        raise ValidationError(f"Installed {label} signature does not match its contract")


def approved_callable(function: Callable[..., dict], declared_inputs: list[str]) -> None:
    """Validate a trusted installed function; requests never supply import paths."""
    _signature(function, {"parameters", *declared_inputs}, "adapter")
    for name in declared_inputs:
        identifier(name, "adapter input")


def enabled_integrations() -> tuple[Integration, ...]:
    """Load only installed providers explicitly selected by deployment settings."""
    names = [name.strip() for name in os.environ.get("TRAIL_INTEGRATIONS", "").split(",") if name.strip()]
    if len(names) > 16 or len(set(names)) != len(names) or any(not ADAPTER_ID.fullmatch(name) for name in names):
        raise RuntimeError("TRAIL_INTEGRATIONS must contain unique installed integration IDs")
    if not names:
        return ()
    providers = importlib.metadata.entry_points(group="candiapl.trail.integrations")
    result, aliases = [], {"status", "version", "build_commit", "executor", "pipetaskAvailable", "integrations"}
    for name in names:
        matches = [entry for entry in providers if entry.name == name]
        if len(matches) != 1:
            raise RuntimeError("An enabled integration must have exactly one installed provider")
        integration = matches[0].load()()
        if not isinstance(integration, Integration) or integration.id != name:
            raise RuntimeError("Installed integration returned a mismatched registration")
        if integration.ready is not None:
            _signature(integration.ready, set(), "integration readiness")
        if integration.file_converter is not None:
            _signature(integration.file_converter, {"parameters", "value", "source", "target", "descriptor"}, "file conversion provider")
        for alias in integration.health_aliases:
            if not isinstance(alias, str) or not IDENTIFIER.fullmatch(alias) or alias in aliases:
                raise RuntimeError("Installed integration has an invalid or duplicate health field")
            aliases.add(alias)
        result.append(integration)
    return tuple(result)


def _add_adapter(adapters: dict[str, Adapter], adapter: Adapter) -> None:
    if not isinstance(adapter, Adapter) or not isinstance(adapter.id, str) or not ADAPTER_ID.fullmatch(adapter.id) or adapter.id in adapters:
        raise RuntimeError("Installed adapter extension has an invalid or duplicate ID")
    task_manifest({"schemaVersion": 1, "task": {"id": "registration", "adapter": adapter.id, "description": adapter.description, "inputs": list(adapter.inputs), "outputs": list(adapter.outputs)}}, {adapter.id})
    approved_callable(adapter.callable, [item["name"] for item in adapter.inputs])
    schema_ports = {item["name"] for item in adapter.outputs if "nestedSchema" in item}
    if type(adapter.allow_omitted_output_schema) is not frozenset or not adapter.allow_omitted_output_schema <= schema_ports:
        raise RuntimeError("Legacy output-schema compatibility must name installed schema-bearing outputs")
    if type(adapter.configurable_outputs) is not frozenset or not adapter.configurable_outputs <= {item["name"] for item in adapter.outputs}:
        raise RuntimeError("Configurable output contracts must name installed outputs")
    if adapter.cancel is not None:
        _signature(adapter.cancel, {"state", "identity"}, "adapter cancellation")
    adapters[adapter.id] = adapter


def catalog(*, refresh_published: bool = False) -> dict[str, Adapter]:
    if refresh_published and "published" in {name.strip() for name in os.environ.get("TRAIL_INTEGRATIONS", "").split(",")}:
        from .integrations.published import refresh_registry
        refresh_registry()
    adapters: dict[str, Adapter] = {}
    for integration in enabled_integrations():
        for adapter in integration.adapters:
            _add_adapter(adapters, adapter)
    # Installing an extension is a deployment action, never a browser API.
    for entry_point in importlib.metadata.entry_points(group="candiapl.trail.adapters"):
        for adapter in entry_point.load()():
            _add_adapter(adapters, adapter)
    return adapters


def preset_catalog() -> dict[str, Preset]:
    presets: dict[str, Preset] = {}
    for integration in enabled_integrations():
        for preset in integration.presets:
            if not isinstance(preset, Preset) or not isinstance(preset.id, str) or not ADAPTER_ID.fullmatch(preset.id) or preset.id in presets:
                raise RuntimeError("Installed integration has an invalid or duplicate preset")
            _signature(preset.prepare, {"request", "entries"}, "preset")
            presets[preset.id] = preset
    return presets


def integration_health() -> dict:
    """Report optional provider readiness without making it core availability."""
    result: dict = {"integrations": {}}
    for integration in enabled_integrations():
        try:
            ready = integration.ready() if integration.ready else True
            ready = ready if type(ready) is bool else False
        except Exception:
            ready = False
        result["integrations"][integration.id] = {"ready": ready}
        for alias in integration.health_aliases:
            result[alias] = ready
    return result


def public_catalog() -> list[dict]:
    return [{"id": a.id, "description": a.description, "inputs": list(a.inputs), "outputs": list(a.outputs),
             **({"label": a.label} if a.label else {}),
             **({"configurableOutputs": sorted(a.configurable_outputs)} if a.configurable_outputs else {}),
             **({"publicationId": a.publication_id, "revisionId": a.revision_id, "contractHash": a.contract_hash} if a.publication_id else {})}
            for a in catalog().values() if not a.hidden]
