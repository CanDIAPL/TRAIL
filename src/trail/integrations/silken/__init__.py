"""Optional SILKEN callbacks and the first cutout-to-AstroPhot example pipeline."""

import os

from ...registry import Adapter, Integration, Preset, port
from .adapters import cancel_step, run_astrophot, run_cutout, run_connected_cutout
from .orchard_inputs import IMAGE_FILE, TARGET_TABLE
from .preset import prepare
from .schemas import CONNECTED_CUTOUT_SCHEMA, CUTOUT_SCHEMA, FIT_SCHEMA
from .preparation import ADAPTER_ID as PREPARATION_ID, run_preparation
from .preparation_contract import PREPARATION_OUTPUTS
from .conversions import convert_file, registered_conversion
from .sources import run_source
from .conversion_qa import checkpoint_adapters
import copy


def ready() -> bool:
    return bool(os.environ.get("TRAIL_CALLBACK_URL") and len(os.environ.get("TRAIL_CALLBACK_TOKEN", "")) >= 32)


def register() -> Integration:
    return Integration(
        id="silken",
        adapters=(
            *checkpoint_adapters(),
            Adapter("candiapl.source.v1", run_source, "Inspect and load an owned data source against its declared scientific contract.",
                    (), (port("value", dtype="file", description="Data from a selected file, catalogue, or URL."),),
                    label="Source", configurable_outputs=frozenset({"value"})),
            Adapter("candiapl.file.convert.v1", registered_conversion, "Internal owner-bound image conversion lifecycle.",
                    (port("file", dtype="file"),), (port("convertedFile", dtype="file"),), cancel_step, hidden=True),
            Adapter("candiapl.cutout.v1", run_cutout, "Existing CanDIAPL cutout runner; one coordinate per quantum.",
                    (), ({**port("cube", dataset="cutout_cube", description="Completed cutout artifact manifest for this sky slice."),
                          "nestedSchema": copy.deepcopy(CUTOUT_SCHEMA)},),
                    cancel_step, frozenset({"cube"}), hidden=True, label="Orchard"),
            Adapter("candiapl.cutout.v2", run_connected_cutout, "Create a cutout using a connected sky table or image.",
                    (copy.deepcopy(TARGET_TABLE), copy.deepcopy(IMAGE_FILE)),
                    ({**port("cube", dataset="cutout_cube", description="Completed cutout artifact manifest for this sky slice."),
                      "nestedSchema": copy.deepcopy(CONNECTED_CUTOUT_SCHEMA)},),
                    cancel_step, frozenset({"cube"}), label="Orchard"),
            Adapter(PREPARATION_ID, run_preparation, "Prepare calibrated image, variance, mask, PSF, and model arrays for AstroPhot; no fit is launched.",
                    (port("cube", dataset="cutout_cube", description="An owned, completed Cutout manifest."),),
                    (*copy.deepcopy(PREPARATION_OUTPUTS), port("provenance", description="Actual measured or explicitly estimated calibration provenance.")),
                    cancel_step, label="Prepare AstroPhot inputs"),
            Adapter("astrophot.joint.v1", run_astrophot, "Connor's pinned AstroPhot-tool joint image fitter.", (port("cube", dataset="cutout_cube", description="The matching cutout quantum's completed artifacts."),), ({**port("fit", dataset="astrophot_fit", description="Fit summary and typed paths to its existing FITS images and parameter CSV."), "nestedSchema": copy.deepcopy(FIT_SCHEMA)},), cancel_step, frozenset({"fit"})),
        ),
        presets=(Preset("astrophot", prepare),),
        ready=ready,
        health_aliases=("callbacksConfigured",),
        file_converter=convert_file,
    )
