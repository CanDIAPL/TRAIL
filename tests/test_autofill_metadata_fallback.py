import unittest
from types import SimpleNamespace
from trail.autofill_fits_profiles import (ASTROPHOT, THREEDACS, KIDNAS, verified_fits_metadata,
    _ASTRO_README,_ACS_README,_KID_README,_KID_OVERVIEW, verified_fits_metadata_paths)
def lines(m):
    o=[""]*max(m)
    for i,s in m.items():o[i-1]=s
    return "\n".join(o)
def doc(p,blob,contents):
    return {"path":p,"gitBlob":blob,"content":contents}
def rev(pair,sub=""):
    return SimpleNamespace(repository=pair[0],commit=pair[1],subdirectory=sub)
astro=doc("README.md",_ASTRO_README,lines({3:"Joint fitting of the same objects in several image cutouts",17:"common tangent plane",19:"shared by all cutouts"}))
acs=doc("README.md",_ACS_README,lines({1:"3D Asymmetries in data CubeS",2:"aka 3DACS",25:"asymmetry of a cube (plus mask)",29:"point that minimizes the asymmetry"}))
kid=doc("README.md",_KID_README,lines({1:"# 3KIDNAS",2:"The full pipeline for the WALLABY Kinematics analysis"}))
docs=doc("docs/source/overview.rst",_KID_OVERVIEW,lines({1:"Overview",3:"The 3D-KInematic Data aNalysis Algorithm for Surveys is a pipeline for kinematically modelling resolved galaxies."}))

class AuditedMetadataFallbackTests(unittest.TestCase):
    def test_verified_metadata_is_only_added_from_exact_audited_inputs(self):
        for pair,source,names in ((ASTROPHOT,[astro],["summary","description"]),(THREEDACS,[acs],["shortName","fullName","summary","description"]),(KIDNAS,[kid,docs],["shortName","fullName","summary","description"])):
            e=[]; identity={}
            added=verified_fits_metadata({"files":source},rev(pair),identity,e)
            assert added==names and set(identity)==set(names)
            assert all(any(x["field"]==f for x in e) for f in names)
            existing={"summary":"Already validated summary."}
            added2=verified_fits_metadata({"files":source},rev(pair),existing,[])
            assert "summary" not in added2 and existing["summary"]=="Already validated summary."
            assert not verified_fits_metadata({"files":source},rev((pair[0],"d"*40)),{},[])
            assert not verified_fits_metadata({"files":source},rev(pair,"other"),{},[])
        assert not verified_fits_metadata({"files":[{**astro,"gitBlob":"d"*40}]},rev(ASTROPHOT),{},[])
        assert not verified_fits_metadata({"files":[{**astro,"content":"not the readme"}]},rev(ASTROPHOT),{},[])
        assert verified_fits_metadata({"files":[kid]},rev(KIDNAS),{},[])==["shortName","summary"]

        assert verified_fits_metadata_paths(rev(KIDNAS)) == ("README.md","docs/source/overview.rst")
        assert verified_fits_metadata_paths(rev(KIDNAS,"other")) == ()
