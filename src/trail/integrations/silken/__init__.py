"""Optional SILKEN callbacks and the first cutout-to-AstroPhot example pipeline."""

import os

from ...registry import Adapter, Integration, Preset, port
from .adapters import cancel_step, run_astrophot, run_cutout
from .preset import prepare
from .schemas import FIT_SCHEMA
import copy


def ready() -> bool:
    return bool(os.environ.get("TRAIL_CALLBACK_URL") and len(os.environ.get("TRAIL_CALLBACK_TOKEN", "")) >= 32)


def register() -> Integration:
    return Integration(
        id="silken",
        adapters=(
            Adapter("candiapl.cutout.v1", run_cutout, "Existing CanDIAPL cutout runner; one coordinate per quantum.", (), (port("cube", dataset="cutout_cube", description="Completed cutout artifact manifest for this sky slice."),), cancel_step),
            Adapter("astrophot.joint.v1", run_astrophot, "Connor's pinned AstroPhot-tool joint image fitter.", (port("cube", dataset="cutout_cube", description="The matching cutout quantum's completed artifacts."),), ({**port("fit", dataset="astrophot_fit", description="Fit summary and typed paths to its existing FITS images and parameter CSV."), "nestedSchema": copy.deepcopy(FIT_SCHEMA)},), cancel_step, frozenset({"fit"})),
        ),
        presets=(Preset("astrophot", prepare),),
        ready=ready,
        health_aliases=("callbacksConfigured",),
    )
