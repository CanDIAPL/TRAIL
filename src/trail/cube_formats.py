"""Bounded image-file conversion shared with deployment-approved workers.

FITS image HDUs are stored as physical-value datasets in a versioned HDF5
layout, with their complete header cards. Storage scaling/checksum cards are
regenerated on return to FITS. Tables and ambiguous HDF5 layouts are errors.
The caller authorizes paths; this module never fetches URLs or follows HDF5 links.
"""

from __future__ import annotations

import itertools
import math
import os
from pathlib import Path
import re
import secrets
import shutil
from typing import Callable

import numpy as np

LAYOUT = "trail-fits-images-v1"
BLOCK_BYTES = 8 * 1024 * 1024
MAX_DECODE_CHUNK_BYTES = 64 * 1024 * 1024
HEADER_BYTES = 1024 * 1024
MAX_OBJECTS = 512


class CubeConversionError(ValueError):
    pass


def _check_cancel(cancelled):
    if cancelled and cancelled():
        raise CubeConversionError("File conversion was cancelled")


def _tiles(shape, itemsize):
    # Tile every axis if necessary: one huge image row cannot defeat the bound.
    remaining = max(1, BLOCK_BYTES // itemsize)
    chunks = [1] * len(shape)
    for axis in range(len(shape) - 1, -1, -1):
        chunks[axis] = min(shape[axis], remaining)
        remaining = max(1, remaining // chunks[axis])
    for offsets in itertools.product(*(range(0, size, chunk) for size, chunk in zip(shape, chunks))):
        yield tuple(slice(start, min(size, start + chunk)) for start, size, chunk in zip(offsets, shape, chunks))


def _shape_dtype(shape, dtype):
    dtype = np.dtype(dtype)
    if not shape or len(shape) > 16 or any(n <= 0 for n in shape):
        raise CubeConversionError("Image datasets require 1–16 nonempty dimensions")
    if dtype.kind not in {"i", "u", "f"} or dtype.itemsize not in ({1, 2, 4, 8} if dtype.kind in {"i", "u"} else {4, 8}):
        raise CubeConversionError("Image datasets require FITS-compatible integers, Float32, or Float64")
    return tuple(int(n) for n in shape), dtype


def _space_for_image(directory, shape, dtype):
    required = math.prod(shape) * np.dtype(dtype).itemsize + 2 * BLOCK_BYTES + HEADER_BYTES
    if required > shutil.disk_usage(directory).free:
        raise CubeConversionError("Insufficient free space for the converted image")


def _header_text(header):
    text = header.tostring(sep="", endcard=True, padding=False)
    if len(text.encode("ascii")) > HEADER_BYTES:
        raise CubeConversionError("FITS header exceeds the supported conversion size")
    return text


def _safe_object(group, name):
    import h5py
    if not isinstance(group.get(name, getlink=True), h5py.HardLink):
        raise CubeConversionError("HDF5 soft links and external links are not converted")
    item = group[name]
    if isinstance(item, h5py.Dataset) and (item.is_virtual or item.external):
        raise CubeConversionError("HDF5 virtual datasets and external storage are not converted")
    if isinstance(item, h5py.Dataset) and item.chunks and math.prod(item.chunks) * item.dtype.itemsize > MAX_DECODE_CHUNK_BYTES:
        raise CubeConversionError("HDF5 storage chunks exceed the supported conversion memory limit")
    return item


def _attribute(attrs, key):
    import h5py
    attribute = attrs.get_id(key)
    if attribute.shape != () or attribute.dtype.fields or h5py.check_ref_dtype(attribute.dtype):
        raise CubeConversionError("HDF5 attributes must be scalar FITS-compatible values or fits_header")
    if attribute.get_storage_size() > HEADER_BYTES:
        raise CubeConversionError("HDF5 metadata exceeds the supported conversion size")
    if h5py.check_string_dtype(attribute.dtype):
        # Read into a fixed buffer rather than materializing an unbounded
        # variable-length attribute as a Python string. HDF5 owns its internal
        # parsing allocations; the application buffer is bounded here.
        buffer = np.zeros((), dtype=f"S{HEADER_BYTES + 1}")
        memory_type = h5py.h5t.C_S1.copy()
        memory_type.set_size(HEADER_BYTES + 1)
        memory_type.set_cset(attribute.get_type().get_cset())
        memory_type.set_strpad(h5py.h5t.STR_NULLPAD)
        attribute.read(buffer, mtype=memory_type)
        value = buffer.item()
        if len(value) > HEADER_BYTES:
            raise CubeConversionError("HDF5 metadata exceeds the supported conversion size")
    else:
        if h5py.check_vlen_dtype(attribute.dtype) is not None or attribute.dtype.kind not in {"i", "u", "f", "b"}:
            raise CubeConversionError("HDF5 attributes must be scalar FITS-compatible values or fits_header")
        value = attrs[key]
    if isinstance(value, bytes):
        value = value.decode("ascii")
    return value


def _header_from_attrs(attrs):
    from astropy.io import fits
    text = _attribute(attrs, "fits_header") if "fits_header" in attrs else ""
    if not isinstance(text, str) or len(text) > HEADER_BYTES:
        raise CubeConversionError("fits_header must contain bounded FITS header-card text")
    header = fits.Header.fromstring(text, sep="\n" if "\n" in text else "") if text else fits.Header()
    if len(attrs) > MAX_OBJECTS:
        raise CubeConversionError("HDF5 metadata contains too many attributes")
    budget = len(text)
    for name in attrs:
        if name == "fits_header":
            continue
        value = _attribute(attrs, name)
        if isinstance(value, np.generic):
            value = value.item()
        if type(value) not in (str, int, float, bool) or type(value) is float and not math.isfinite(value):
            raise CubeConversionError("HDF5 attributes must be scalar FITS-compatible values or fits_header")
        budget += len(value.encode("ascii")) + 160 if isinstance(value, str) else 160
        if budget > HEADER_BYTES:
            raise CubeConversionError("HDF5 metadata exceeds the supported conversion size")
        if not isinstance(name, str) or len(name) > 60 or not re.fullmatch(r"[A-Za-z0-9_. -]+", name):
            raise CubeConversionError("HDF5 attribute names must be bounded FITS-compatible text")
        key = name if re.fullmatch(r"[A-Z][A-Z0-9_-]{0,7}", name) else "HIERARCH HDF5." + name
        if key in header and header[key] != value:
            raise CubeConversionError("HDF5 attribute conflicts with its declared FITS header")
        header[key] = value
    _header_text(header)
    return header


def _dataset_header(dataset):
    """Retain scalar metadata on the selected dataset and its parent groups."""
    from astropy.io import fits
    chain, group = [dataset], dataset.parent
    while True:
        chain.append(group)
        if group.name == "/":
            break
        group = group.parent
    result, budget = fits.Header(), 0
    for item in reversed(chain):
        header = _header_from_attrs(item.attrs)
        budget += len(_header_text(header))
        if budget > HEADER_BYTES:
            raise CubeConversionError("HDF5 metadata exceeds the supported conversion size")
        for card in header.cards:
            if card.keyword in {"HISTORY", "COMMENT", ""}:
                result.append(card)
            elif card.keyword in result:
                if result[card.keyword] != card.value:
                    raise CubeConversionError("HDF5 metadata conflicts between the file, group, and selected dataset")
            else:
                result.append(card)
    return result


def _fits_to_hdf5(source, temporary, cancelled):
    from astropy.io import fits
    import h5py
    summary = []
    # Data sections apply physical scaling a bounded tile at a time; loading
    # hdu.data would materialize a whole scaled cube and is deliberately avoided.
    with fits.open(source, mode="readonly", memmap=False, lazy_load_hdus=True) as hdus, h5py.File(temporary, "w") as output:
        output.attrs["trail_format"] = LAYOUT
        groups = output.create_group("hdus", track_order=True)
        first = None
        for index, hdu in enumerate(hdus):
            _check_cancel(cancelled)
            if index >= MAX_OBJECTS or not isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU)):
                raise CubeConversionError("Only FITS image HDUs are supported; table HDUs need a dedicated tool")
            group = groups.create_group(f"{index:04d}")
            group.attrs["fits_header"] = _header_text(hdu.header)
            shape = tuple(hdu.shape)
            if not shape:
                continue
            _shape_dtype(shape, np.float64)
            if isinstance(hdu, fits.CompImageHDU) and math.prod(hdu.tile_shape) * abs(hdu.header["BITPIX"]) // 8 > MAX_DECODE_CHUNK_BYTES:
                raise CubeConversionError("Compressed FITS image tiles exceed the supported conversion memory limit")
            first_tile = next(_tiles(shape, 8))
            initial = hdu.section[first_tile]
            shape, dtype = _shape_dtype(shape, initial.dtype)
            _space_for_image(temporary.parent, shape, dtype)
            dataset = group.create_dataset("data", shape=shape, dtype=dtype, chunks=True)
            for tile in _tiles(shape, max(dtype.itemsize, 8)):
                _check_cancel(cancelled)
                dataset[tile] = hdu.section[tile]
            first = dataset if first is None else first
            summary.append({"shape": list(shape), "dtype": dtype.name})
        if first is None:
            raise CubeConversionError("FITS file contains no image data")
        output["data"] = first
    return summary


def _dataset_at(handle, path):
    import h5py
    if not isinstance(path, str) or not 1 < len(path) <= 1024 or not path.startswith("/") or "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise CubeConversionError("Choose an absolute HDF5 dataset path")
    current = handle
    for name in path.split("/")[1:]:
        if name in {"", ".", ".."} or not isinstance(current, h5py.Group) or name not in current:
            raise CubeConversionError("Selected HDF5 dataset is missing or invalid")
        current = _safe_object(current, name)
    if not isinstance(current, h5py.Dataset):
        raise CubeConversionError("Selected HDF5 path must name a dataset")
    return current


def _hdf5_images(handle, selection):
    import h5py
    from astropy.io import fits
    layout = _attribute(handle.attrs, "trail_format") if "trail_format" in handle.attrs else None
    if layout == LAYOUT:
        if set(handle.keys()) != {"hdus", "data"} or set(handle.attrs) != {"trail_format"}:
            raise CubeConversionError("TRAIL HDF5 image layout contains unsupported extra content")
        groups = _safe_object(handle, "hdus")
        if not isinstance(groups, h5py.Group) or groups.attrs or not 1 <= len(groups) <= MAX_OBJECTS:
            raise CubeConversionError("TRAIL HDF5 image layout is invalid")
        images, first = [], None
        for index, name in enumerate(sorted(groups.keys())):
            if name != f"{index:04d}":
                raise CubeConversionError("TRAIL HDF5 image HDU sequence is invalid")
            group = _safe_object(groups, name)
            if not isinstance(group, h5py.Group) or set(group.keys()) - {"data"} or set(group.attrs) != {"fits_header"}:
                raise CubeConversionError("TRAIL HDF5 image HDU contains unsupported content")
            header = _header_from_attrs(group.attrs)
            dataset = _safe_object(group, "data") if "data" in group else None
            if dataset is not None:
                if not isinstance(dataset, h5py.Dataset) or dataset.attrs:
                    raise CubeConversionError("TRAIL HDF5 image data contains unsupported metadata")
                first = dataset if first is None else first
            images.append((dataset, header))
        alias = _safe_object(handle, "data")
        if first is None or alias.id != first.id:
            raise CubeConversionError("TRAIL HDF5 data alias does not match its first image")
        if selection is not None:
            selected = _dataset_at(handle, selection)
            matches = [(dataset, header) for dataset, header in images if dataset is not None and dataset.id == selected.id]
            if len(matches) != 1:
                raise CubeConversionError("Selected HDF5 dataset is not a declared image HDU")
            return matches
        return images
    if selection is not None:
        dataset = _dataset_at(handle, selection)
    else:
        datasets, visited, dataset_ids, count = [], set(), set(), 0
        def walk(group, depth=0):
            nonlocal count
            if depth > 32:
                raise CubeConversionError("HDF5 group nesting exceeds the supported conversion limit")
            address = h5py.h5o.get_info(group.id).addr
            if address in visited:
                raise CubeConversionError("HDF5 group cycles require an explicit dataset selection")
            visited.add(address)
            for name in group:
                count += 1
                if count > MAX_OBJECTS:
                    raise CubeConversionError("Choose an HDF5 dataset explicitly for this file")
                item = _safe_object(group, name)
                if isinstance(item, h5py.Group):
                    walk(item, depth + 1)
                elif isinstance(item, h5py.Dataset):
                    address = h5py.h5o.get_info(item.id).addr
                    if address not in dataset_ids:
                        datasets.append(item)
                        dataset_ids.add(address)
        walk(handle)
        if len(datasets) != 1:
            raise CubeConversionError("HDF5 contains multiple or no datasets; choose the dataset on the conversion connector")
        dataset = datasets[0]
    return [(dataset, _dataset_header(dataset))]


def _image_header(header, shape, dtype, primary):
    from astropy.io import fits
    clean = header.copy()
    for key in list(clean):
        if key in {"SIMPLE", "XTENSION", "BITPIX", "NAXIS", "EXTEND", "PCOUNT", "GCOUNT", "BSCALE", "BZERO", "CHECKSUM", "DATASUM", "BLANK"} or re.fullmatch(r"NAXIS[0-9]+", key):
            del clean[key]
    result = (fits.PrimaryHDU(header=clean) if primary else fits.ImageHDU(header=clean)).header
    bitpix = 8 if dtype is None else (-dtype.itemsize * 8 if dtype.kind == "f" else dtype.itemsize * 8)
    result["BITPIX"] = bitpix
    result["NAXIS"] = len(shape)
    for axis, size in enumerate(reversed(shape), 1):
        result.set(f"NAXIS{axis}", size, after="NAXIS" if axis == 1 else f"NAXIS{axis - 1}")
    if not primary:
        result["PCOUNT"], result["GCOUNT"] = 0, 1
    if dtype is not None and dtype.kind == "u" and dtype.itemsize > 1:
        result["BSCALE"], result["BZERO"] = 1, 1 << (dtype.itemsize * 8 - 1)
    elif dtype is not None and dtype.kind == "i" and dtype.itemsize == 1:
        result["BSCALE"], result["BZERO"] = 1, -128
    return result


def _write_image(stream, dataset, original_header, primary, cancelled):
    shape, dtype = _shape_dtype(dataset.shape, dataset.dtype) if dataset is not None else ((), None)
    header = _image_header(original_header, shape, dtype, primary)
    stream.write(header.tostring(sep="", endcard=True, padding=True).encode("ascii"))
    if dataset is None:
        return None
    offset = stream.tell()
    nbytes = math.prod(shape) * dtype.itemsize
    _space_for_image(Path(stream.name).parent, shape, dtype)
    padded = ((nbytes + 2879) // 2880) * 2880
    stream.truncate(offset + padded)
    stream.flush()
    storage = np.dtype("u1" if dtype.itemsize == 1 else (">f" if dtype.kind == "f" else ">i") + str(dtype.itemsize))
    output = np.memmap(stream, dtype=storage, mode="r+", offset=offset, shape=shape, order="C")
    try:
        for tile in _tiles(shape, dtype.itemsize):
            _check_cancel(cancelled)
            data = dataset[tile]
            if dtype.kind == "u" and dtype.itemsize > 1:
                # Unsigned FITS uses an exact integer sign-bit transform, never
                # a float intermediate (especially important for UInt64 cubes).
                native = np.asarray(data, dtype="u" + str(dtype.itemsize))
                data = np.bitwise_xor(native, np.array(1 << (dtype.itemsize * 8 - 1), dtype=native.dtype)).view("i" + str(dtype.itemsize))
            elif dtype.kind == "i" and dtype.itemsize == 1:
                data = (np.asarray(data, dtype=np.int16) + 128).astype(np.uint8)
            output[tile] = data
        output.flush()
    finally:
        output._mmap.close()
        del output
    stream.seek(offset + padded)
    return {"shape": list(shape), "dtype": dtype.name}


def _hdf5_to_fits(source, temporary, selection, cancelled):
    import h5py
    summary = []
    with h5py.File(source, "r") as handle, temporary.open("r+b") as output:
        images = _hdf5_images(handle, selection)
        for index, (dataset, header) in enumerate(images):
            _check_cancel(cancelled)
            item = _write_image(output, dataset, header, index == 0, cancelled)
            if item:
                summary.append(item)
        output.flush()
        os.fsync(output.fileno())
    return summary


def convert_cube(source: Path, destination: Path, *, source_format: str, target_format: str,
                 hdf5_dataset: str | None = None, cancelled: Callable[[], bool] | None = None) -> dict:
    """Convert one already-authorized file atomically, without overwriting input.

    Format names come from declared contracts. HDF5 layout/actual data are checked
    only while running the conversion, never while deciding graph compatibility.
    """
    source, destination = Path(source), Path(destination)
    if (source_format, target_format) not in {("fits", "hdf5"), ("hdf5", "fits")}:
        raise CubeConversionError("Choose FITS to HDF5 or HDF5 to FITS")
    if hdf5_dataset is not None and source_format != "hdf5":
        raise CubeConversionError("An HDF5 dataset selector requires HDF5 input")
    if not source.is_file() or source.is_symlink():
        raise CubeConversionError("Conversion input must be a regular authorized file")
    if destination.exists() or destination.is_symlink() or not destination.parent.is_dir():
        raise CubeConversionError("Conversion output must be a new file in its authorized directory")
    temporary = destination.with_name("." + destination.name + "." + secrets.token_hex(12) + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        _check_cancel(cancelled)
        images = _fits_to_hdf5(source, temporary, cancelled) if source_format == "fits" else _hdf5_to_fits(source, temporary, hdf5_dataset, cancelled)
        _check_cancel(cancelled)
        with temporary.open("r+b") as completed:
            os.fsync(completed.fileno())
        # A hard link is an atomic create-if-absent; os.replace would silently
        # overwrite a concurrent output, and a copied final file could be partial.
        os.link(temporary, destination)
        return {"schemaVersion": 1, "sourceFormat": source_format, "targetFormat": target_format, "images": images}
    except CubeConversionError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise CubeConversionError("File cannot be converted with the declared image format and dataset") from exc
    finally:
        temporary.unlink(missing_ok=True)
