"""An ordinary installed tool: no sky coordinates, gateway, or remote callbacks."""

import math

from trail.metadata import ValidationError
from trail.registry import Adapter, port


def scale(parameters: dict, value: float) -> dict:
    factor = parameters.get("factor", 1)
    if type(factor) not in (int, float) or not math.isfinite(factor):
        raise ValidationError("factor must be a finite number")
    return {"scaled": value * factor}


def register() -> tuple[Adapter, ...]:
    return (Adapter(
        id="example.numeric.scale.v1",
        callable=scale,
        description="Multiply a number by the configured factor.",
        inputs=(port("value", dtype="number"),),
        outputs=(port("scaled", dtype="number"),),
    ),)
