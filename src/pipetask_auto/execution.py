"""Generic orchestration/execution boundary, independent of any science survey."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Protocol


@dataclass(frozen=True)
class ExecutionRequest:
    attempt_dir: Path
    slice_dir: Path
    graph: dict[str, Any]
    parameters: dict[str, Any]
    external_inputs: dict[str, dict[str, Any]]
    approved_adapters: set[str]
    timeout_seconds: int = 172800


@dataclass(frozen=True)
class ExecutionResult:
    returncode: int
    backend: str
    source_sha256: str
    outputs: dict[str, Any]


class PipelineExecutor(Protocol):
    """Execute a declared tool graph; implementations own engine-specific state."""

    id: str

    def execute(self, request: ExecutionRequest, log: BinaryIO) -> ExecutionResult: ...


def get_executor(name: str = "pipetask") -> PipelineExecutor:
    """Resolve only a deployment-approved backend, never a request import path."""
    if name != "pipetask":
        raise ValueError("The requested execution backend is not installed")
    from .backends.pipetask import PipetaskExecutor
    return PipetaskExecutor()
