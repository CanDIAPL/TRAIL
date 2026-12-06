"""Runtime file conversion with deployment-owned paths and optional providers."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import secrets

from .conversions import FILE_FORMATS
from .cube_formats import CubeConversionError, convert_cube
from .metadata import ValidationError, identifier
from .security import within


def _path(value):
    path = value if isinstance(value, str) else value.get("path") if isinstance(value, dict) else None
    if not isinstance(path, str) or not path or len(path) > 4096 or any(ord(char) < 32 for char in path):
        raise ValidationError("A converted file must declare its absolute path")
    return path


def _authorized_local(path: str, directory: Path) -> Path:
    requested = Path(path)
    if not requested.is_absolute():
        raise ValidationError("A converted file must declare its absolute path")
    configured = json.loads(os.environ.get("TRAIL_FILE_ROOTS", "[]"))
    if not isinstance(configured, list) or any(not isinstance(item, str) or not Path(item).is_absolute() for item in configured):
        raise RuntimeError("TRAIL_FILE_ROOTS must be an array of absolute deployment-owned directories")
    for root in [directory, *(Path(item) for item in configured)]:
        root = root.resolve(strict=True)
        try:
            relative = requested.relative_to(root).as_posix()
        except ValueError:
            continue
        result = within(root, relative)
        if not result.is_file():
            raise ValidationError("Conversion input must be a regular authorized file")
        return result
    raise ValidationError("The file is outside this slice's configured conversion roots")


def _local(value, source, target, descriptor, context):
    from .adapters import StepCancelled
    raw_directory = os.environ.get("TRAIL_SLICE_DIR")
    if not raw_directory:
        raise ValidationError("File conversion requires a slice execution directory")
    directory = Path(raw_directory).resolve(strict=True)
    path = _authorized_local(_path(value), directory)
    conversion_id = context.get("conversionId") or "conversion" + secrets.token_hex(12)
    identifier(conversion_id, "Conversion ID")
    folder = directory / "conversions"
    if folder.is_symlink():
        raise ValidationError("Conversion directory must not be a symlink")
    folder.mkdir(mode=0o700, exist_ok=True)
    folder = within(directory, "conversions")
    output = folder / (conversion_id + "-" + secrets.token_hex(8) + (".fits" if FILE_FORMATS[target["mediaType"]] == "fits" else ".h5"))
    def cancelled():
        return (directory / "cancel").exists() or (directory.parent / "cancel").exists()
    try:
        convert_cube(path, output, source_format=FILE_FORMATS[source["mediaType"]],
                     target_format=FILE_FORMATS[target["mediaType"]], hdf5_dataset=descriptor.get("hdf5Dataset"), cancelled=cancelled)
    except CubeConversionError as exc:
        if cancelled():
            raise StepCancelled("Slice cancelled during conversion") from exc
        raise ValidationError(str(exc)) from exc
    if isinstance(value, str):
        return str(output)
    result = copy.deepcopy(value)
    result["path"] = str(output)
    for field in ("mediaType", "mime_type"):
        if field in result:
            result[field] = target["mediaType"]
    if "name" in result:
        result["name"] = output.name
    if "id" in result:
        result["id"] = hashlib.sha256(str(output).encode()).hexdigest()
    return result


def convert_file_value(value, source, target, descriptor, *, context=None):
    """Convert each file in this slice; provider data never crosses to this host."""
    from .registry import enabled_integrations
    context = context or {}
    providers = [integration.file_converter for integration in enabled_integrations() if integration.file_converter]
    def convert(item, index):
        if item is None:
            return None
        _path(item)
        item_context = {**context, "conversionIndex": index}
        for provider in providers:
            result = provider(parameters=item_context, value=item, source=source, target=target, descriptor=descriptor)
            if result is not NotImplemented:
                return result
        return _local(item, source, target, descriptor, item_context)
    if value is None:
        return None
    if source.get("cardinality") == "many":
        return [convert(item, index) for index, item in enumerate(value)]
    return convert(value, 0)
