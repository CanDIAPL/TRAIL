"""Source-audited FITS contracts, scoped to exact publicly inspected revisions.

These are review metadata, not runtime adapters. Do not match mutable branches,
guess from filenames, or copy this contract to a different repository revision.
"""
from __future__ import annotations

import copy
from hashlib import sha256

ASTROPHOT = ("candiapl/astrophot-tool", "59ea515e25eadcac808f1efc71a5eb7b90439d2e")
THREEDACS = ("natedeg/3dacs", "19876722e682a35f1e69521b311db6e83aefa483")
KIDNAS = ("natedeg/3kidnas", "7f9c763730f63a32078d4a939877c11f77ca3988")
ASTRO = "container_entrypoint.py"
ASTRO_UTILS = "src/AstroPhot_tool/utils.py"
ACS_READ = "FortranAnalysis/Inputs/DataCubeInput.f"
ACS_PARAMS = "FortranAnalysis/Inputs/AsymmetryIn.f"
ACS_MASK = "FortranAnalysis/Initialization/AsymmetryInitializations.f"
ACS_OUT = "FortranAnalysis/Outputs/AsymmetryOutputs.f"
K_READ = "src/Inputs/DataCubeInput.f"
K_PARAMS = "Inputs/Sample_KIDNAS_SingleGalaxyInput.py"
K_MASK = "src/CompareCubes/MaskCube.f"
K_FIT = "src/Outputs/FitOutput.f"
K_OUT = "src/Outputs/DataCubeOutputs.f"
PATHS = {
    ASTROPHOT: (ASTRO, "README.md"),
    THREEDACS: (ACS_READ, ACS_PARAMS, ACS_MASK, ACS_OUT, "README.md"),
    KIDNAS: (K_READ, K_PARAMS, K_MASK, K_FIT, K_OUT, "README.md"),
}


def recipe_files(revision):
    if revision.subdirectory:
        return ()
    return PATHS.get((revision.repository, revision.commit), ())


def recipe_cache_revision(revision):
    """Refresh only the exact audited scientific recipes after capability updates."""
    if not recipe_files(revision):
        return None
    if (revision.repository, revision.commit) == ASTROPHOT:
        return "audited-astrophot-fits-label-and-metrics-v4"
    if (revision.repository, revision.commit) == THREEDACS:
        return "audited-3dacs-header-name-and-mask-evidence-v3"
    return "audited-kidnas-fits-output-scale-review-v4"


def _port(name, kind, description, **extra):
    return {"name": name, "type": kind, "required": True,
            "cardinality": extra.pop("cardinality", "one"), "description": description, **extra}


def _obj(properties, required=None):
    return {"type": "object", "properties": properties,
            **({"required": required} if required is not None else {})}


def _array(item, *, min_items=1):
    return {"type": "array", "items": item, "minItems": min_items}


def _file(name, description, *, image=True, many=False, schema=None):
    fields = {"mediaType": "application/fits", "semanticType": "image"} if image else {"mediaType": "text/plain"}
    if schema is not None:
        fields["fileSchema"] = schema
    return _port(name, "file", description, cardinality="many" if many else "one", **fields)


def _cite(direction, name, path, start, end):
    return dict(direction=direction, name=name, path=path, lineStart=start, lineEnd=end, confidence="high")


def _fit_ref(description):
    # Path plus configurable HDU is a serialized JSON reference, not the FITS bytes.
    return {"description": description, **_obj(
        {"path": {"type": "string", "description": "FITS path; relative paths resolve from the configuration directory."},
         "hdu": {"type": ["integer", "string"], "default": 0, "units": "1",
                 "description": "HDU index or extension name; omitted selects the primary HDU (0). The numeric index is dimensionless."}},
        ["path"])}


def _astronomy():
    inputs = [
        _port("cutouts", "array", "One named entry per cutout. Each supplies four FITS data references; those references may point to different HDUs of the same file.", nestedSchema=_array(_obj({
            "name": {"type": "string"},
            "image": _fit_ref("Required nonempty 2D science image. The selected HDU header must yield celestial WCS with the same array shape."),
            "variance": _fit_ref("Required nonempty 2D FITS variance image with the same shape as the science image."),
            "mask": _fit_ref("Required nonempty 2D FITS mask with the same shape as the science image. Nonzero excludes a pixel."),
            "psf": _fit_ref("Required nonempty 2D FITS point-spread function. The wrapper does not require its shape to equal the science image.")},
            ["name", "image", "variance", "mask", "psf"]))),
        _port("models", "array", "One model specification per object; RA and Dec are degrees, with optional model-specific starting parameters.", nestedSchema=_array(_obj({
            "name": {"type": "string"}, "type": {"type": "string"},
            "ra": {"type": "number", "units": "deg"},
            "dec": {"type": "number", "units": "deg"},
            "params": {"type": "object", "description": "Optional initial values; keys, shapes and units depend on the model."}},
            ["name", "type", "ra", "dec"]))),
    ]
    result = _obj({
        "message": {"type": "string"},
        "chi2_ndf": {"type": ["number", "null"], "units": "1"},
        "iterations": {"type": "integer", "units": "1"},
        "crval": {"type": "array", "items": {"type": ["number", "null"], "units": "deg"}, "minItems": 2, "maxItems": 2},
        "models": {"type": "object", "description": "Per-model results; parameters and units vary by model."},
        "images": {"type": "object", "description": "Paths of produced diagnostics keyed by cutout."}})
    outputs = [
        _port("results", "object", "Fit statistics and fitted models, with image paths and non-finite numerical results serialized as null.", nestedSchema=result),
        _file("model_images", "One primary-HDU, 2D FITS model image per cutout. It retains that cutout's WCS and grid, with CUTOUT, IMGTYPE and COMMENT identifying the product. Values are in the cutout's flux units.", many=True),
        _file("residual_images", "One primary-HDU, 2D FITS residual per cutout, on its WCS and grid: (data minus model) times square root of weight. Masked pixels are NaN.", many=True),
        _port("config_used", "object", "The input JSON object written to config.used.json. FITS values here are references, not embedded binary files.", nestedSchema=_obj({p["name"]: copy.deepcopy(p["nestedSchema"]) for p in inputs}, ["cutouts", "models"])),
    ]
    evidence = [_cite("input", "cutouts", ASTRO, 17, 35), _cite("input", "cutouts", ASTRO, 56, 83),
                _cite("input", "models", ASTRO, 85, 91), _cite("input", "models", "README.md", 90, 124),
                _cite("output", "results", ASTRO, 185, 195), _cite("output", "config_used", ASTRO, 173, 184)]
    evidence.extend(_cite("output", name, ASTRO, 95, 127) for name in ("model_images", "residual_images"))
    return inputs, outputs, evidence, "direct"


def _asymmetry():
    inputs = [
        _file("cube", "Science FITS cube, primary image, with two spatial axes and a spectral axis. Reader uses NAXIS1–3 and their CDELT, CRPIX, CRVAL and CTYPE values, plus BMAJ, BMIN, BPA, BUNIT, and EPOCH metadata. CUNIT falls back only when no unit cards are found, and RESTFRQ is read on the FREQ path. No fixed on-disk dtype."),
        _file("mask", "Required FITS mask file in both modes, on the same voxel grid as the science cube. Standard mode multiplies the science cube by the supplied mask values: zero removes and one retains. With mask mode 2, supply a noiseless FITS cube as the mask file and a flux fraction strictly between zero and one. The code derives binary weights from that file before multiplying; selecting this mode does not make the FITS file optional. No fixed on-disk dtype is required."),
    ]
    outputs = [_file("asymmetry_report", "Plain-text measurements for the selected Asymmetry3D entrypoint, not a written FITS cube.", image=False)]
    ev = [_cite("input", "cube", ACS_PARAMS, 35, 47), _cite("input", "cube", ACS_READ, 90, 165),
          _cite("input", "mask", ACS_PARAMS, 40, 56), _cite("input", "mask", ACS_PARAMS, 84, 95),
          _cite("input", "mask", ACS_MASK, 57, 68), _cite("input", "mask", ACS_MASK, 120, 129),
          _cite("input", "mask", ACS_MASK, 144, 155), _cite("output", "asymmetry_report", ACS_OUT, 14, 44)]
    return inputs, outputs, ev, "documented-artifacts"


def _kidnas():
    inputs = [
        _file("cube", "Observed science FITS velocity cube: primary image with two spatial axes and a velocity axis. The reader inspects axis size, type, reference value and pixel, spacing, units, beam metadata, flux units, and epoch. No fixed input storage dtype."),
        _file("mask", "Primary-HDU FITS mask on the same voxel grid as the observed cube. In the fitter's voxel multiplication, zero removes and one retains. The mask file is a separate input reference, not a required extension of the science file."),
    ]
    # WriteFITSHeader is shared by both successful cube output paths. Only
    # encode cards the pinned writer really writes (its RESTFRQ/SPECSYS calls
    # are comments), and leave data and coordinate units source-dependent.
    cards = {
        "BITPIX": {"type": "integer", "const": -32, "units": "1"},
        "NAXIS": {"type": "integer", "const": 3, "units": "1"},
        "BUNIT": {"type": "string", "description": "Flux-unit string carried by this output cube."},
        "BTYPE": {"type": "string"},
        "EPOCH": {"type": "number"},
        "BMAJ": {"type": "number"},
        "BMIN": {"type": "number"},
        "BPA": {"type": "number", "units": "deg"},
        "DATE": {"type": "string"},
        "ORIGIN": {"type": "string", "const": "SingleGalaxyFitter"},
        "OBJECT": {"type": "string"},
        "RADESYS": {"type": "string", "const": "FK5"},
    }
    for axis in range(1, 4):
        cards.update({
            f"NAXIS{axis}": {"type": "integer", "minimum": 1, "units": "1"},
            f"CTYPE{axis}": {"type": "string"},
            f"CUNIT{axis}": {"type": "string"},
            f"CRPIX{axis}": {"type": "number", "units": "1"},
            f"CRVAL{axis}": {"type": "number", "description": f"Units follow CUNIT{axis}."},
            f"CDELT{axis}": {"type": "number", "description": f"Units follow CUNIT{axis}."},
        })
    # Do not present a spectral header label as proof of the stored numeric scale.
    for key in ("CRVAL3", "CDELT3"):
        cards[key]["description"] = "Confirm the written numerical velocity scale against CUNIT3 in an actual FITS product."
    primary = {"schemaVersion": 1, "format": "fits", "hdus": [
        {"selector": {"index": 0}, "kind": "image", "required": True,
         "data": {"dtype": "float32", "shape": [None, None, None]},
         "header": _obj(cards, list(cards))}]}
    outputs = [
        _file("model_cube", "For the fitted-model output path, a Float32, three-axis FITS primary image of the PSF-convolved model. The writer populates axis and flux metadata from the model data; not a fixed global unit.", schema=copy.deepcopy(primary)),
        _file("residual_cube", "For the fitted-residual output path, a Float32, three-axis FITS primary image of the observed cube minus the fitted model after the code's flux scaling.", schema=copy.deepcopy(primary)),
    ]
    for p in outputs:
        p["required"] = False
        p["cardinality"] = "optional"
    ev = [_cite("input", "cube", K_PARAMS, 1, 6), _cite("input", "cube", K_READ, 174, 251),
          _cite("input", "mask", K_PARAMS, 3, 6), _cite("input", "mask", K_MASK, 14, 34),
          _cite("output", "model_cube", K_FIT, 45, 55), _cite("output", "model_cube", K_OUT, 112, 224),
          _cite("output", "residual_cube", K_FIT, 203, 232), _cite("output", "residual_cube", K_OUT, 112, 224)]
    return inputs, outputs, ev, "documented-artifacts"


_KIDNAS_OUTPUT_SCALE_PROOF = (
    (K_FIT, "3f571e8e6eb021ca2976a84f8d571363550976f0", "c14716053688a613a8f9731ab512f03990d4958178c7386db1d3b59e5f9a4a35"),
    (K_OUT, "21e74fa018984410cfea6c011a912514da2ee0bf", "146784f5e5a3b7c846519f08b7068c74e97ced701ab0391ba6b4630880600730"),
)


def _kidnas_written_spectral_scale(outputs, evidence, files):
    """Describe the shared writer, never assign or convert an output unit."""
    for path, blob, digest in _KIDNAS_OUTPUT_SCALE_PROOF:
        document = files.get(path, {})
        source = document.get("content")
        if document.get("gitBlob") != blob or not isinstance(source, str) or sha256(source.encode()).hexdigest() != digest:
            return
    for port in outputs:
        properties = port["fileSchema"]["hdus"][0]["header"]["properties"]
        port["description"] += (" The writer scales the spectral spacing and reference value by 1,000 but copies the CUNIT3 label. "
                                "Verify the numerical velocity scale before using the output.")
        properties["CUNIT3"]["description"] = "Label copied from cube metadata, not a proof of the final numerical velocity unit."
        properties["CDELT3"]["description"] = "Internal channel spacing multiplied by 1,000. Check the written scale against CUNIT3."
        properties["CRVAL3"]["description"] = "Internal spectral reference value multiplied by 1,000. Check the written scale against CUNIT3."
        evidence.append(_cite("output", port["name"], K_OUT, 162, 173))


_ASTRO_OUTPUT_PROOF = (
    (ASTRO, "2dd68eed4e1224b3b4896f040e869dd2b6be05b0", 114, 126, "fits.PrimaryHDU(cutout_images[kind], header=header)"),
    (ASTRO_UTILS, "20de55c0b06a5f8b67acfd1221b90bfe74bed633", 383, 389, "dtype=np.float64"),
    (ASTRO_UTILS, "20de55c0b06a5f8b67acfd1221b90bfe74bed633", 383, 389, "residual = (data - model_image) * np.sqrt(weight)"),
)


def _astro_result_metrics(outputs, evidence, files):
    source = files.get(ASTRO_UTILS, {})
    if source.get("gitBlob") != "20de55c0b06a5f8b67acfd1221b90bfe74bed633":
        return
    lines = source.get("content", "").splitlines()
    fields = next(port for port in outputs if port["name"] == "results")["nestedSchema"]["properties"]
    for key, doc_line, code_line, description, expression in (
        ("chi2_ndf", 316, 330, "Chi squared per degree of freedom over all images.",
         'float(fitter.chi2_ndf())'),
        ("iterations", 317, 331, "Number of optimizer iterations.",
         'len(fitter.loss_history) - 1'),
    ):
        if len(lines) < code_line or description.lower() not in lines[doc_line - 1].lower() or expression not in lines[code_line - 1]:
            continue
        fields[key]["description"] = description
        evidence.extend((_cite("output", "results", ASTRO_UTILS, doc_line, doc_line),
                         _cite("output", "results", ASTRO_UTILS, code_line, code_line)))


def _astro_diagnostic_schemas(outputs, evidence, files):
    for path, blob, first, last, phrase in _ASTRO_OUTPUT_PROOF:
        doc = files.get(path, {})
        if doc.get("gitBlob") != blob or phrase not in "\n".join(doc.get("content", "").splitlines()[first-1:last]):
            return
    for port in outputs:
        if port["name"] not in {"model_images", "residual_images"}:
            continue
        kind = "model" if port["name"] == "model_images" else "residual"
        cards = {
            "BITPIX": {"type": "integer", "const": -64, "units": "1"},
            "NAXIS": {"type": "integer", "const": 2, "units": "1"},
            "NAXIS1": {"type": "integer", "minimum": 1, "units": "1"},
            "NAXIS2": {"type": "integer", "minimum": 1, "units": "1"},
            "CUTOUT": {"type": "string"},
            "IMGTYPE": {"type": "string", "const": kind},
        }
        # Astropy writes the supplied celestial WCS, but no fixed flux unit
        # or BUNIT is imposed; that remains cutout-dependent for model pixels.
        port["fileSchema"] = {"schemaVersion": 1, "format": "fits", "hdus": [
            {"selector": {"index": 0}, "kind": "image", "required": True,
             "data": {"dtype": "float64", "shape": [None, None],
                      **({"units": "1"} if kind == "residual" else {})},
             "header": _obj(cards, list(cards))}]}
        evidence.append(_cite("output", port["name"], ASTRO_UTILS, 383, 389))


def verified_fits_recipe(source, revision):
    paths = recipe_files(revision)
    if not paths:
        return None
    inspected = {row["path"]: row["content"].split("\n") for row in source["files"]}
    if not all(path in inspected for path in paths):
        return None
    builder, name = {
        ASTROPHOT: (_astronomy, "AstroPhot"),
        THREEDACS: (_asymmetry, "3DACS"),
        KIDNAS: (_kidnas, "3KIDNAS"),
    }[(revision.repository, revision.commit)]
    inputs, outputs, evidence, kind = builder()
    if not all(item["lineEnd"] <= len(inspected[item["path"]]) for item in evidence):
        return None
    if (revision.repository, revision.commit) == ASTROPHOT:
        files = {row["path"]: row for row in source["files"]}
        _astro_diagnostic_schemas(outputs, evidence, files)
        _astro_result_metrics(outputs, evidence, files)
    elif (revision.repository, revision.commit) == KIDNAS:
        _kidnas_written_spectral_scale(outputs, evidence, {row["path"]: row for row in source["files"]})
    return name, {"inputs": inputs, "outputs": outputs, "invocation": {"mode": "unknown"},
                  "evidence": evidence,
                  "warnings": ["Scientific fields come from a source-checked contract for this exact revision. Review any remaining unknown storage types, units, and execution bindings."]}, {"kind": kind}


# When Luna omits a description, use narrowly audited phrasing for these
# immutable revisions only. A reference must be in the inspected source set,
# match the expected Git blob and carry the exact supporting lines.
_ASTRO_README = "2437831dbc4a0a5e06bde6053a55b2f2dcb9f4f3"
_ACS_README = "dcb49963792c0b671cca9a90a676bc0d2beb0557"
_KID_README = "b88083a9569fffd0a7a858acddf41d03719569c1"
_KID_OVERVIEW = "a41ea116fa474dc8a9803cc294918414fd478735"

_AUDITED_METADATA = {
    ASTROPHOT: (
        ("shortName", "AstroPhot", (("README.md", _ASTRO_README, 3, 4, "[astrophot]"),)),
        ("headless", True, (("README.md", _ASTRO_README, 88, 100, "python container_entrypoint.py --config"),)),
        ("summary", "Jointly fit the same astronomical sources across multiple image cutouts.",
         (("README.md", _ASTRO_README, 3, 4, "joint fitting of the same objects"),)),
        ("description", "Fit objects observed in cutouts with different pixel grids and noise using a shared scene model. The cutouts are mapped to a common tangent plane, and each object keeps one position and one set of structural parameters across the images.",
         (("README.md", _ASTRO_README, 8, 19, "common tangent plane"),)),
    ),
    THREEDACS: (
        ("headless", True, (("README.md", _ACS_README, 90, 96, "./programs/asymmetry3d inputs/asymmetryinputs.in"),)),
        ("shortName", "3DACS", (("README.md", _ACS_README, 1, 2, "aka 3dacs"),)),
        ("fullName", "3D Asymmetries in Data Cubes", (("README.md", _ACS_README, 1, 2, "3d asymmetries in data cubes"),)),
        ("summary", "Measure asymmetry in a masked data cube or find the point of minimum asymmetry.",
         (("README.md", _ACS_README, 21, 29, "point that minimizes the asymmetry"),)),
        ("description", "3DACS contains one program that measures one-, two-, and three-dimensional asymmetry in a data cube and its mask about a specified point, and another that searches for the point that minimizes the asymmetry.",
         (("README.md", _ACS_README, 21, 29, "asymmetry of a cube (plus mask)"),)),
    ),
    KIDNAS: (
        ("headless", True, (("README.md", _KID_README, 42, 45, "wrkp_galaxyfitdriver.py $(galaxyinputfile)"),)),
        ("shortName", "3KIDNAS", (("README.md", _KID_README, 1, 2, "# 3kidnas"),)),
        ("fullName", "3D-KInematic Data aNalysis Algorithm for Surveys",
         (("docs/source/overview.rst", _KID_OVERVIEW, 1, 3, "3d-kinematic data analysis algorithm for surveys"),)),
        ("summary", "Run the WALLABY kinematics analysis pipeline.",
         (("README.md", _KID_README, 1, 2, "wallaby kinematics analysis"),)),
        ("description", "3KIDNAS is a pipeline for modelling the kinematics of resolved galaxies. It is the pipeline used for the WALLABY kinematics analysis.",
         (("docs/source/overview.rst", _KID_OVERVIEW, 1, 3, "kinematically modelling resolved galaxies"),
          ("README.md", _KID_README, 1, 2, "wallaby kinematics analysis"))),
    ),
}


def verified_fits_metadata(source, revision, identity, evidence):
    if not recipe_files(revision):
        return []
    inspected = {row["path"]: row for row in source["files"]}
    added = []
    for field, value, anchors in _AUDITED_METADATA.get((revision.repository, revision.commit), ()):
        # These two labels have exact immutable source evidence. Do not let
        # nonempty model output hide the authors' own title or acronym.
        audited_name = field in {"shortName", "fullName"} and (revision.repository, revision.commit) != ASTROPHOT
        if identity.get(field) and not audited_name:
            continue
        proof = []
        for path, blob, start, end, phrase in anchors:
            doc = inspected.get(path)
            if not doc or doc.get("gitBlob") != blob:
                break
            lines = doc.get("content", "").split("\n")
            if len(lines) < end or phrase not in " ".join(lines[start-1:end]).casefold():
                break
            proof.append({"field": field, "path": path, "lineStart": start, "lineEnd": end, "confidence": "high",
                          **({"source": doc["sourceUrl"]} if doc.get("sourceUrl") else {})})
        else:
            identity[field] = value
            if audited_name:
                evidence[:] = [row for row in evidence if row.get("field") != field]
            evidence.extend(proof)
            added.append(field)
    return added


def verified_fits_metadata_paths(revision):
    # Prioritize these optional metadata sources without making them
    # prerequisites for the independent scientific recipe.
    if revision.subdirectory:
        return ()
    key = (revision.repository, revision.commit)
    paths = [ASTRO_UTILS] if key == ASTROPHOT else []
    paths.extend(anchor[0] for _, _, anchors in _AUDITED_METADATA.get(key, ()) for anchor in anchors)
    return tuple(dict.fromkeys(paths))
