"""Deterministic task-code automation, separate from orchestration and execution."""

from typing import Any, Protocol


class AutomationBackend(Protocol):
    id: str

    def compile_task(self, request: Any, approved_adapters: set[str]) -> dict[str, Any]: ...
    def compile_graph(self, request: Any, approved_adapters: set[str]) -> dict[str, Any]: ...
    def compile_pipeline(self, tasks: list[dict], approved_adapters: set[str]) -> tuple[str, dict]: ...


def get_automation_backend(name: str = "pipetask") -> AutomationBackend:
    if name != "pipetask":
        raise ValueError("The requested automation backend is not installed")
    from .pipetask import PipetaskAutomation
    return PipetaskAutomation()
