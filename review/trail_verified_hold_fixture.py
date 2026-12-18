"""Standalone paired control using the exact existing real deny-only class.
This consumes only a synthetic fixture principal, no independent registration."""
import tempfile
import json
import hashlib
import threading
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from trail.security import owner_key
from trail.service import create_app
from silken.trail.source_retirement import Scope
from silken.trail.source_authority_closure import Policy, ReservedStageScope, ROLES

def never(*args,**kwargs):
    raise AssertionError("unexpected registry, worker or enqueue")

def prime():
    token="standalone-trail-test-token-"+"~"*35
    issuer="https://stage-fixture.invalid/issuer"
    principal="synthetic-exact-qa-owner"
    auth={"Authorization":"Bearer "+token,"X-CanDIAPL-Issuer":issuer,"X-CanDIAPL-Subject":principal}
    other={**auth,"X-CanDIAPL-Subject":"different-fixture"}
    with tempfile.TemporaryDirectory() as t:
        compartment=Path(t).resolve()
        root=compartment/"trail-review"
        native_root=compartment/"separately-declared-native"
        root.mkdir()
        native_root.mkdir()
        p=Policy(scope=Scope("staging",owner_key(issuer,principal),"qa-"+"1"*32),native_owner="fixture",
                 release="a"*64,authority_id="2"*32,state_root=native_root,roster_digest="b"*64,
                 release_pins=tuple((role,"f"*64) for role in ROLES))
        locked=ReservedStageScope(p)
        assert locked.for_trail(owner_key(issuer,"different-fixture")) is None
        with patch("trail.service.get_executor",side_effect=never), patch("trail.service.catalog",side_effect=never), \
             patch("trail.service.preset_catalog",side_effect=never), patch("trail.service.JobManager.start",side_effect=never):
            app=create_app(root=root,token=token,start_workers=False,source_stage_authority=locked)
            with patch.object(app.state.store,"create",side_effect=never) as create:
                with TestClient(app) as c:
                    for case,status in [({},401),(other,404)]:
                        assert c.get("/api/run-access",headers=case).status_code==status
                        assert c.post("/api/jobs",headers=case,json={}).status_code==status
                    duplicate=[*auth.items(),("X-CanDIAPL-Subject","another-owner")]
                    assert c.get("/api/run-access",headers=duplicate).status_code==401
                    good=c.get("/api/run-access",headers=auth)
                    assert good.status_code==200 and good.json()=={"schemaVersion":1,"access":"held","reason":"stage_source_review"}
                    assert good.headers["cache-control"]=="no-store"
                    assert c.get("/api/run-access?subject=someone",headers=auth).status_code==404
                    assert c.post("/api/jobs?ready=true",headers=auth,content=b"invalid save").status_code==404
                    for _ in range(2):
                        held=c.post("/api/jobs",headers={**auth,"X-CanDIAPL-Ready":"true","Idempotency-Key":"fixture-stable-attempt"},content=b"not json")
                        assert held.status_code==409 and held.json()=={"error":"staging_run_held"}
                    assert c.delete("/api/jobs/12345678-1234-4234-8234-123456789abc",headers=auth).status_code==404
                    assert c.post("/api/pipelines",headers=auth,json={}).status_code==404
                    assert c.get("/api/jobs",headers=auth).json()=={"jobs":[]}
                    assert c.get("/api/jobs",headers=other).status_code==404
            assert create.call_count==0
            with app.state.store.connect() as db:
                assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==0
                assert db.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0]==0
        try:
            create_app(root=root,token=token,start_workers=True,source_stage_authority=locked)
        except RuntimeError as error:
            assert "no workers" in str(error)
        else: raise AssertionError("injected authority could start a worker")
        try:
            create_app(root=native_root,token=token,start_workers=False,source_stage_authority=locked)
        except RuntimeError as error:
            assert "distinct from native" in str(error)
        else: raise AssertionError("held status adopted the native storage root")
        try:
            create_app(root=root,token=token,start_workers=False,source_stage_authority={})
        except RuntimeError as error:
            assert "selected staged source authority" in str(error)
        else: raise AssertionError("request-shaped scope admitted")
if __name__=="__main__":
    prime()
    print('PASS actual separate ReservedStageScope: exact owner held, no worker, enqueue, key, mutation or second-owner access.')
