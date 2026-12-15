"""FITS review observations never supply inferred executable contracts."""
from types import SimpleNamespace
import copy
import unittest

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
