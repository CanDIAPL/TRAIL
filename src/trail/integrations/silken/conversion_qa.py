"""Deployment-opt-in checkpoints for staging conversion qualification.

The checkpoints forward metadata for a file already resolved by an owned
source or conversion. They do not open paths, publish tools, or submit jobs.
"""

import os

from ...metadata import ValidationError
from ...registry import Adapter, port

_STAGE_CALLBACK = "https://staging.portal.candiapl.ca/workspace"
_HDF5 = "application/x-hdf5"
_FITS = "application/fits"


def _checkpoint(file, media_type, suffixes):
    raw = file if isinstance(file, str) else file.get("path") if type(file) is dict else None
    if not isinstance(raw, str) or not raw.startswith("/arc/") or "\\" in raw:
        raise ValidationError("Checkpoint requires an owned ARC file")
    if any(part in {"", ".", ".."} for part in raw[1:].split("/")) or any(ord(ch) < 32 for ch in raw):
        raise ValidationError("Checkpoint requires an owned ARC file")
    if not raw.lower().endswith(suffixes):
        raise ValidationError("Checkpoint file extension does not match its contract")
    declared = file.get("mediaType") if type(file) is dict else None
    if declared is not None and declared != media_type:
        raise ValidationError("Checkpoint media type does not match its contract")
    return {"checkpointFile": file}


def checkpoint_hdf5(parameters, file):
    return _checkpoint(file, _HDF5, (".h5", ".hdf5"))


def checkpoint_fits(parameters, file):
    return _checkpoint(file, _FITS, (".fits", ".fit", ".fts"))


def _adapter(fmt, label, media_type, function):
    contract = {**port("file", dtype="file"), "mediaType": media_type, "semanticType": "cube"}
    return Adapter(
        "candiapl.qa.checkpoint." + fmt + ".v1", function,
        "Staging QA only. Forward the declared cube without reading it or changing its metadata.",
        (dict(contract),), ({**contract, "name": "checkpointFile", "dataset": "checkpoint_file"},), label=label,
    )


def checkpoint_adapters():
    if (os.environ.get("TRAIL_CONVERSION_QA") != "1"
            or os.environ.get("TRAIL_CALLBACK_URL", "").rstrip("/") != _STAGE_CALLBACK):
        return ()
    return (
        _adapter("hdf5", "QA HDF5 checkpoint", _HDF5, checkpoint_hdf5),
        _adapter("fits", "QA FITS checkpoint", _FITS, checkpoint_fits),
    )
