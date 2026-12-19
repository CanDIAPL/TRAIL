"""FITS review observations never supply inferred executable contracts."""
from dataclasses import replace
from hashlib import sha1
from types import SimpleNamespace
import copy
import unittest
from unittest.mock import patch

from trail import autofill_fits_header_evidence as header_evidence
from trail.autofill_fits_header_evidence import verified_header_observations


class HeaderEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.revision = SimpleNamespace(repository="natedeg/3dacs", subdirectory="",
                                        commit="19876722e682a35f1e69521b311db6e83aefa483")
        self.path = "FortranAnalysis/Inputs/DataCubeInput.f"
        lines = [""] * 165
        reads = {"NAXIS": 105, "CDELT": 110, "CRPIX": 114, "CRVAL": 121, "CTYPE": 127, "CUNIT": 130,
                 "BMAJ": 150, "BMIN": 154, "BPA": 158, "BUNIT": 162, "EPOCH": 165, "RESTFRQ": 147}
        for key, number in reads.items():
            lines[number-1] = "      call ftgk(unit,'" + key + "',status)"
        lines[103] = "      naxes=3"
        lines[132] = "      if(nfound .eq. 0) then"
        lines[145] = '      if (axis .eq. "FREQ") then'
        self.source = {"files": [{"path": self.path, "gitBlob": "eda9661c46ecfc82d998fb9b8285743a9e4ab44d",
                                  "content": "\n".join(lines)}]}

    def test_observations_are_separate_and_keep_conditional_behavior(self):
        item, = verified_header_observations(self.source, self.revision)
        self.assertEqual(len(item["cards"]), 24)
        self.assertNotIn("fileSchema", item)
        self.assertEqual([x["card"] for x in item["cards"] if x["policy"] == "only-for-freq"], ["RESTFRQ"])
        self.assertEqual([x["card"] for x in item["cards"] if x["policy"] == "optional-with-fallback"],
                         ["CUNIT1", "CUNIT2", "CUNIT3"])

    def test_incompatible_identity_and_edited_source_fail_closed(self):
        for key, value in (("repository", "unknown/3dacs"), ("commit", "0" * 40), ("subdirectory", "FortranAnalysis")):
            changed = copy.deepcopy(self.revision)
            setattr(changed, key, value)
            self.assertEqual(verified_header_observations(self.source, changed), [])
        for key, value in (("path", "README.md"), ("gitBlob", "a" * 40),
                           ("content", self.source["files"][0]["content"].replace('"FREQ"', '"VELO-LSR"'))):
            changed = copy.deepcopy(self.source)
            changed["files"][0][key] = value
            self.assertEqual(verified_header_observations(changed, self.revision), [])


class KidnasHeaderEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.key = ("natedeg/3kidnas", "7f9c763730f63a32078d4a939877c11f77ca3988")
        self.revision = SimpleNamespace(repository=self.key[0], commit=self.key[1], subdirectory="")
        self.path = "src/Inputs/DataCubeInput.f"
        self.lines = [""] * 251
        for name, line in {"NAXIS": 190, "CDELT": 195, "CRPIX": 199, "CRVAL": 206, "CTYPE": 212, "CUNIT": 215,
                           "BMAJ": 236, "BMIN": 240, "BPA": 244, "BUNIT": 248, "EPOCH": 251, "RESTFRQ": 233}.items():
            self.lines[line-1] = f"      call ftgk(unit,'{name}',status)"
        self.lines[187] = "      naxes=3"
        self.lines[217] = "      if(nfound .eq. 0) then"
        self.lines[231] = '      if(DC%DH%AxisType(2) .eq. "FREQ") then'

    def fixture(self, lines=None):
        content = "\n".join(self.lines if lines is None else lines) + "\n"
        raw = content.encode()
        digest = sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        return digest, {"files": [{"content": content, "path": self.path, "gitBlob": digest}]}

    def admit_fixture(self, digest):
        profiles = getattr(header_evidence, "_READERS", {})
        reader = profiles.get(self.key)
        return patch.dict(profiles, {self.key: replace(reader, git_blob=digest)} if reader else {})

    def test_kidnas_observes_fallback_as_a_group_and_frequency_as_a_branch(self):
        digest, source = self.fixture()
        self.assertEqual(verified_header_observations(source, self.revision), [])
        # This tiny Fortran fixture uses a locally pinned test digest. The
        # independently retained exact public reader is checked separately.
        with self.admit_fixture(digest):
            observations = verified_header_observations(source, self.revision)
        self.assertEqual(len(observations), 1, "3KIDNAS has a review for its pinned reader")
        item, = observations
        self.assertEqual((item["repository"], item["path"], item["gitBlob"], item["hduIndex"]),
                         ("NateDeg/3KIDNAS", self.path, digest, 0))
        self.assertEqual(len(item["cards"]), 24)
        self.assertEqual([(r["card"], r["readerLine"]) for r in item["cards"] if r["policy"] == "optional-with-fallback"],
                         [("CUNIT1", 215), ("CUNIT2", 215), ("CUNIT3", 215)])
        self.assertEqual([(r["card"], r["readerLine"]) for r in item["cards"] if r["policy"] == "only-for-freq"],
                         [("RESTFRQ", 233)])
        self.assertNotIn("fileSchema", item)
        self.assertFalse(any("required" in row for row in item["cards"]))

    def test_kidnas_exact_bytes_identity_and_fortran_branch_markers_are_required(self):
        digest, source = self.fixture()
        with self.admit_fixture(digest):
            for key, value in (("repository", "natedeg/3dacs"), ("commit", "0"*40), ("subdirectory", "src")):
                invalid = copy.deepcopy(self.revision)
                setattr(invalid, key, value)
                self.assertEqual(verified_header_observations(source, invalid), [])
            for field, case in (("path", "README.md"), ("gitBlob", "a"*40), ("content", source["files"][0]["content"] + " ")):
                modified = copy.deepcopy(source)
                modified["files"][0][field] = case
                self.assertEqual(verified_header_observations(modified, self.revision), [])
        for offset, updated in ((217, "      if(nfound .ne. 0) then"), (231, '      if(axis .eq. "VELO") then')):
            altered = self.lines.copy()
            altered[offset] = updated
            wrong_digest, wrong = self.fixture(altered)
            with self.admit_fixture(wrong_digest):
                self.assertEqual(verified_header_observations(wrong, self.revision), [])
