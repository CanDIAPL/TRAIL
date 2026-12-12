from trail.autofill_identity import identity_files, refine_full_name
from trail.autofill_sources import GitHubSourceReader


def test_3kidnas_uses_exact_overview_and_keeps_short_labels():
    docs = [
        {"path": "README.md", "content": "# 3KIDNAS\n"},
        {"path": "docs/source/overview.rst", "content":
         "Overview\n========\n\nThe 3D-KInematic Data aNalysis Algorithm for Surveys "
         "(3KIDNAS, pronounced the same as echidnas), is a pipeline."},
    ]
    suggestion = {"name": "3KIDNAS", "shortName": "3KIDNAS", "fullName": "3KIDNAS"}
    citations = [{"field": "name", "path": "README.md"}, {"field": "fullName", "path": "README.md"}]
    refine_full_name(suggestion, citations, docs)
    assert suggestion == {"name": "3KIDNAS", "shortName": "3KIDNAS",
                          "fullName": "3D-KInematic Data aNalysis Algorithm for Surveys"}
    assert citations == [{"field": "name", "path": "README.md"},
                         {"field": "fullName", "path": "docs/source/overview.rst",
                          "lineStart": 4, "lineEnd": 4, "confidence": "high"}]
    assert GitHubSourceReader._priority({"path": "docs/source/overview.rst"}, publication=True)[0] == 0
    assert GitHubSourceReader._priority({"path": "docs/source/overview.rst"}, publication=False)[0] == 2


def test_unexpanded_alias_is_not_repeated_or_guessed():
    suggestion = {"name": "IMAGE", "shortName": "IMAGE", "fullName": "Image"}
    evidence = [{"field": "fullName"}]
    refine_full_name(suggestion, evidence, [
        {"path": "README.md", "content": "Innovative Magnification (IMAGE) lets you adjust a view."},
        {"path": "src/clue.md", "content": "Image Measurement And Geometry Engine (IMAGE) is unrelated."}
    ])
    assert suggestion == {"name": "IMAGE", "shortName": "IMAGE"}
    assert not evidence


def test_identity_file_budget_and_distinct_model_name():
    docs = [{"path": ".candiapl-repository-metadata.json", "content": "{}"},
            {"path": "README.md", "content": "# PHOTO"},
            {"path": "docs/index.rst", "content": "x" * 10001},
            {"path": "src/main.py", "content": "source"},
            {"path": "docs/about.md", "content": "Photometry Observation Tool (PHOTO)"}]
    assert [f["path"] for f in identity_files(docs)] == [
        ".candiapl-repository-metadata.json", "README.md", "docs/about.md"]
    suggestion = {"name": "PHOTO", "fullName": "Photometry Observation Tool"}
    evidence = [{"field": "fullName", "path": "docs/about.md", "lineStart": 1}]
    refine_full_name(suggestion, evidence, docs)
    assert suggestion["fullName"] == "Photometry Observation Tool"
    assert evidence[0]["path"] == "docs/about.md"


def test_3dacs_prefers_explicit_adjacent_readme_alias_with_two_line_evidence():
    docs = [{"path": "README.md", "content": "3D Asymmetries in data CubeS\naka 3DACS\n\nversion: 1.0"}]
    suggestion = {"name": "3DACS", "shortName": "3DACS", "fullName": "3DACS"}
    citations = [{"field": "fullName", "path": "README.md", "lineStart": 2, "lineEnd": 2}]
    refine_full_name(suggestion, citations, docs)
    assert suggestion == {"name": "3DACS", "shortName": "3DACS",
                          "fullName": "3D Asymmetries in data CubeS"}
    assert citations == [{"field": "fullName", "path": "README.md", "lineStart": 1,
                          "lineEnd": 2, "confidence": "high"}]


def test_adjacent_title_requires_matching_signature_and_no_conflicting_expansion():
    variants = [
        [{"path": "README.md", "content": "3D Asymmetries in data CubeS\n\naka 3DACS"}],
        [{"path": "README.md", "content": "3D Astronomical modelling software\naka 3DACS"}],
        [{"path": "README.md", "content": "3D Asymmetries in data CubeS\naka OTHER"}],
        [{"path": "README.md", "content": "3D Asymmetries in data CubeS\naka 3DACS"},
         {"path": "docs/about.md", "content": "3D Advanced CubeS\naka 3DACS"}],
    ]
    for docs in variants:
        suggestion = {"name": "3DACS", "fullName": "3DACS"}
        citations = [{"field": "fullName"}]
        refine_full_name(suggestion, citations, docs)
        assert suggestion == {"name": "3DACS"}
        assert not citations
