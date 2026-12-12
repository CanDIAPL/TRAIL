from pathlib import Path
import unittest

from trail.autofill import fits_source_anchors
from trail.autofill_publication import PUBLICATION_PROMPT_VERSION
from trail.autofill_sources import GitHubSourceReader


def test_fits_source_anchors_point_to_read_validate_and_write_lines():
    source = {"path": "adapter.py", "content": "\n".join([
        "from astropy.io import fits",
        "",
        "with fits.open(path) as hdus:",
        "    hdu = hdus[spec.get('hdu', 0)]",
        "    data = np.array(hdu.data)",
        "    assert data.ndim == 2",
        "    wcs = WCS(hdu.header)",
        "fits.PrimaryHDU(data, header=wcs.to_header()).writeto(output)",
    ])}
    got = {x["kind"]: x["lines"] for x in fits_source_anchors([source])}
    assert got == {
        "open_or_read": [3],
        "hdu_or_header": [4, 7],
        "shape_or_conversion": [5, 6],
        "create_or_write": [8],
    }
    assert fits_source_anchors([{"path": "json_only.py", "content": "items = list(value)\nsize = items.shape"}]) == []


def test_fits_source_anchors_are_bounded_and_keep_late_code():
    src = {"path": "cube.py", "content": "import fitsio\n" + "out.writeto(path)\n" * 19}
    many = [{**src, "path": f"cube{i}.py"} for i in range(65)]
    result = fits_source_anchors(many)
    assert len(result) == 48
    assert result[0] == {"path": "cube0.py", "kind": "create_or_write", "lines": [2, 3, 4, 18, 19, 20]}
    assert all(set(row) == {"path", "kind", "lines"} and len(row["lines"]) <= 6 for row in result)


def test_publication_prioritizes_entrypoints_and_scientific_code_without_changing_port_mode():
    priority = GitHubSourceReader._priority
    for path in ("src/container_entrypoint.py", "fortran/ReadFITS.f90", "src/cube_masks.py"):
        assert priority({"path": path}, publication=True)[0] == 1
        assert priority({"path": path})[0] == 2
    assert priority({"path": "src/unrelated.py"}, publication=True)[0] == 2


def test_publication_prompt_follows_actual_fits_reads_and_writes_and_invalidates_old_cache():
    prompt = (Path(__file__).parents[1] / "src/trail/copilot/helper.mjs").read_text(encoding="utf-8")
    for requirement in (
        "TRACE FITS CONTRACTS FROM EXECUTABLE CODE",
        "required metadata or units",
        "A 2D cutout is not a 3D cube",
        "state rank, literal selector, and dtype only if established",
        "runtime selectors",
        "actual omission default",
    ):
        assert requirement.casefold() in prompt.casefold()
    assert PUBLICATION_PROMPT_VERSION == "trail-publication-autofill-verified-fits-v7"


def test_fortran_cube_trace_does_not_treat_vendored_cfitsio_as_the_tool():
    code = {
        "path": "FortranAnalysis/ReadCube.f",
        "content": "      call ftopen(unit, path, 0, block, status)\n"
                   "      call ftghpr(unit, nmax, simple, bitpix, naxis, naxes)\n"
                   "      call ftgpve(unit, group, first, count, null, cube)\n"
                   "      call ftppr(scale, group, first, count, data, status)",
    }
    got = {row["kind"]: row["lines"] for row in fits_source_anchors([code])}
    assert got["open_or_read"] == [1, 2, 3]
    assert got["create_or_write"] == [4]
    assert not GitHubSourceReader._eligible("third_party/cfitsio/fitscore.c", "", publication=True)
    assert GitHubSourceReader._eligible(code["path"], "", publication=True)


def test_publication_retries_malformed_json_once_without_replaying_bad_content(tmp_path):
    import asyncio
    from trail.autofill import AutofillError, AutofillService
    from test_autofill import ProviderFixture, SourceFixture
    from test_autofill_publication import model_result, request

    class Provider(ProviderFixture):
        def __init__(self):
            super().__init__()
            self.contexts = []

        async def suggest(self, context):
            self.contexts.append(context)
            if len(self.contexts) == 1:
                error = AutofillError("suggestion_invalid", "opaque provider reply", 502)
                error.diagnostic = {"stage": "helper", "phase": "response", "category": "response_invalid_json"}
                raise error
            return model_result()

    class PublicSource(SourceFixture):
        def read(self, revision, authorization=None, *, publication=False):
            assert publication is True
            return super().read(revision, authorization)

    provider = Provider()
    result = asyncio.run(AutofillService(tmp_path, provider, source_reader=PublicSource())
                         .analyze("fixture", request(), "owner/repo"))
    assert len(provider.contexts) == 2
    assert provider.contexts[1].pop("compactJsonRetry") is True
    assert provider.contexts[1] == provider.contexts[0]
    assert result["provider"]["validationAttempts"] == 2
    assert result["provider"]["initialValidation"]["category"] == "response_invalid_json"
    assert result["suggestion"]["inputs"][0]["name"] == "value"
    assert "opaque provider reply" not in str(result)


def test_cited_file_artifacts_survive_without_claiming_a_runnable_binding():
    import copy
    import pytest
    from trail.autofill_interface import publication_interface
    from trail.autofill_diagnostics import SuggestionValidationError

    value = {"inputs": [{"name": "cube", "type": "file"}],
             "outputs": [{"name": "model_cube", "type": "file"}],
             "warnings": [], "invocation": {"mode": "unknown"},
             "evidence": [{"direction": "input", "name": "cube"},
                          {"direction": "output", "name": "model_cube"}]}
    result = publication_interface(value, {"kind": "documented-artifacts"})
    assert result["inputs"] == value["inputs"] and result["outputs"] == value["outputs"]
    assert result["invocation"] == {"mode": "unknown"}
    assert "no verified executable binding" in result["warnings"][0]
    assert value["warnings"] == []
    for invalid in ({**value, "invocation": {"mode": "argv"}},
                    {**value, "evidence": value["evidence"][:1]},
                    {**value, "inputs": [{"name": "cube", "type": "object"}]}):
        with pytest.raises(SuggestionValidationError):
            publication_interface(copy.deepcopy(invalid), {"kind": "documented-artifacts"})
    with pytest.raises(SuggestionValidationError):
        publication_interface(value, {"kind": "unknown"})


def test_known_fits_contracts_do_not_depend_on_model_output_or_cache(tmp_path):
    import asyncio
    import json
    from trail.autofill import AutofillError, AutofillService
    from trail.autofill_fits_profiles import ASTROPHOT, KIDNAS, THREEDACS, recipe_files
    from trail.autofill_sources import SourceRevision
    from test_autofill import ProviderFixture, SourceFixture
    from test_autofill_publication import catalogue

    class PinnedSource(SourceFixture):
        def read(self, revision, authorization=None, *, publication=False):
            assert publication
            value = super().read(revision, authorization)
            value["files"] = [{"path": p, "content": "audited line\n" * 350, "gitBlob": "b" * 40}
                              for p in recipe_files(revision)]
            if (revision.repository, revision.commit) == KIDNAS:
                value["files"].append({"path": "docs/source/overview.rst", "gitBlob": "c" * 40,
                    "content": "Overview\nThe 3D-KInematic Data aNalysis Algorithm for Surveys (3KIDNAS), is a pipeline.\n"})
            return value

    class UnstableLuna(ProviderFixture):
        async def suggest(self, context):
            assert context["verifiedFitsMetadataOnly"]
            assert all(row["path"] in {"README.md", "docs/source/overview.rst"} for row in context["files"])
            if context["revision"]["repository"] == KIDNAS[0]:
                assert any(row["path"] == "docs/source/overview.rst" for row in context["files"])
            self.calls += 1
            if self.calls % 2:
                raise AutofillError("suggestion_invalid", "provider raw reply is private", 502)
            return {"publication": {"links": {"unsupported": True}}, "missingFields": [], "logoCandidate": None}

    async def verify():
        provider = UnstableLuna()
        service = AutofillService(tmp_path, provider, source_reader=PinnedSource())
        all_outputs = {}
        for pair, expected_in, expected_out in (
            (ASTROPHOT, ["cutouts", "models"], ["results", "model_images", "residual_images", "config_used"]),
            (THREEDACS, ["cube", "mask"], ["asymmetry_report"]),
            (KIDNAS, ["cube", "mask"], ["model_cube", "residual_cube"]),
        ):
            repo, commit = pair
            req = {"schemaVersion": 1, "mode": "publication", "repository": repo, "commit": commit, "catalogue": catalogue()}
            results = [await service.analyze(f"test-{run}", req, repo) for run in range(3)]
            assert all(not x["cached"] and x["provider"]["scientificContract"] == "exact-source-audit" for x in results)
            first = results[0]["suggestion"]
            assert first["invocation"] == {"mode": "unknown"}
            assert [x["name"] for x in first["inputs"]] == expected_in
            assert [x["name"] for x in first["outputs"]] == expected_out
            for item in results[1:]:
                assert json.dumps(item["suggestion"], sort_keys=True) == json.dumps(first, sort_keys=True)
            assert all("provider raw reply is private" not in str(x) for x in results)
            if pair == KIDNAS:
                assert first["fullName"] == "3D-KInematic Data aNalysis Algorithm for Surveys"
                assert first["shortName"] == "3KIDNAS"
                assert all(not {"shortName", "fullName"}.intersection(result["missingFields"]) for result in results)
                assert all(any(e.get("field") == "fullName" and e["path"] == "docs/source/overview.rst"
                               and e["lineStart"] == 2 for e in result["evidence"]) for result in results)
            all_outputs[pair] = first
        assert provider.calls == 17  # One opaque failure, then eight correctable invalid claims and bounded retries.
        astro = all_outputs[ASTROPHOT]
        props = astro["inputs"][0]["nestedSchema"]["items"]["properties"]
        assert all(props[key]["properties"]["hdu"]["default"] == 0 for key in ("image", "variance", "mask", "psf"))
        assert astro["outputs"][-1]["type"] == "object"
        report = all_outputs[THREEDACS]["outputs"][0]
        assert report["mediaType"] == "text/plain"
        assert all(p["fileSchema"]["hdus"][0]["data"] == {"dtype": "float32", "shape": [None, None, None]}
                   for p in all_outputs[KIDNAS]["outputs"])
        assert recipe_files(SourceRevision(ASTROPHOT[0], "d" * 40)) == ()
        assert recipe_files(SourceRevision(ASTROPHOT[0], ASTROPHOT[1], "docs")) == ()

    asyncio.run(verify())

class AuditedFitsHeaderTests(unittest.TestCase):
    def test_pinned_3kidnas_output_lists_written_fits_cards_without_inventing_units(self):
        from trail.autofill_fits_profiles import _kidnas
        from trail.scientific_contracts import check_file_schema

        _, outputs, evidence, _ = _kidnas()
        for port in outputs:
            schema = check_file_schema(port["fileSchema"])
            hdu = schema["hdus"][0]
            assert hdu["data"] == {"dtype": "float32", "shape": [None, None, None]}
            header = hdu["header"]
            properties = header["properties"]
            assert properties["BITPIX"]["const"] == -32 and properties["NAXIS"]["const"] == 3
            assert properties["RADESYS"]["const"] == "FK5"
            assert properties["ORIGIN"]["const"] == "SingleGalaxyFitter"
            assert properties["BPA"]["units"] == "deg"
            assert {"CTYPE1", "CUNIT3", "BMAJ", "BMIN", "BUNIT", "EPOCH", "RADESYS"} <= set(header["required"])
            assert not {"RESTFRQ", "RestFreq", "SPECSYS"} & set(properties)
            assert "const" not in properties["BUNIT"] and "units" not in hdu["data"]
            assert any(row["name"] == port["name"] and row["path"].endswith("DataCubeOutputs.f") and row["lineEnd"] == 224
                       for row in evidence)


def test_verified_fits_metadata_retries_known_failures_without_replaying_or_reinferring(tmp_path):
    import asyncio
    from trail.autofill import AutofillError, AutofillService
    from trail.autofill_fits_profiles import ASTROPHOT, recipe_files
    from test_autofill import ProviderFixture, SourceFixture
    from test_autofill_publication import catalogue

    class Source(SourceFixture):
        def read(self, revision, authorization=None, *, publication=False):
            value = super().read(revision, authorization)
            value["files"] = [{"path": path, "gitBlob": "b" * 40,
              "content": ("# AstroPhot\nFit astronomical images with a model.\n" if path == "README.md"
                          else "") + "audited line\n" * 350} for path in recipe_files(revision)]
            return value

    async def exercise(kind):
        class Provider(ProviderFixture):
            def __init__(self):
                super().__init__()
                self.contexts = []
            async def suggest(self, context):
                self.contexts.append(context)
                if len(self.contexts) == 1:
                    if kind == "json":
                        err = AutofillError("suggestion_invalid", "never forward opaque text", 502)
                        err.diagnostic = {"stage": "helper", "phase": "response", "category": "response_invalid_json"}
                        raise err
                    return {"publication": {"description": {"value": "never forward opaque text", "evidence": [
                            {"path":"README.md","lineStart":1,"lineEnd":99999,"confidence":"high"}]}}}
                assert context["verifiedFitsMetadataOnly"] is True
                assert "never forward opaque text" not in str(context)
                assert "previousSuggestion" not in context
                if kind == "json":
                    assert context["compactJsonRetry"] is True
                else:
                    assert context["verifiedMetadataCorrection"]["category"] == "publication_evidence_reference"
                citation = {"path":"README.md","lineStart":2,"lineEnd":2,"confidence":"high"}
                return {"publication": {
                    "summary": {"value": "Fit astronomical images using an astronomical model.", "evidence": [citation]},
                    "description": {"value": "AstroPhot fits astronomical images against a model.", "evidence": [citation]}},
                    "missingFields": [], "logoCandidate": None}
        provider = Provider()
        repo,commit = ASTROPHOT
        req={"schemaVersion":1,"mode":"publication","repository":repo,"commit":commit,"catalogue":catalogue()}
        result = await AutofillService(tmp_path / kind, provider, source_reader=Source()).analyze("fixture", req, repo)
        assert len(provider.contexts)==2
        assert result["provider"]["metadataModelVerified"] and result["provider"]["validationAttempts"]==2
        assert result["suggestion"]["summary"] == "Fit astronomical images using an astronomical model."
        assert [p["name"] for p in result["suggestion"]["inputs"]]==["cutouts","models"]
        assert "never forward opaque text" not in str(result)

    asyncio.run(exercise("json"))
    asyncio.run(exercise("citation"))
