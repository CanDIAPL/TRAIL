"""Source-grounded selection of the optional, expanded publication name."""
import re
from pathlib import PurePosixPath

_DOC_STEMS = {"index", "overview", "introduction", "about"}
_LONG_NAME = re.compile(
    r"^\s*(?:The\s+)?(?P<long>[A-Z0-9][A-Za-z0-9 -]{7,158}?)"
    r"\s*\((?P<short>[A-Z0-9][A-Z0-9-]{2,31})(?=[,;)]|\s)"
)
_TITLE_ONLY = re.compile(r"^\s*(?:#{1,6}\s+)?(?P<long>[A-Z0-9][A-Za-z0-9 -]{7,158})\s*$")
_AKA_ONLY = re.compile(r"^\s*(?:aka|a\.k\.a\.)\s+(?P<short>[A-Z0-9][A-Z0-9-]{2,31})\s*\.?\s*$")

def identity_document(path):
    doc = PurePosixPath(path)
    if doc.suffix.lower() not in {".md", ".rst", ".txt"}:
        return False
    return (doc.stem.lower() == "readme" or
            ("docs" in doc.parts[:-1] and doc.stem.lower() in _DOC_STEMS))

def identity_files(files):
    """Keep high-signal docs in the small metadata pass, within a fixed budget."""
    metadata = [f for f in files if f["path"] == ".candiapl-repository-metadata.json"]
    docs = sorted((f for f in files if identity_document(f["path"])),
                  key=lambda f: (PurePosixPath(f["path"]).stem.lower() != "readme",
                                 f["path"].count("/"), f["path"]))
    return [*metadata, *[f for f in docs if len(f["content"].encode()) <= 10000][:4]]

def _name_key(value):
    return re.sub(r"[^A-Z0-9]", "", value.upper()) if isinstance(value, str) else ""

def refine_full_name(publication, evidence, files):
    """Reject repeated labels; prefer a uniquely corroborated explicit expansion."""
    labels = {_name_key(value) for value in (publication.get("name"), publication.get("shortName"))
              if isinstance(value, str) and re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,31}", value)
              and any(c.isalpha() for c in value)}
    if not labels:
        return
    candidates = {}
    for doc in identity_files(files):
        if not identity_document(doc["path"]):
            continue
        lines = doc["content"].split("\n")
        for number, line in enumerate(lines, 1):
            match = _LONG_NAME.match(line)
            end = number
            if match:
                long, written_short = match["long"].strip(), match["short"]
            else:
                title = _TITLE_ONLY.fullmatch(line)
                alias = _AKA_ONLY.fullmatch(lines[number]) if title and number < len(lines) else None
                if not title or not alias:
                    continue
                long, written_short = title["long"].strip(), alias["short"]
                end += 1
            short = _name_key(written_short)
            signature = re.sub(r"[^A-Z0-9]", "", long)
            # "3D" can contribute only its leading digit to the written acronym.
            signatures = {signature, re.sub(r"^(\d+)D", r"\1", signature)}
            if short not in labels or short not in signatures or len(long.split()) < 3:
                continue
            cite = {"field": "fullName", "path": doc["path"], "lineStart": number,
                    "lineEnd": end, "confidence": "high"}
            if doc.get("sourceUrl"):
                cite["source"] = doc["sourceUrl"]
            candidates.setdefault((long.casefold(), short), (long, written_short, cite))
    if len(candidates) == 1:
        long, short, cite = next(iter(candidates.values()))
        retained = [row for row in evidence if row.get("field") != "fullName"]
        if len(retained) < 96:
            publication["fullName"] = long
            evidence[:] = [*retained, cite]
            if not publication.get("shortName") and len(evidence) < 96:
                publication["shortName"] = short
                evidence.append({**cite, "field": "shortName"})
            return
    if _name_key(publication.get("fullName")) in labels:
        publication.pop("fullName", None)
        evidence[:] = [row for row in evidence if row.get("field") != "fullName"]
