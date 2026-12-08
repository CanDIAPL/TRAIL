from pathlib import Path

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
    assert PUBLICATION_PROMPT_VERSION == "trail-publication-autofill-fits-source-trace-v4"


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
