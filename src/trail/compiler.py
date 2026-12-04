"""Generic automation facade: validate contracts and select an installed generator.

Generation is independent of job submission and execution. The first installed
backend emits real pipetask task classes; declarations contain no survey schema.
"""

from typing import Any

from .automation import get_automation_backend


def compile_task(request: Any, allowed_adapters: set[str], *, backend: str = "pipetask") -> dict:
    return get_automation_backend(backend).compile_task(request, allowed_adapters)


def compile_graph(request: Any, allowed_adapters: set[str], *, backend: str = "pipetask") -> dict:
    return get_automation_backend(backend).compile_graph(request, allowed_adapters)


def compile_pipeline(tasks: list[dict], allowed_adapters: set[str], *, backend: str = "pipetask") -> tuple[str, dict]:
    return get_automation_backend(backend).compile_pipeline(tasks, allowed_adapters)
