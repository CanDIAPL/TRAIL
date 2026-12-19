"""Bounded review-only FITS observations proven from inspected public readers."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha1


@dataclass(frozen=True)
class _Reader:
    repository: str
    revision: str
    path: str
    git_blob: str
    axis_reads: dict[str, int]
    other_reads: dict[str, int]
    axes_line: int
    fallback_line: int
    frequency_line: int
    require_content_digest: bool = False


_THREEDACS = _Reader(
    "NateDeg/3DACS", "19876722e682a35f1e69521b311db6e83aefa483",
    "FortranAnalysis/Inputs/DataCubeInput.f", "eda9661c46ecfc82d998fb9b8285743a9e4ab44d",
    {"NAXIS": 105, "CDELT": 110, "CRPIX": 114, "CRVAL": 121, "CTYPE": 127, "CUNIT": 130},
    {"BMAJ": 150, "BMIN": 154, "BPA": 158, "BUNIT": 162, "EPOCH": 165, "RESTFRQ": 147},
    104, 133, 146,
)
_KIDNAS = _Reader(
    "NateDeg/3KIDNAS", "7f9c763730f63a32078d4a939877c11f77ca3988",
    "src/Inputs/DataCubeInput.f", "feb7f62c4d74d0cf6618de2421980c398d9c3cea",
    {"NAXIS": 190, "CDELT": 195, "CRPIX": 199, "CRVAL": 206, "CTYPE": 212, "CUNIT": 215},
    {"BMAJ": 236, "BMIN": 240, "BPA": 244, "BUNIT": 248, "EPOCH": 251, "RESTFRQ": 233},
    188, 218, 232, require_content_digest=True,
)
_READERS = {(reader.repository.casefold(), reader.revision): reader for reader in (_THREEDACS, _KIDNAS)}


def verified_header_observations(source, revision):
    """A read is not a required card, and observations never become a file schema."""
    reader = _READERS.get((revision.repository.casefold(), revision.commit))
    if reader is None or getattr(revision, "subdirectory", ""):
        return []
    doc = next((row for row in source.get("files", []) if row.get("path") == reader.path and row.get("gitBlob") == reader.git_blob), None)
    if not doc or not isinstance(doc.get("content"), str):
        return []
    if reader.require_content_digest:
        raw = doc["content"].encode("utf-8")
        if sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != reader.git_blob:
            return []
    lines = doc["content"].splitlines()
    reads = reader.axis_reads | reader.other_reads
    if len(lines) < max(reads.values()) or "naxes=3" not in lines[reader.axes_line - 1].lower():
        return []
    if any(f"'{name}'" not in lines[number - 1].upper() for name, number in reads.items()):
        return []
    if "nfound .eq. 0" not in lines[reader.fallback_line - 1].lower() or '"FREQ"' not in lines[reader.frequency_line - 1].upper():
        return []
    cards = [
        {"card": name+str(axis), "readerLine": number, "policy": "optional-with-fallback" if name == "CUNIT" else "read-by-tool"}
        for name, number in reader.axis_reads.items() for axis in range(1, 4)
    ]
    cards += [{"card": name, "readerLine": number, "policy": "only-for-freq" if name == "RESTFRQ" else "read-by-tool"}
              for name, number in reader.other_reads.items()]
    return [{"kind": "fits-header-observations", "repository": reader.repository, "revision": reader.revision, "path": reader.path,
             **({"gitBlob": reader.git_blob} if reader.require_content_digest else {}),
             "port": "cube", "hduIndex": 0, "cards": cards, "unresolved": ["numeric dtype", "units are read from the FITS file"]}]
