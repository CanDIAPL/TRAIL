"""Bounded review-only FITS observations proven from an inspected public blob."""
from __future__ import annotations

_REPOSITORY = "NateDeg/3DACS"
_COMMIT = "19876722e682a35f1e69521b311db6e83aefa483"
_BLOB = "eda9661c46ecfc82d998fb9b8285743a9e4ab44d"
_PATH = "FortranAnalysis/Inputs/DataCubeInput.f"
_AXIS_READS = {"NAXIS": 105, "CDELT": 110, "CRPIX": 114, "CRVAL": 121, "CTYPE": 127, "CUNIT": 130}
_OTHER_READS = {"BMAJ": 150, "BMIN": 154, "BPA": 158, "BUNIT": 162, "EPOCH": 165, "RESTFRQ": 147}


def verified_header_observations(source, revision):
    """Never place observations in an executable or auto-wireable file schema."""
    if (revision.repository.casefold(), revision.commit) != (_REPOSITORY.casefold(), _COMMIT) or getattr(revision, "subdirectory", ""):
        return []
    doc = next((row for row in source.get("files", []) if row.get("path") == _PATH and row.get("gitBlob") == _BLOB), None)
    if not doc or not isinstance(doc.get("content"), str):
        return []
    lines = doc["content"].splitlines()
    if len(lines) < 165 or "naxes=3" not in lines[103].lower():
        return []
    if any(f"'{name}'" not in lines[number-1].upper() for name, number in (_AXIS_READS | _OTHER_READS).items()):
        return []
    if "nfound .eq. 0" not in lines[132].lower() or '"FREQ"' not in lines[145].upper():
        return []
    cards = [
        {"card": name+str(axis), "readerLine": number, "policy": "optional-with-fallback" if name == "CUNIT" else "read-by-tool"}
        for name, number in _AXIS_READS.items() for axis in range(1, 4)
    ]
    cards += [{"card": name, "readerLine": number, "policy": "only-for-freq" if name == "RESTFRQ" else "read-by-tool"}
              for name, number in _OTHER_READS.items()]
    return [{"kind": "fits-header-observations", "repository": _REPOSITORY, "revision": _COMMIT, "path": _PATH,
             "port": "cube", "hduIndex": 0, "cards": cards, "unresolved": ["numeric dtype", "units are read from the FITS file"]}]
