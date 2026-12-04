"""Server-managed adapter catalog. Browser metadata cannot register executable code."""

from __future__ import annotations

import importlib
import importlib.metadata
import inspect
from dataclasses import dataclass
from typing import Any, Callable

from .metadata import ValidationError, identifier


@dataclass(frozen=True)
class Adapter:
    id: str
    callable: Callable[..., dict]
    description: str
    inputs: tuple[dict, ...]
    outputs: tuple[dict, ...]


def port(name: str, *, dataset: str | None = None, description: str = "", dtype: str = "object") -> dict:
    return {"name": name, "dataset": dataset or name, "type": dtype, "required": True, "cardinality": "one", "description": description}


def approved_callable(function: Callable[..., dict], declared_inputs: list[str]) -> None:
    """Check a trusted installed callable against developer-declared I/O.

    This accepts an already imported function from deployment code, never a module
    path from a request. An administrator adds an adapter by deploying a reviewed
    package and calling this function from their server-side registry extension.
    """
    signature = inspect.signature(function)
    names = set(signature.parameters)
    expected = {"parameters", *declared_inputs}
    if names != expected or any(p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL, p.POSITIONAL_ONLY) for p in signature.parameters.values()):
        raise ValidationError("Installed adapter signature does not match declared inputs")
    for name in declared_inputs:
        identifier(name, "adapter input")


def catalog() -> dict[str, Adapter]:
    from .adapters import run_astrophot, run_cutout
    adapters = {
        "candiapl.cutout.v1": Adapter("candiapl.cutout.v1", run_cutout, "Existing CanDIAPL cutout runner; one coordinate per quantum.", (), (port("cube", dataset="cutout_cube", description="Completed cutout artifact manifest for this sky slice."),)),
        "astrophot.joint.v1": Adapter("astrophot.joint.v1", run_astrophot, "Connor's pinned AstroPhot-tool joint image fitter.", (port("cube", dataset="cutout_cube", description="The matching cutout quantum's completed artifacts."),), (port("fit", dataset="astrophot_fit", description="Fitted parameters and WCS model/residual images."),)),
    }
    # Only installed, administrator-reviewed packages can extend executable code.
    # A browser declaration cannot install a package or select an import path.
    for entry_point in importlib.metadata.entry_points(group="candiapl.pipetask.adapters"):
        extension = entry_point.load()()
        for adapter in extension:
            if not isinstance(adapter, Adapter) or adapter.id in adapters:
                raise RuntimeError("Installed adapter extension has an invalid or duplicate ID")
            approved_callable(adapter.callable, [item["name"] for item in adapter.inputs])
            adapters[adapter.id] = adapter
    return adapters


def public_catalog() -> list[dict]:
    return [{"id": a.id, "description": a.description, "inputs": list(a.inputs), "outputs": list(a.outputs)} for a in catalog().values()]
