"""Use the selected scientific table row and image for one Orchard slice."""
import math
import re

from ...metadata import ValidationError
from ...registry import port

TARGET_TABLE = {**port("targetTable", dtype="table", description="Query result with named RA and Dec columns."),
                "required": False, "cardinality": "optional", "nestedSchema": {
                    "type": "object", "properties": {
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "object"}}},
                    "required": ["columns", "rows"]}}
IMAGE_FILE = {**port("imageFile", dtype="file", description="An owned FITS image or cube."),
              "required": False, "cardinality": "optional", "mediaType": "application/fits"}


def _coordinate(raw, name, low, high):
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValidationError(f"Orchard {name} must be a finite number in degrees")
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        raise ValidationError(f"Orchard {name} must be a finite number in degrees") from None
    if not math.isfinite(value) or not low <= value <= high:
        raise ValidationError(f"Orchard {name} is outside its supported range")
    return value


def _connected_selection(value):
    if not isinstance(value, dict) or set(value) - {"hdu", "plane", "alignedHdus"}:
        raise ValidationError("Choose the FITS HDU, cube plane, or explicitly aligned companion HDUs")
    selection = value.get("alignedHdus")
    if "alignedHdus" in value:
        if ("plane" in value or not isinstance(selection, dict) or not selection
                or set(selection) - {"variance", "mask"}):
            raise ValidationError("Aligned variance/mask companions require a 2D image")
        for hdu in selection.values():
            if not (type(hdu) is int and 0 <= hdu <= 1024
                    or type(hdu) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", hdu)):
                raise ValidationError("Choose an exact HDU index or extension name for each companion")
    return value


def connected_inputs(parameters, targetTable=None, imageFile=None):
    if targetTable is None and imageFile is None:
        raise ValidationError("Connect at least one real target table or scientific image to Orchard")
    target, cutout = parameters.get("target") or {}, parameters.get("cutout") or {}
    if not isinstance(target, dict) or not isinstance(cutout, dict):
        raise ValidationError("Orchard target and image settings must be objects")
    if targetTable is not None:
        if not isinstance(targetTable, dict):
            raise ValidationError("Orchard needs a query result with named columns and rows")
        columns, rows = targetTable.get("columns"), targetTable.get("rows")
        mapping = parameters.get("targetColumns")
        if (not isinstance(columns, list) or not isinstance(rows, list) or not isinstance(mapping, dict)
                or set(mapping) != {"ra", "dec"} or any(not isinstance(mapping[name], str) for name in ("ra", "dec"))
                or mapping["ra"] == mapping["dec"] or any(columns.count(mapping[name]) != 1 for name in ("ra", "dec"))):
            raise ValidationError("Choose exact, distinct RA and Dec columns from the connected table")
        index = parameters.get("targetRow", 0 if len(rows) == 1 else None)
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValidationError("Select one exact table row for this job slice")
        if "ra" in target or "dec" in target:
            raise ValidationError("Remove manual coordinates when Orchard uses a connected target table")
        row = rows[index]
        if not isinstance(row, dict):
            raise ValidationError("The selected table row has no named values")
        target = {"id": target.get("id", f"row-{index + 1}"),
                  "ra": _coordinate(row.get(mapping["ra"]), "RA", 0, math.nextafter(360, 0)),
                  "dec": _coordinate(row.get(mapping["dec"]), "Dec", -90, 90),
                  "width_arcsec": target.get("width_arcsec", 60),
                  "height_arcsec": target.get("height_arcsec", 60)}
    inputs = {}
    if imageFile is not None:
        if not isinstance(imageFile, dict) or set(imageFile) != {"path"} or not isinstance(imageFile["path"], str):
            raise ValidationError("Connect an owned FITS image or cube, not arbitrary image settings")
        if cutout.get("images"):
            raise ValidationError("Remove manual image selections when Orchard uses a connected image")
        options = _connected_selection(parameters.get("imageSelection", {}))
        inputs = {"imageFile": imageFile, "imageSelection": options}
    return {**parameters, "target": target, "cutout": cutout}, inputs


def validate_connected_graph(graph, parameters):
    """Reject structurally incomplete Orchard nodes without resolving/fetching data."""
    tasks = {task["id"]: task for task in graph["tasks"]}
    for task_id, task in tasks.items():
        if task["adapter"] != "candiapl.cutout.v2":
            continue
        edges = {item["to"]["input"]: item for item in graph["connections"]
                 if item["to"]["task"] == task_id}
        if not edges:
            raise ValidationError("Connect a target table or scientific image to Orchard")
        settings = parameters.get(task_id, {})
        geometry, images = settings.get("target", {}), settings.get("cutout", {})
        if not isinstance(geometry, dict) or not isinstance(images, dict):
            raise ValidationError("Orchard target and image settings must be objects")
        if "targetTable" in edges:
            if "ra" in geometry or "dec" in geometry:
                raise ValidationError("Remove manual coordinates when Orchard uses a connected target table")
            mapping = settings.get("targetColumns")
            if (not isinstance(mapping, dict) or set(mapping) != {"ra", "dec"}
                    or any(not isinstance(name, str) or not name.strip() for name in mapping.values())
                    or mapping["ra"] == mapping["dec"]):
                raise ValidationError("Choose exact, distinct RA and Dec columns from the connected table")
            edge = edges["targetTable"]
            source, name = edge["from"]["task"], edge["from"]["output"]
            port = next(out for out in tasks[source]["outputs"] if out["name"] == name)
            if not edge["from"].get("path"):
                columns = port.get("nestedSchema", {}).get("properties", {}).get("rows", {}).get("items", {}).get("properties", {})
                if columns:
                    for column in mapping.values():
                        if column not in columns:
                            raise ValidationError("A selected sky coordinate column is missing from the connected table")
                        units = columns[column].get("units")
                        if isinstance(units, str) and units.strip().lower() not in {"deg", "degree", "degrees"}:
                            raise ValidationError("Select RA and Dec columns in degrees or explicitly convert to degrees before Orchard")
        elif "ra" not in geometry or "dec" not in geometry:
            raise ValidationError("Connect a target table or supply both sky coordinates in degrees")
        if "imageFile" in edges:
            if images.get("images"):
                raise ValidationError("Remove manual image selections when Orchard uses a connected image")
            _connected_selection(settings.get("imageSelection", {}))
        if "imageFile" not in edges and not images.get("images"):
            raise ValidationError("Connect a FITS image or supply the science image settings")
        aligned_outputs = [
            path for edge in graph["connections"]
            if edge["from"]["task"] == task_id and edge["from"]["output"] == "cube"
            and len(path := edge["from"].get("path", [])) >= 3
            and path[0] == "files" and type(path[1]) is int and path[2] in {"variance", "mask"}
        ]
        if aligned_outputs:
            if "imageFile" in edges:
                choices = [settings.get("imageSelection", {})]
            else:
                choices = images.get("images")
                if (type(choices) is not list or any(type(item) is not dict
                        or item.get("type") != "fits" or not item.get("alignedHdus") for item in choices)):
                    raise ValidationError("Aligned outputs need explicit 2D FITS companions for each image")
            for _, index, role, *_ in aligned_outputs:
                if index >= len(choices) or role not in _connected_selection({
                        key: val for key, val in choices[index].items()
                        if key in {"hdu", "plane", "alignedHdus"}
                }).get("alignedHdus", {}):
                    raise ValidationError(f"Select the aligned {role} HDU on Orchard before using that output")
